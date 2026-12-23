"""The jobs without drawing them (jobs.py): cluster queries, jobs that start / finish, history, run again."""
import json, os, shutil, subprocess, tempfile, types, unittest
from unittest import mock

from tracktor import jobs
from tracktor.jobs import JobsMixin
from tracktor.slurm import ClusterState


class SyncThread:
    """threading.Thread that runs at once: the background queries finish before the test looks."""

    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


class FakeSSH:
    """ssh_run on a fake cluster: canned answers to squeue / sacct / scancel; the scripts that read or delete logs
    run locally (the "cluster" files are temporary files)."""

    def __init__(self, poll="", eff="", scancel=""):
        self.poll, self.eff, self.scancel, self.scripts = poll, eff, scancel, []

    def __call__(self, host, script, timeout=60, pre=""):
        self.scripts.append(script)
        if host.startswith("down"):
            return False, "", "Permission denied (publickey)."
        if "@@Q" in script:
            return True, self.poll, ""
        if script.startswith("scancel "):
            return True, self.scancel, ""
        if "ReqMem" in script:
            return True, self.eff, ""
        return True, subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout, ""


def poll_output(queue=(), sacct=()):
    return "\n".join(["@@Q", *queue, "@@S", "@@A", *sacct]) + "\n"


class Jobs(JobsMixin):
    """The smallest interface: it only writes down what the hooks are told."""

    def __init__(self, *clusters):
        self.clusters = list(clusters)
        self.cstate = {c["name"]: ClusterState() for c in clusters}
        self.prev_local, self.prev_cluster, self.events = None, {}, []

    def refresh(self):
        self.events.append(("refresh",))

    def local_finished(self, j, r):
        self.events.append(("local finished", j["label"], r and r["exit"]))

    def cluster_started(self, c, started):
        self.events.append(("started", [r["id"] for r in started]))

    def cluster_finished(self, c, jid, r, h, txt):
        self.events.append(("finished", jid, txt))

    def logs_deleted(self, c, text):
        self.events.append(("logs deleted", text))

    def close_log_tabs(self, pred):
        self.events.append(("close tabs",))


ALPHA = {"name": "alpha", "host": "alpha-host"}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tracktor-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ssh = FakeSSH()
        sync = types.SimpleNamespace(Thread=SyncThread)          # `threading` of jobs.py only
        for p in (mock.patch.object(jobs, "threading", sync), mock.patch.object(jobs, "ssh_run", self.ssh),
                  mock.patch.object(jobs, "save_clusters", lambda cs: self.saved.append(json.loads(json.dumps(cs))))):
            p.start(); self.addCleanup(p.stop)
        self.saved = []
        self.j = Jobs(dict(ALPHA), {"name": "beta", "host": "down-beta"})
        self.alpha, self.s = self.j.clusters[0], self.j.cstate["alpha"]

    def file(self, name, text=""):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write(text)
        return path


