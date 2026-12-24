"""The progress of a job read from its log (progress.py): NetKet's progress bar, locally and with the cluster's
command (run here with bash on a file)."""
import math, os, shutil, subprocess, tempfile, unittest

from tracktor import progress
from tracktor.progress import LogProgress, Progress, RemoteProgress, read_items


def bar(n, total, energy, error=0.07, var="5.5e+00", rhat="1.095"):
    """What a NetKet progress bar prints for step n (counter n, then n + 1 once it moves on)."""
    stats = f"Energy={energy:.3f}+0.001j ± {error:.3f} [σ²={var}, R̂={rhat}]"
    return "".join(f"{k * 100 // total:3d}%|█   | {k}/{total} [00:0{k % 10}<00:10, 1.77it/s, {stats}]\r"
                   for k in (n, n + 1))


def run_log(steps, total=None, start=-70.0):
    return "".join(bar(k, total or steps, start - k / 10) for k in range(steps))


class Items(unittest.TestCase):
    def test_a_bar_line_gives_its_counter_and_its_value(self):
        self.assertEqual(read_items(bar(4, 50, -72.13))[0],
                         "4/50 Energy=-72.130+0.001j ± 0.070 [σ²=5.5e+00, R̂=1.095]")

    def test_a_line_without_a_counter_and_other_lines(self):
        items = read_items("loss: Energy=-1.5 ± 0.1 [σ²=2.0e-01]\nTraceback (x=[1])\n")
        self.assertEqual(items, ["Energy=-1.5 ± 0.1 [σ²=2.0e-01]", "x=[1]"])     # as grep finds them
        p = Progress()
        for item in items:
            p.feed(item)
        self.assertEqual((p.epochs, p.mean), ([1], [-1.5]))                         # only values are kept


class Steps(unittest.TestCase):
    def feed(self, text):
        p = Progress()
        for item in read_items(text):
            p.feed(item)
        return p

    def test_each_step_once_with_its_values(self):
        p = self.feed(run_log(3))
        self.assertEqual((p.name, p.epochs), ("Energy", [1, 2, 3]))
        self.assertEqual(p.mean, [-70.0, -70.1, -70.2])
        self.assertEqual((p.err[0], p.var[0], p.rhat[0]), (0.07, 5.5, 1.095))

    def test_the_epochs_go_on_across_the_bars_of_a_job(self):
        p = self.feed(run_log(3, 3) + run_log(2, 5, start=-80.0))
        self.assertEqual(p.epochs, [1, 2, 3, 4, 5])
        self.assertEqual(p.mean[3], -80.0)
        p = self.feed(run_log(3, 3) + bar(0, 10, -80.0) + bar(3, 10, -81.0))     # the second bar skipped steps
        self.assertEqual(p.epochs, [1, 2, 3, 4, 7])

    def test_a_bar_that_skipped_steps_keeps_their_numbers(self):
        p = self.feed(bar(0, 100, -1.0) + bar(40, 100, -2.0))
        self.assertEqual(p.epochs, [1, 41])

    def test_nan_and_missing_values(self):
        p = self.feed("7/9 [00:01<00:01, 1it/s, Energy=nan+nanj ± nan [σ²=nan, R̂=nan]]\r"
                      "8/9 [00:02<00:01, 1it/s, Energy=-1.000 ± 0.010 [σ²=2.0e-01]]\r")
        self.assertEqual(p.epochs, [8, 9])
        self.assertTrue(math.isnan(p.mean[0]))
        self.assertTrue(math.isnan(p.rhat[1]))

    def test_another_quantity_starts_again(self):
        p = self.feed(bar(0, 2, -1.0) + "1/2 [00:01<00:01, 1it/s, Infidelity=0.500 ± 0.010 [σ²=1.0e-02]]\r")
        self.assertEqual((p.name, p.epochs, p.mean), ("Infidelity", [2], [0.5]))


