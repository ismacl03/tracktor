"""The charts of the progress pane (tui/plot.py) and how the panes share the terminal (model.layout)."""
import unittest

from tracktor.progress import Progress
from tracktor.tui import plot
from tracktor.tui.model import layout, panes_shown


def progress(n, start=-70.0):
    p = Progress()
    for k in range(n):
        p.feed(f"{k}/{n} Energy={start - k / 10:.3f} ± 0.050 [σ²={5 / (k + 1):.1e}, R̂=1.0{k % 9}]")
    return p


def dot_rows(lines):
    """The braille lines of a chart -> for each column of dots, the rows (from the top) that are on."""
    cols = {}
    for y, line in enumerate(lines):
        for x, ch in enumerate(line):
            bits = ord(ch) - plot.BRAILLE
            for r in range(4):
                for c in range(2):
                    if bits & plot.BITS[r][c]:
                        cols.setdefault(2 * x + c, []).append(4 * y + r)
    return cols


class Curves(unittest.TestCase):
    def test_a_falling_line_goes_down_from_corner_to_corner(self):
        cols = dot_rows(plot.curve([0, 1, 2, 3], [3, 2, 1, 0], (0, 3), (0, 3), 4, 2))
        self.assertEqual((min(cols), max(cols)), (0, 7))                  # every column of dots …
        self.assertEqual(len(cols), 8)
        self.assertEqual((cols[0], cols[7]), ([0], [7]))                  # … from the top left to the bottom right
        self.assertEqual([min(cols[c]) for c in range(8)], sorted(min(cols[c]) for c in range(8)))

    def test_values_out_of_range_stay_on_the_edge_and_nan_leaves_a_gap(self):
        cols = dot_rows(plot.curve([0, 1, 2, 3], [9, float("nan"), -9, 0], (0, 3), (0, 1), 2, 1))
        self.assertEqual(cols[0], [0])                                    # 9 > 1: at the top
        self.assertNotIn(1, cols)                                         # the gap
        self.assertEqual(cols[2], [3])                                    # -9 < 0: at the bottom

    def test_a_chart_has_its_title_its_ends_and_its_width(self):
        lines = plot.chart("Energy", [1, 2, 3], [-1.0, -2.0, -1.5], 30, 6)
        self.assertEqual(lines[0][0], "Energy")
        self.assertTrue(lines[1][0].startswith("-1.0┤"))
        self.assertTrue(lines[-1][0].startswith("-2.0┤"))
        self.assertEqual({len(t) for t, _ in lines[1:]}, {30})

    def test_the_first_tenth_of_a_run_does_not_set_the_scale(self):
        ys = [100.0] + [-1.0 - k / 100 for k in range(29)]
        lines = plot.chart("E", list(range(30)), ys, 30, 5, skip=3)
        self.assertEqual(lines[1][0].split("┤")[0], "-1.02")                # the highest after them, not 100

    def test_variance_on_a_log_scale(self):
        lines = plot.chart("σ²", [1, 2, 3], [100.0, 1.0, 0.01], 30, 6, log=True)
        self.assertEqual((lines[1][0].split("┤")[0].strip(), lines[-1][0].split("┤")[0].strip()), ("1e+02", "0.01"))


class Pane(unittest.TestCase):
    def test_a_tall_pane_stacks_the_three_charts(self):
        lines, n = plot.progress_lines(progress(50), 60, 40)
        texts = [t for t, _ in lines]
        self.assertEqual(n, 3)
        self.assertTrue(texts[0].startswith("Energy -74.9 ± 0.05   σ² 0.1   R̂ 1.04   epoch 50"))
        for title in ("Energy", "σ²  (log scale)", "R̂"):
            self.assertIn(title, texts)
        self.assertEqual(texts[-1].split(), ["1", "epoch", "50"])
        self.assertLessEqual(len(lines), 40)
        self.assertLessEqual(max(len(t) for t in texts), 60)

    def test_a_wide_and_low_pane_puts_them_side_by_side(self):
        lines, n = plot.progress_lines(progress(50), 120, 12)
        self.assertEqual(n, 3)
        self.assertEqual([t for t, _ in lines][2].split()[:3], ["Energy", "σ²", "R̂"])
        self.assertLessEqual(max(len(t) for t, _ in lines), 120)

    def test_a_small_pane_shows_one_chart_and_says_how_to_see_the_others(self):
        lines, n = plot.progress_lines(progress(50), 40, 14, which=1)
        self.assertEqual(n, 1)
        self.assertTrue(any(t.startswith("σ²  (2/3  ← →)") for t, _ in lines))
        self.assertLessEqual(len(lines), 14)

    def test_zoom_shows_the_last_epochs(self):
        lines, _ = plot.progress_lines(progress(100), 60, 40, zoom=2)
        self.assertEqual([t for t, _ in lines][-1].split(), ["91", "epoch", "100"])
        self.assertIn("showing the last tenth (z)", " ".join(t for t, _ in lines[:3]))

    def test_the_mean_of_the_last_epochs(self):
        lines, _ = plot.progress_lines(progress(20), 80, 30)
        self.assertIn("mean of the last 10 epochs: -71.45", lines[1][0])

    def test_without_r_hat_two_charts(self):
        p = Progress()
        for k in range(5):
            p.feed(f"{k}/5 Energy=-1.{k} ± 0.1 [σ²=1.0e-01]")
        lines, n = plot.progress_lines(p, 60, 30)
        self.assertEqual(n, 2)
        self.assertNotIn("R̂", [t for t, _ in lines])


class Layout(unittest.TestCase):
    def test_how_the_panes_share_the_terminal(self):
        self.assertEqual(layout(160, 45), "three")
        self.assertEqual(layout(120, 24), "side")          # a phone on its side
        self.assertEqual(layout(80, 24), "stacked")        # the classic terminal
        self.assertEqual(layout(45, 40), "stacked")        # a phone upright
        self.assertEqual(layout(60, 18), "single")         # a phone with its keyboard open

    def test_the_second_pane_is_the_progress_only_while_it_has_the_focus(self):
        self.assertEqual(panes_shown("stacked", "jobs"), ["jobs", "log"])
        self.assertEqual(panes_shown("side", "progress"), ["jobs", "progress"])
        self.assertEqual(panes_shown("single", "log"), ["log"])
        self.assertEqual(panes_shown("three", "log"), ["jobs", "log", "progress"])


if __name__ == "__main__":
    unittest.main()
