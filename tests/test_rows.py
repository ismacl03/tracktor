"""The rows of Running and History (rows.py): local and cluster jobs, arrays grouped, filters, sorting."""
import time, unittest
from unittest import mock

from tracktor import rows
from tracktor.config import S, date_str
from tracktor.slurm import ClusterState

C = {"name": "alpha", "host": "alpha-host"}


def queued(jid, name="job", reason="(Priority)"):
    return dict(id=jid, state="PENDING", used="0:00", limit="1:00:00", nodes="1", reason=reason, part="short",
                name=name, gpu="")


def running(jid, name="job", used="10:00"):
    return dict(id=jid, state="RUNNING", used=used, limit="1:00:00", nodes="1", reason="g010", part="short", name=name,
                gpu="g010 · GPU 0")


def ended(jid, end, state="COMPLETED", exit="0:0", name="job", elapsed=600):
    return dict(id=jid, state=state, start=end - elapsed, end=end, elapsed=elapsed, exit=exit, part="short", name=name)


def state(run=(), hist=(), starts=None):
    s = ClusterState()
    s.running, s.hist, s.starts, s.ok, s.first, s.t = list(run), list(hist), starts or {}, True, False, 1000.0
    return s


def everything(*texts, error=False):
    return True


class ClusterRunRows(unittest.TestCase):
    def test_a_queued_job_shows_why_it_waits_and_when_it_starts(self):
        s = state([queued("7", "ViT", "(Priority)")], starts={"7": 5000.0})
        (key, cells, p, colour), = rows.cluster_run_rows(C, s)
        self.assertEqual(key, ("alpha", "7"))
        self.assertEqual(cells[5], "PD (Priority)")
        self.assertEqual(cells[6], date_str(5000.0, True))
        self.assertEqual((colour, p["kind"], p["running"]), ("grey", "cluster", True))

    def test_no_reason_is_shown_when_slurm_gives_none(self):
        (_, cells, _, _), = rows.cluster_run_rows(C, state([queued("7", reason="(None)")]))
        self.assertEqual(cells[5], "PD")

    def test_the_tasks_of_an_array_are_one_row_with_its_progress(self):
        s = state([running("9_1"), running("9_2", used="20:00"), queued("9_[3-6]")], [ended("9_0", 900)],
                  starts={"9_[3-6]": 7000.0})
        (key, cells, p, colour, tasks), = rows.cluster_run_rows(C, s)
        self.assertEqual(key, ("alpha", "array", "9"))
        self.assertEqual(cells[1], "20:00")                     # the longest running task
        self.assertEqual(cells[5], "1/7 done · 2 R · 4 PD")
        self.assertEqual(cells[6], date_str(7000.0, True))
        self.assertEqual(p["ids"], ["9_1", "9_2", "9_[3-6]"])
        self.assertIsNone(colour)
        self.assertEqual([t[0][1] for t in tasks], ["9_1", "9_2", "9_[3-6]"])

    def test_an_array_with_nothing_running_is_grey(self):
        s = state([queued("9_[1-2]"), queued("9_[3-4]")])
        self.assertEqual(rows.cluster_run_rows(C, s)[0][3], "grey")

    def test_an_array_with_one_row_is_not_grouped(self):
        (key, *_), = rows.cluster_run_rows(C, state([queued("9_[0-4]")]))
        self.assertEqual(key, ("alpha", "9_[0-4]"))

    def test_queued_jobs_can_be_hidden(self):
        s = state([running("1"), queued("2")])
        with mock.patch.dict(S, show_pending=False):
            self.assertEqual([r[0][1] for r in rows.cluster_run_rows(C, s)], ["1"])

    def test_counts_queued_array_tasks_one_by_one(self):
        self.assertEqual(rows.cluster_counts(state([running("1"), queued("2"), queued("3_[0-9]")])), (1, 11))


class ClusterHistRows(unittest.TestCase):
    def test_most_recent_first_and_failures_in_red(self):
        s = state(hist=[ended("1", 100), ended("2", 300, "FAILED", "2:0"), ended("3", 200, "TIMEOUT")])
        got = [(r[0][1], r[1][4], r[3]) for r in rows.cluster_hist_rows(C, s, everything)]
        self.assertEqual(got, [("2", "error 2", "red"), ("3", "timeout", "red"), ("1", "ok", None)])

    def test_cleared_and_hidden_jobs_are_not_listed(self):
        s = state(hist=[ended("1", 150), ended("2", 300), ended("3", 400)])     # "1" ended as the list was cleared
        c = dict(C, cleared=150, hidden=["3"])
        self.assertEqual([r[0][1] for r in rows.cluster_hist_rows(c, s, everything)], ["2"])

    def test_an_array_counts_its_failed_tasks(self):
        s = state(hist=[ended("5_10", 300, "FAILED", "1:0", elapsed=50), ended("5_2", 200, elapsed=70)])
        (key, cells, p, colour, tasks), = rows.cluster_hist_rows(C, s, everything)
        self.assertEqual((key, cells[0], cells[4], colour), (("alpha", "array", "5"), "job  [5]  · array of 2",
                                                               "1 failed", "red"))
        self.assertEqual(cells[3], "1m10s")                   # the longest task
        self.assertEqual([t[0][1] for t in tasks], ["5_2", "5_10"])   # in task order

    def test_only_the_jobs_the_filter_accepts(self):
        s = state(hist=[ended("1", 100, name="alpha"), ended("2", 200, "FAILED", "1:0", name="beta")])
        got = rows.cluster_hist_rows(C, s, rows.history_filter("", "Errors only"))
        self.assertEqual([r[0][1] for r in got], ["2"])


