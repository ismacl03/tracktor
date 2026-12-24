"""A small world for the tests of the terminal interface: a cluster "alpha" answered by a fake ssh, a cluster "beta"
that refuses the connection, local jobs and a local history.  Nothing outside a temporary folder is read or written:
settings, clusters.json, tui.json, the job folders and ssh are replaced while a test runs (the interface in English,
without its welcome box, unless a test says otherwise)."""
import json, os, shutil, subprocess, tempfile, threading, time, types
from unittest import mock

from tracktor import config, jobs, rows, ssh
from tracktor.tui import lang, model

ALPHA = {"name": "alpha", "host": "alpha-host"}
BETA = {"name": "beta", "host": "down-beta"}


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))


class SyncThread:
    """threading.Thread that runs at once, so the queries to the clusters have answered when the test looks."""

    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


SYNC = types.SimpleNamespace(Thread=SyncThread, Lock=threading.Lock)   # `threading` for jobs.py and tui/model.py


class World:
    """Call start(test) in setUp; then monitor() gives a refreshed model.Monitor.  queue / sacct are the squeue and
    sacct lines of alpha, logs its .out/.err ({job id: text}), local / hist the local jobs."""

    def __init__(self):
        self.now = time.time()
        self.queue = ["7|RUNNING|1:00:00|2:00:00|1|g010|short|CvT3", "8|PENDING|0:00|1:00:00|1|(Priority)|long|ViT2D",
                      "9_1|RUNNING|10:00|1:00:00|1|g011|short|sweep",
                      "9_[2-5]|PENDING|0:00|1:00:00|1|(Resources)|short|sweep"]
        self.sacct = [f"5|FAILED|{iso(self.now - 7200)}|{iso(self.now - 3600)}|01:00:00|1:0|short|broken",
                      f"6|COMPLETED|{iso(self.now - 7200)}|{iso(self.now - 1800)}|01:30:00|0:0|short|done"]
        self.logs = {"7": ("epoch 1\nepoch 2\n", "warning: slow\n"), "5": ("Traceback (most recent call last):\n"
                                                                         "ValueError: NaN\n", ""),
                     "6": ("".join(f"step {k}\n" for k in range(300)), "")}
        self.scripts, self.cancelled, self.saved, self.stopped = [], [], [], []

    def start(self, test, prefs=None):
        self.dir = tempfile.mkdtemp(prefix="tracktor-tui-test-")
        test.addCleanup(shutil.rmtree, self.dir, True)
        test.addCleanup(config.S.update, dict(config.S))
        test.addCleanup(lang.set_language, "en")
        conf = os.path.join(self.dir, "config")
        os.makedirs(conf)
        with open(os.path.join(conf, "tui.json"), "w") as f:
            json.dump(prefs or {"language": "en", "welcome": False}, f)
        self.local = [dict(label="N25", pid=101, start=int(self.now - 70), log=self.file("N25.log", "step 1\nstep 2\n"),
                           cmd="python train.py", cwd=self.dir, argv="python train.py ")]
        self.hist = [dict(label="crash", start=int(self.now - 900), end=int(self.now - 800), exit=1,
                          log=self.file("crash.log", "ZeroDivisionError\n"), cwd=self.dir, cmd="python bad.py",
                          argv="python bad.py ", _dir=self.dir, _line="x")]
        for p in (mock.patch.object(model, "load_settings", lambda: None),
                  mock.patch.object(model, "load_clusters", lambda: [dict(ALPHA), dict(BETA)]),
                  mock.patch.object(model, "running_jobs", lambda: list(self.local)),
                  mock.patch.object(model, "history", lambda: list(self.hist)),
                  mock.patch.object(jobs, "history", lambda: list(self.hist)),
                  mock.patch.object(jobs, "running_jobs", lambda: list(self.local)),
                  mock.patch.object(jobs, "job_dirs", lambda: [self.dir]),
                  mock.patch.object(jobs, "temp_logs", lambda: []),
                  mock.patch.object(ssh, "CTRL_DIR", os.path.join(self.dir, "ssh")),
                  mock.patch.object(config, "CONF_DIR", conf),
                  mock.patch.object(config, "SETTINGS_FILE", os.path.join(conf, "settings.json")),
                  mock.patch.object(config, "CLUSTERS_FILE", os.path.join(conf, "clusters.json")),
                  mock.patch.object(model, "meminfo", lambda: (8 * 2 ** 30, 32 * 2 ** 30)),
                  mock.patch.object(model, "alive", lambda pid: True),
                  mock.patch.object(model, "stop_job", lambda pid, sig: self.stopped.append((pid, sig))),
                  mock.patch.object(rows, "proc_table", dict),
                  mock.patch.object(rows, "gpu_info", lambda: ("GPU 50%", {})),
                  mock.patch.object(jobs, "ssh_run", self.ssh),
                  mock.patch.object(jobs, "resolve_logs", self.resolve_logs),
                  mock.patch.object(jobs, "save_clusters", lambda cs: self.saved.append(json.loads(json.dumps(cs)))),
                  mock.patch.object(jobs, "threading", SYNC), mock.patch.object(model, "threading", SYNC)):
            p.start()
            test.addCleanup(p.stop)
        return self

    def file(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def monitor(self):
        m = model.Monitor()
        m.refresh()
        return m

    def ssh(self, host, script, timeout=60, pre=""):
        self.scripts.append(script)
        if host.startswith("down"):
            return False, "", "Permission denied (publickey)."
        if "@@Q" in script:
            return True, "\n".join(["@@Q", *self.queue, "@@S", "@@A", *self.sacct]) + "\n", ""
        if script.startswith("scancel "):
            self.cancelled.append(script.split()[1])
            return True, "", ""
        if "ReqMem" in script:
            return True, "5|4000M|||8|01:00:00|02:00:00\n5.batch||2048000K|04:00:00|8|01:00:00|\n", ""
        return True, subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout, ""

    def resolve_logs(self, host, pre, ids, live=False, check=False):
        out = {}
        for jid in ids:
            if jid in self.logs:
                o, e = (self.file(f"job-{jid}.{k}", t) for k, t in zip(("out", "err"), self.logs[jid]))
                out[jid] = {"out": o, "err": e, "wd": self.dir}
        return out