class LocalLog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tracktor-progress-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "job.log")

    def write(self, text, mode="a"):
        with open(self.path, mode, encoding="utf-8") as f:
            f.write(text)

    def test_it_reads_only_what_is_new_and_waits_for_a_whole_line(self):
        log = LogProgress(self.path)
        whole = run_log(4)
        cut = whole.index("σ²", len(whole) // 2) + 1                 # in the middle of σ² (two bytes in UTF-8)
        self.write(whole[:cut])
        self.assertEqual(log.read().epochs, [1, 2])
        self.write(whole[cut:])
        self.assertEqual(log.read().epochs, [1, 2, 3, 4])
        self.assertTrue(log.done())

    def test_a_long_log_is_read_over_several_calls(self):
        self.write(run_log(400))
        old, progress.READ_AT_ONCE = progress.READ_AT_ONCE, 20000
        self.addCleanup(setattr, progress, "READ_AT_ONCE", old)
        log = LogProgress(self.path)
        n = len(log.read().epochs)
        self.assertTrue(0 < n < 400 and not log.done())
        while not log.done():
            log.read()
        self.assertEqual(log.progress.epochs, list(range(1, 401)))

    def test_a_log_written_again_from_the_start(self):
        self.write(run_log(5))
        log = LogProgress(self.path)
        self.assertEqual(len(log.read().epochs), 5)
        self.write(run_log(2, start=-1.0), mode="w")
        self.assertEqual(log.read().mean, [-1.0, -1.1])

    def test_a_missing_log(self):
        log = LogProgress(self.path)
        log.read()
        self.assertTrue(log.error)


class ClusterLog(unittest.TestCase):
    """progress_script() is run with bash on local files, as the cluster would run it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tracktor-progress-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.out, self.err = os.path.join(self.dir, "job.out"), os.path.join(self.dir, "job.err")
        with open(self.out, "w") as f:
            f.write("starting\n")

    def write_err(self, text, mode="a"):
        with open(self.err, mode, encoding="utf-8") as f:
            f.write(text)

    def fetch(self, remote):
        out = subprocess.run(["bash", "-c", remote.script()], capture_output=True, text=True).stdout
        return remote.feed(out), out

    def test_the_same_values_as_reading_the_log_here(self):
        self.write_err(run_log(30) + "Traceback: x=[1]\n" + run_log(5, start=-90.0))
        remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
        here = LogProgress(self.err).read()
        self.assertEqual((remote.progress().epochs, remote.progress().mean), (here.epochs, here.mean))

    def test_only_the_new_values_travel(self):
        self.write_err(run_log(10))
        remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
        again, out = self.fetch(remote)
        self.assertEqual(out.count("Energy="), 0)
        self.assertEqual(len(again.progress().epochs), 10)
        self.write_err(bar(10, 10, -99.0))
        again, out = self.fetch(again)
        self.assertEqual(out.count("Energy="), 2)                      # the step, before and after its counter
        self.assertEqual(again.progress().epochs[-1], 11)

    def test_a_line_half_written_is_read_whole_the_next_time(self):
        whole = run_log(6)
        for cut in range(len(whole) // 2, len(whole) // 2 + 160, 7):          # anywhere in a line
            self.write_err(whole[:cut], mode="w")
            remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
            self.write_err(whole[cut:])
            remote, _ = self.fetch(remote)
            self.assertEqual(remote.progress().epochs, [1, 2, 3, 4, 5, 6], cut)

    def test_a_last_line_without_its_end_counts_once(self):
        self.write_err(run_log(3).rstrip("\r"))
        remote = RemoteProgress([self.out, self.err])
        for _ in range(3):
            remote, _ = self.fetch(remote)
            self.assertEqual(remote.progress().epochs, [1, 2, 3])

    def test_what_was_read_is_not_read_again(self):
        self.write_err(run_log(200))
        remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
        self.assertEqual(remote.offsets[self.err], os.path.getsize(self.err))
        self.assertIn(f"n={os.path.getsize(self.err)}\n", remote.script())

    def test_a_log_that_is_not_there(self):
        remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
        self.assertEqual((remote.sizes[self.err], remote.progress().epochs), (-1, []))

    def test_a_log_written_again_is_read_again(self):
        self.write_err(run_log(10))
        remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
        self.write_err(run_log(3, start=-1.0), mode="w")
        remote, _ = self.fetch(remote)                                # sees that it is shorter: forgets it
        remote, _ = self.fetch(remote)
        self.assertEqual(remote.progress().mean, [-1.0, -1.1, -1.2])

    def test_feeding_leaves_the_old_one_as_it_was(self):
        self.write_err(run_log(4))
        first = RemoteProgress([self.out, self.err])
        second, _ = self.fetch(first)
        self.assertEqual((len(first.progress().epochs), len(second.progress().epochs)), (0, 4))

    def test_out_and_err_in_one_file(self):
        self.assertEqual(RemoteProgress([self.err, self.err]).paths, [self.err])


if __name__ == "__main__":
    unittest.main()