class Queries(Base):
    def test_a_poll_reads_the_queue_and_the_history(self):
        self.ssh.poll = poll_output(["7|RUNNING|1:00|2:00:00|1|g010|short|CvT3"],
                                    ["6|COMPLETED|2026-12-24T10:00:00|2026-12-24T11:00:00|01:00:00|0:0|short|done"])
        self.j.poll_cluster(self.alpha)
        self.assertTrue(self.s.ok)
        self.assertEqual(([r["id"] for r in self.s.running], [r["id"] for r in self.s.hist]), (["7"], ["6"]))

    def test_a_cluster_that_does_not_answer_says_why(self):
        self.j.poll_cluster(self.j.clusters[1])
        s = self.j.cstate["beta"]
        self.assertEqual((s.ok, s.err, s.first), (False, "Permission denied (publickey).", False))

    def test_the_log_is_the_end_of_the_file_on_the_cluster(self):
        out = self.file("job-7.out", "epoch 1\nepoch 2\n")
        with mock.patch.object(jobs, "resolve_logs", lambda *a, **k: {"7": {"out": out, "err": out, "wd": self.dir}}):
            self.j.fetch_cluster_log("alpha", "7", False, "out")
        self.assertEqual(self.s.logs[("7", "out")][0], "epoch 1\nepoch 2\n")

    def test_a_missing_log_is_looked_for_again_next_time(self):
        gone = os.path.join(self.dir, "gone.out")
        with mock.patch.object(jobs, "resolve_logs", lambda *a, **k: {"7": {"out": gone, "err": gone, "wd": ""}}):
            self.j.fetch_cluster_log("alpha", "7", True, "out")
        self.assertIn("this log does not exist on alpha", self.s.logs[("7", "out")][0])
        self.assertNotIn("7", self.s.log_paths)

    def test_a_job_slurm_forgot_has_no_log(self):
        with mock.patch.object(jobs, "resolve_logs", lambda *a, **k: {}):
            self.j.fetch_cluster_log("alpha", "7", False, "out")
        self.assertEqual(self.s.logs[("7", "out")][0], "(log not found: Slurm no longer remembers this job)")

    def test_the_log_of_a_finished_job_is_read_once(self):
        out = self.file("job-7.out", "x\n")
        with mock.patch.object(jobs, "resolve_logs", lambda *a, **k: {"7": {"out": out, "err": out, "wd": ""}}):
            self.j.fetch_cluster_log("alpha", "7", False, "out")
            self.j.fetch_cluster_log("alpha", "7", False, "out")
        self.assertEqual(sum("tail -c" in x for x in self.ssh.scripts), 1)

    def test_efficiency_like_seff(self):
        self.ssh.eff = "7|4000M|||8|01:00:00|02:00:00\n7.batch||2048000K|04:00:00|8|01:00:00|\n"
        self.j.fetch_eff("alpha", "7")
        self.assertEqual(self.s.eff["7"], "Efficiency: peak memory 2.0 GB of 3.9 GB requested (50 %)  ·  "
                                          "CPU 50 % of 8 core(s)  ·  time 1h00m of 2h00m (50 %)")

    def test_only_logs_named_after_their_job_are_deleted(self):
        own, shared = self.file("run-7.out"), self.file("shared.log")
        paths = {"7": {"out": own, "err": own, "wd": ""}, "8": {"out": shared, "err": shared, "wd": ""}}
        with mock.patch.object(jobs, "resolve_logs", lambda h, p, ids, **k: {i: paths[i] for i in ids if i in paths}):
            self.j.delete_remote_logs(self.alpha, ["7", "8", "9"])
        self.assertEqual((os.path.exists(own), os.path.exists(shared)), (False, True))
        self.assertEqual(self.j.events, [("logs deleted", "1 .out/.err file(s) deleted; 1 kept because their name does "
                                          "not contain the job number (they might be shared); for 1 job(s) Slurm no "
                                          "longer knows where the logs were")])

    def test_a_cancelled_array_leaves_the_queue_at_once(self):
        self.s.running = [dict(id=i, state="RUNNING") for i in ("5_1", "5_2", "50", "6")]
        ok, out, err = self.j.scancel_job(self.alpha, {"id": "5"})
        self.j.drop_cancelled(self.alpha, {"id": "5"})
        self.assertEqual((ok, self.ssh.scripts[-1]), (True, "scancel 5 2>&1"))
        self.assertEqual([r["id"] for r in self.s.running], ["50", "6"])


class StartAndFinish(Base):
    def answer(self, t, queue, hist=()):
        self.s.ok, self.s.t = True, t
        self.s.running = [dict(id=i, state=st, name=f"job{i}") for i, st in queue]
        self.s.hist = [dict(id=i, state=st, exit=ex) for i, st, ex in hist]
        self.j.check_finished([])

    def test_a_local_job_that_ended_with_its_history_line(self):
        job = dict(label="N25", pid=10, start=100)
        with mock.patch.object(jobs, "history", lambda: [dict(label="N25", start=100, exit=1)]):
            self.j.check_finished([job])
            self.j.check_finished([])
        self.assertEqual(self.j.events, [("local finished", "N25", 1)])

    def test_queued_jobs_that_start(self):
        self.answer(1, [("1", "PENDING"), ("2", "RUNNING")])
        self.answer(2, [("1", "RUNNING"), ("2", "RUNNING"), ("3", "RUNNING")])
        self.assertEqual(self.j.events, [("started", ["1", "3"])])

    def test_a_job_that_left_the_queue_ends_as_sacct_says(self):
        self.answer(1, [("1", "RUNNING")])
        self.answer(2, [], [("1", "FAILED", "2:0")])
        self.assertEqual(self.j.events, [("finished", "1", "error 2")])

    def test_without_its_sacct_line_it_just_finished_three_answers_later(self):
        self.answer(1, [("1", "RUNNING")])
        for t in (2, 3, 4):
            self.answer(t, [])
        self.assertEqual(self.j.events, [])
        self.answer(5, [])
        self.assertEqual(self.j.events, [("finished", "1", "finished")])

    def test_nothing_new_without_a_new_answer(self):
        self.answer(1, [("1", "RUNNING")])
        self.s.running = []
        self.j.check_finished([])
        self.assertEqual(self.j.events, [])