class LocalRows(unittest.TestCase):
    def test_history_rows_red_when_the_exit_code_is_not_zero(self):
        hist = [dict(label="bad", start=0, end=70, exit=1, cmd="x"), dict(label="good", start=0, end=60, exit=0)]
        got = [(r[0], r[1][4], r[3]) for r in rows.local_hist_rows(hist, everything)]
        self.assertEqual(got, [(("local", "bad", 70), "error 1", "red"), (("local", "good", 60), "ok", None)])

    def test_usage_sums_the_child_processes_and_measures_cpu_between_calls(self):
        job = dict(label="N25", pid=10, start=0, cmd="python t.py", cwd="/w")
        procs = {10: (1, 2 ** 30, 100), 11: (10, 2 ** 30, 300), 99: (1, 5 * 2 ** 30, 0)}
        usage = rows.LocalUsage()
        with mock.patch.object(rows, "proc_table", lambda: procs), \
                mock.patch.object(rows, "gpu_info", lambda: ("GPU 10%", {11: 3 * 2 ** 30})):
            with mock.patch.object(time, "time", lambda: 100.0):
                (_, first, _, _), = usage.rows([job])[0]
            procs[11] = (10, 2 ** 30, 300 + 2 * rows.CLK)           # 2 CPU seconds in 1 s
            with mock.patch.object(time, "time", lambda: 101.0):
                (_, cells, _, colour), = usage.rows([job])[0]
        self.assertEqual(first[3], "…")
        self.assertEqual(cells[1:6], ["1m41s", "2.0 GB", "2.0 cores", "3.0 GB", "running"])
        self.assertIsNone(colour)

    def test_the_same_command_in_the_same_folder_is_a_duplicate(self):
        jobs = [dict(label=f"N{k}", pid=k, start=0, cmd="python t.py", cwd="/w") for k in (1, 2)]
        with mock.patch.object(rows, "proc_table", dict), mock.patch.object(rows, "gpu_info", lambda: ("", {})):
            got = rows.LocalUsage().rows(jobs)[0]
        self.assertEqual([(r[1][5], r[3]) for r in got], [("⚠ duplicate", "orange")] * 2)


class HistoryFilter(unittest.TestCase):
    def test_search_in_any_text_ignoring_case(self):
        match = rows.history_filter("  CvT ")
        self.assertTrue(match("x", "my cvt3 run"))
        self.assertFalse(match("vit"))

    def test_errors_only_and_ok_only(self):
        self.assertFalse(rows.history_filter("", "Errors only")("a"))
        self.assertTrue(rows.history_filter("", "Errors only")("a", error=True))
        self.assertFalse(rows.history_filter("", "OK only")("a", error=True))


class ClusterHead(unittest.TestCase):
    def test_says_whether_the_cluster_answers(self):
        s = state()
        self.assertTrue(rows.cluster_head(C, s, "2 running", "press c").startswith("alpha   ·   2 running   ·   "))
        s.ok, s.err = False, "Permission denied"
        self.assertEqual(rows.cluster_head(C, s, "", "press c"),
                         "alpha   ·   not connected (press c)   ·   Permission denied")
        s.first = True
        self.assertEqual(rows.cluster_head(C, s, "", "press c"), "alpha   ·   connecting…")


class Sorting(unittest.TestCase):
    def row(self, name, time_cell, sort=None, tasks=None):
        r = ((name,), [name, time_cell], {"sort": sort or {}}, None)
        return (*r, tasks) if tasks else r

    def test_by_duration_then_text_then_empty_in_both_directions(self):
        rs = [self.row("a", ""), self.row("b", "1h02m"), self.row("c", "?"), self.row("d", "5m00s")]
        self.assertEqual([r[1][0] for r in rows.sort_rows(rs, 1, "Time")], ["d", "b", "c", "a"])
        self.assertEqual([r[1][0] for r in rows.sort_rows(rs, 1, "Time", descending=True)], ["b", "d", "c", "a"])

    def test_names_naturally_and_the_tasks_of_an_array_too(self):
        rs = [self.row("run_10", ""), self.row("run_9", "", tasks=[self.row("t2", ""), self.row("t10", "")])]
        got = rows.sort_rows(rs, 0, "Job")
        self.assertEqual([r[1][0] for r in got], ["run_9", "run_10"])
        self.assertEqual([t[1][0] for t in got[0][4]], ["t2", "t10"])

    def test_the_payload_sort_value_wins(self):
        rs = [self.row("x", "24/12/26 10:00", sort={1: 20.0}), self.row("y", "01/01/27 10:00", sort={1: 10.0})]
        self.assertEqual([r[1][0] for r in rows.sort_rows(rs, 1, "Ended")], ["y", "x"])


if __name__ == "__main__":
    unittest.main()
