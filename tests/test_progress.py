"""The progress of a job read from its log (progress.py): NetKet's progress bar, lines per step and other bars,
locally and with the cluster's command (run here with bash on a file)."""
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


def step_line(n, f, label="run_a", more=""):
    return f"[{label}] {n:6d} 2.647s/step | MC E={f / 2:.4f} S2=26.8898 F={f:.4f} | |g| median 72.46 clipped 1.00{more}\n"


# A log with everything around its steps that is not one: settings, warnings, skipped steps, final and evaluation lines
STEP_LOG = ("Node: n1  Date: Thu Dec 24 12:22:38 2026  train.py --N 100 --steps 5000 --lr 3e-4 --seed 3\n"
            "[run_a] N=64 T=2.5 chi=16 arch=vit:r=1,win=plus M=1024 steps=2500 lr=0.001  [CudaDevice(id=0)]\n"
            "E1224 12:23:04.458104 3491211 cuda_timer.cc:87] Delay kernel timed out: accuracy=0.1\n"
            "[run_a] fast step: one_pass=1 fuse=1\n"
            "  1) mod/2020 => mod/2025\n"
            "[run_a]     20 5.021s/paso | MC E=-107.51 S2=47.61 S2_G=49.09 F_G=-254.77 | |g|=75.6 lr=0.001 | beta=0.35\n"
            "[run_a] paso 24: no finito (E=-107.9, S2=nan), se salta (164 en total)\n"
            "[run_a]     40 5.021s/paso | MC E=-108.11 S2=48.09 S2_G=48.97 F_G=-255.03 | |g|=43.8 lr=0.001 | beta=0.34\n"
            "[run_a]     60 5.021s/paso | MC E=-108.45 S2=46.80 S2_G=nan F_G=-255.22 | |g|=49.9 lr=0.001 | beta=0.36\n"
            "[run_a] FINAL last: E=-108.719±0.060 S2=47.5±0.3 F=-255.3\n"
            "[run_a] T=1.8 m2=0.8566±0.0013 E/N=-2.28255±0.00029 VarH/(2T²)=0.113  (292 s)\n")


def read(text):
    p = Progress()
    for item in read_items(text):
        p.feed(item)
    return p


class StepLines(unittest.TestCase):
    """Lines with a step number and name=value pairs, whatever program prints them."""

    def test_only_the_steps_of_a_log(self):
        p = read(STEP_LOG)
        self.assertEqual((p.epochs, p.unit), ([20, 40, 60], "step"))
        self.assertEqual((p.name, p.mean), ("F_G", [-254.77, -255.03, -255.22]))      # what is minimised, not E
        self.assertEqual(p.charts(), ["F_G", "E", "S2", "S2_G", "|g|", "beta"])       # lr never changes
        self.assertTrue(math.isnan(p.values("S2_G")[2]))

    def test_errors_and_a_word_before_the_number(self):
        p = read("step   2840  E/N=-1.70872317±2.1e-04  rel=+6.12e-05  |d|=8.82e-02  0.79 s/step\n"
                 "step   2860  E/N=-1.70882317±2.0e-04  rel=-6.02e-05  |d|=8.81e-02  0.79 s/step\n")
        self.assertEqual((p.epochs, p.name, p.err), ([2840, 2860], "E/N", [2.1e-4, 2.0e-4]))
        self.assertEqual(p.values("rel"), [6.12e-5, -6.02e-5])

    def test_other_ways_to_write_a_step(self):
        for text in ("Epoch {n}/9, loss: {v}, acc: 0.{n}", "2026-12-24 12:00:00 INFO iter={n} loss={v} acc=0.{n}",
                     "epoch 1 | step {n} | loss = {v} | acc = 0.{n} | time 12:30:01", "{n}/9 loss={v} acc=0.{n}"):
            p = read("".join(text.format(n=n, v=1 / n) + "\n" for n in (1, 2, 4)))
            self.assertEqual((p.epochs, p.charts(), p.mean), ([1, 2, 4], ["loss", "acc"], [1.0, 0.5, 0.25]), text)

    def test_the_steps_go_on_across_stages(self):
        p = read("".join(step_line(n, -n) for n in (1, 250, 500)) +
                 "".join(step_line(n, -n, "run_b") for n in (1, 250)))
        self.assertEqual(p.epochs, [1, 250, 500, 501, 750])

    def test_training_and_validation_lines_of_a_step(self):
        p = read("step 10 loss=0.5\nstep 10 val_loss=0.7\nstep 20 loss=0.4\nstep 20 val_loss=0.6\n")
        self.assertEqual((p.epochs, p.mean, p.values("val_loss")), ([10, 20], [0.5, 0.4], [0.7, 0.6]))

    def test_equal_values_at_other_steps_are_other_steps(self):
        self.assertEqual(read("step 1 loss=0.5\nstep 2 loss=0.5\nstep 3 loss=0.5\n").epochs, [1, 2, 3])

    def test_what_is_minimised_goes_first(self):
        for names, main in ((("E", "S2", "F"), "F"), (("acc", "loss"), "loss"), (("acc", "E"), "E"),
                            (("x", "y"), "x")):
            p = read("".join(f"step {n} " + " ".join(f"{k}={n}.5" for k in names) + "\n" for n in range(3)))
            self.assertEqual(p.name, main)

    def test_a_line_alone_is_not_the_progress_of_a_bar(self):
        p = read("Step 1: building N=36\n" + "".join(f" {k}/9 [00:01<00:02, 1.7it/s, loss=0.{k}]\r" for k in range(5)))
        self.assertEqual((p.source, p.epochs, p.mean[-1]), ("bar", [1, 2, 3, 4, 5], 0.4))

    def test_netket_is_shown_when_there_is_both(self):
        p = read(run_log(3) + "".join(f"step {k} loss=0.{k}\n" for k in range(9)))
        self.assertEqual((p.name, p.epochs, p.unit), ("Energy", [1, 2, 3], "epoch"))
        self.assertEqual(p.charts(), ["Energy", "σ²", "R̂"])