class History(Base):
    def test_a_removed_cluster_job_is_hidden_and_its_logs_can_be_deleted(self):
        deleted = []
        self.j.delete_remote_logs = lambda c, ids: deleted.append(ids)
        self.j.remove_from_history(dict(kind="array", cluster="alpha", id="5", ids=["5_1", "5_2"], key="k"), True)
        self.assertEqual(self.alpha["hidden"], ["5_1", "5_2"])
        self.assertEqual(self.saved[-1][0]["hidden"], ["5_1", "5_2"])          # clusters.json
        self.assertEqual(deleted, [["5_1", "5_2"]])
        self.assertEqual(self.j.events, [("close tabs",), ("refresh",)])

    def test_clear_asks_what_it_will_do_and_keeps_the_logs(self):
        self.s.hist = [dict(id="1", end=50), dict(id="2", end=60)]
        plan = self.j.history_to_clear(False, only="alpha")
        self.assertEqual(plan["title"], "Clear history of alpha")
        with mock.patch.object(jobs.time, "time", lambda: 99.0):
            self.j.clear_history_now(plan)
        self.assertEqual((self.alpha["cleared"], self.alpha["hidden"]), (99.0, []))
        self.assertEqual(self.j.events, [("refresh",)])

    def test_delete_history_deletes_the_temporary_logs(self):
        hist, tmp = self.file("history.jsonl", '{"label": "a"}\n'), self.file("a.log")
        with mock.patch.object(jobs, "temp_logs", lambda: [tmp]), \
                mock.patch.object(jobs, "job_dirs", lambda: [self.dir]):
            plan = self.j.history_to_clear(True, only="Local")
            self.j.clear_history_now(plan)
        self.assertIn("Local: 1 temporary log(s) will be deleted", plan["text"])
        self.assertFalse(os.path.exists(tmp))
        self.assertEqual(os.path.getsize(hist), 0)


class RunAgain(Base):
    def setUp(self):
        super().setUp()
        self.track = self.file("track", "#!/bin/bash\n")
        p = mock.patch.object(jobs.shutil, "which", lambda name: self.track)
        p.start(); self.addCleanup(p.stop)

    def test_another_label_while_one_with_its_label_runs(self):
        r = dict(label="N25", argv="python t.py ", cwd="/w", log="/data/N25.log", _dir=self.dir)
        with mock.patch.object(jobs, "running_jobs", lambda: [dict(label="N25"), dict(label="N25-2")]):
            plan = self.j.relaunch_plan(r)
        self.assertEqual((plan["label"], plan["can_keep_log"]), ("N25-3", True))
        self.assertIn("Its log was permanent: /data/N25.log", plan["text"])

    def test_it_runs_with_track_in_its_folder(self):
        r = dict(label="N25", argv="python t.py ", cwd=self.dir, log="/data/N25.log", _dir=self.dir)
        with mock.patch.object(jobs, "running_jobs", list), mock.patch.object(jobs.subprocess, "Popen") as popen:
            self.j.relaunch_now(self.j.relaunch_plan(r), keep_log=True)
        args, kw = popen.call_args
        self.assertEqual(args[0], ["bash", "-c", f"exec {self.track} -l /data/N25.log N25 python t.py "])
        self.assertEqual((kw["cwd"], kw["env"]["TRACKTOR_DIR"]), (self.dir, self.dir))

    def test_without_track_it_says_so(self):
        with mock.patch.object(jobs.shutil, "which", lambda name: None), \
                mock.patch.object(jobs.os.path, "expanduser", lambda p: os.path.join(self.dir, "nothing")):
            with self.assertRaisesRegex(FileNotFoundError, "track` not found"):
                self.j.relaunch_plan(dict(label="x", _dir=self.dir))


if __name__ == "__main__":
    unittest.main()
