"""The plots in the window (ui/plots.py, ui/logview.py): what is drawn, and the button that puts them in the place of
the log.  Offscreen, with its files in a temporary folder."""
import os, shutil, tempfile, unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest("PyQt6 is not installed")

from tracktor import config
from tracktor.config import DEFAULTS, S
from tracktor.progress import Progress
from tracktor.ui import main_window
from tracktor.ui.plots import PlotsView, thinned, ticks, value_ticks

app = QApplication.instance() or QApplication([])


def steps(n):
    return "".join(f"[run] {k * 10} 2.6s/step | E={-k}.5 F={-2 * k}.5 |g|={10 ** (k / 10):.3f} lr=0.01\n"
                   for k in range(1, n + 1))


class Axes(unittest.TestCase):
    def test_round_values_and_never_one_alone(self):
        self.assertEqual(ticks(0, 100, 6)[0], [0, 20, 40, 60, 80, 100])
        for lo, hi in ((-266.2, -247.1), (-0.0003, 0.0009), (48.0, 50.6), (0.021, 0.36), (1, 4480), (-9.99, -9.98)):
            for about in (2, 3, 6):
                values, _ = ticks(lo, hi, about)
                self.assertGreaterEqual(len(values), 2, (lo, hi, about))
                self.assertTrue(all(lo <= v <= hi for v in values))
                labels = [t for _, t in value_ticks(lo, hi, False, about)]
                self.assertEqual(len(set(labels)), len(labels), labels)

    def test_decades_on_a_log_scale(self):
        self.assertEqual(value_ticks(-2.1, 1.2, True, 6), [(-2, "0.01"), (-1, "0.1"), (0, "1"), (1, "10")])

    def test_a_long_curve_keeps_its_ends_and_its_peaks(self):
        points = [(k / 100, 500.0 if k == 4321 else k % 7) for k in range(10000)]
        out = thinned(points, 100)
        self.assertLess(len(out), 500)
        self.assertEqual((out[0], out[-1]), (points[0], points[-1]))
        self.assertIn(points[4321], out)


class Window(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tracktor-plots-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name in ("SETTINGS_FILE", "CLUSTERS_FILE"):
            p = mock.patch.object(config, name, os.path.join(self.dir, name)); p.start(); self.addCleanup(p.stop)
        for name in ("tg_init", "tg_bot_init", "tg_show_errors", "updates_init", "update_check_tick", "setup_tray",
                     "update_tray"):
            p = mock.patch.object(main_window.Main, name, lambda *a, **k: None); p.start(); self.addCleanup(p.stop)
        for name in ("tg_agent", "tg_agent_input"):
            p = mock.patch.object(main_window.Main, name, mock.Mock(), create=True); p.start(); self.addCleanup(p.stop)
        for name in ("running_jobs", "history"):
            p = mock.patch.object(main_window, name, lambda: []); p.start(); self.addCleanup(p.stop)
        self.addCleanup(S.update, {k: d[0] for k, d in DEFAULTS.items()})
        self.w = main_window.Main()
        self.addCleanup(self.w.deleteLater); self.addCleanup(self.w.timer.stop)
        self.w.resize(1000, 700); self.w.show(); self.addCleanup(self.w.hide)

    def job(self, label, text):
        path = os.path.join(self.dir, label)
        with open(path, "w") as f:
            f.write(text)
        return dict(kind="local", label=label, log=path, key=("local", label, 1), running=False)

    def names(self):
        return [p.name for p in self.w.plots.plots]

    def shown(self):
        return "plots" if self.w.plots.isVisible() else "log" if self.w.log_split.isVisible() else None

    def test_the_button_puts_the_plots_where_the_log_was(self):
        self.w.open_info(self.job("a", steps(30)))
        self.assertEqual((self.shown(), self.w.out_btn.text()), ("log", "Log"))
        self.w.plot_btn.click()
        self.assertEqual((self.shown(), self.names()), ("plots", ["F", "E", "|g|"]))
        self.w.grab()                                                            # they are drawn without errors
        self.assertEqual([p.log for p in self.w.plots.plots], [False, False, True])
        self.w.out_btn.click()
        self.assertEqual(self.shown(), "log")
        self.assertIn("[run] 300", self.w.out.toPlainText())

    def test_the_next_job_stays_on_its_plots_and_each_tab_keeps_its_view(self):
        self.w.open_info(self.job("a", steps(30)))
        self.w.plot_btn.click()
        self.w.open_info(self.job("b", steps(5).replace("F=", "loss=")))
        self.assertEqual((self.shown(), self.names()[0]), ("plots", "loss"))
        self.w.open_info(self.job("c", "nothing\n"), new=True)
        self.assertIn("No progress in its log", self.w.plots.info.text())
        self.w.out_btn.click()
        self.w.logtabs.setCurrentIndex(0)
        self.assertEqual(self.shown(), "plots")
        self.w.close_tab(0); self.w.close_tab(0)
        self.assertEqual((self.shown(), self.w.plot_btn.isVisible()), ("log", False))

    def test_it_grows_with_the_log(self):
        job = self.job("a", steps(30))
        self.w.open_info(job); self.w.plot_btn.click()
        with open(job["log"], "a") as f:
            f.write("[run] 310 2.6s/step | E=-1.0 F=-99.0 |g|=1.0 lr=0.01\n")
        self.w.refresh()
        self.assertEqual((self.w.plots.plots[0].xs[-1], self.w.plots.plots[0].title), (310, "F -99"))

    def test_ranges_and_the_step_under_the_mouse(self):
        self.w.open_info(self.job("a", steps(100))); self.w.plot_btn.click()
        self.w.plots.ranges.button(2).click()
        self.assertEqual(self.w.plots.plots[1].xs, list(range(910, 1001, 10)))
        self.w.plots.plots[0].hovered.emit(3); self.w.grab()
        self.assertEqual([p.at for p in self.w.plots.plots], [3, 3, 3])

    def test_the_search_goes_to_the_log(self):
        self.w.open_info(self.job("a", steps(30))); self.w.plot_btn.click()
        self.w.open_find()
        self.assertEqual(self.shown(), "log")

    def test_settings(self):
        S.update(plots_open=True, plots_first="E", plots_hide="|g|", plots_cols=2)
        self.w.open_info(self.job("a", steps(30)))
        self.assertEqual((self.shown(), self.names(), self.w.plots.cols), ("plots", ["E", "F"], 2))
        self.w.open_info(self.job("b", "nothing to plot\n"), new=True)
        self.assertEqual(self.shown(), "log")                                    # it has none: its log
        S.update(plots_hide="", plots_scale="linear")
        self.w.logtabs.setCurrentIndex(0)
        self.assertEqual([p.log for p in self.w.plots.plots], [False] * 3)

    def test_the_settings_dialog_keeps_the_names(self):
        S.update(plots_first="F")
        d = main_window.SettingsDialog(self.w)
        self.addCleanup(d.deleteLater)
        self.assertEqual(d.w["plots_first"].text(), "F")
        d.w["plots_first"].setText(" loss,, E ")
        self.assertEqual(d.values()["plots_first"], "loss, E")
        d.defaults()
        self.assertEqual(d.values()["plots_first"], "")

    def test_everything_hidden(self):
        view = PlotsView(); p = Progress()
        for k in range(3):
            p.feed(f"step {k} loss={k}.5")
        p.hidden = ("loss",)
        view.show_progress(p, "", 1)
        self.assertIn("hidden", view.info.text())


if __name__ == "__main__":
    unittest.main()