class ShownFirst(unittest.TestCase):
    """The quantities chosen in Settings go first; without them, or in a log that has none, nothing changes."""

    def test_the_chosen_ones_in_their_order(self):
        p = read(STEP_LOG)
        p.first = ("S2", "loss", "E")
        self.assertEqual((p.name, p.charts()[:3], p.mean[0]), ("S2", ["S2", "E", "F_G"], 47.61))
        p.first = ("lr",)                                             # also one that never changes
        self.assertEqual(p.charts()[:2], ["lr", "F_G"])

    def test_a_log_without_them(self):
        p = read(run_log(3))
        p.first = ("F", "loss")
        self.assertEqual((p.name, p.charts()), ("Energy", ["Energy", "σ²", "R̂"]))

    def test_they_choose_between_the_bar_and_the_lines(self):
        p = read(run_log(3) + "".join(f"step {k} F=-0.{k}\n" for k in range(1, 6)))
        self.assertEqual(p.name, "Energy")
        p.first = ("F",)
        self.assertEqual((p.name, p.epochs), ("F", [1, 2, 3, 4, 5]))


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

    def test_the_same_steps_as_reading_the_log_here(self):
        bars = "".join(f" {k}/9 [00:01<00:02, 1.7it/s, loss=0.{k}, acc=0.1{k}]\r" for k in range(5))
        for text in (STEP_LOG, bars, "INFO epoch 1 loss: 0.5\nINFO epoch 2 loss: 0.4\n", run_log(3) + STEP_LOG):
            self.write_err(text, mode="w")
            remote, out = self.fetch(RemoteProgress([self.out, self.err]))
            here = LogProgress(self.err).read()
            self.assertTrue(here.epochs)
            self.assertEqual((remote.progress().epochs, repr(remote.progress().shown.values)),
                             (here.epochs, repr(here.shown.values)))
            for word in ("[run_a]", "FINAL", "chi=16", "Node"):                     # nor what is not a step
                self.assertNotIn(word, out)

    def test_the_log_with_the_chosen_quantities(self):
        with open(self.out, "a") as f:
            f.write("step 1 F=-1.0\nstep 2 F=-2.0\n")
        self.write_err(run_log(5))
        remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
        self.assertEqual((remote.progress().name, remote.progress(["F"]).name, remote.progress().name),
                         ("Energy", "F", "Energy"))

    def test_a_step_line_half_written(self):
        whole = "".join(step_line(n, -100 - n) for n in (1, 250, 500))
        first = len(step_line(1, -101)) + len(step_line(250, -350))
        for cut in range(first, len(whole)):                                   # also in the middle of a number
            self.write_err(whole[:cut], mode="w")
            remote, _ = self.fetch(RemoteProgress([self.out, self.err]))
            self.write_err(whole[cut:])
            remote, _ = self.fetch(remote)
            self.assertEqual((remote.progress().epochs, remote.progress().mean), ([1, 250, 500], [-101, -350, -600]),
                             whole[first:cut])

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
