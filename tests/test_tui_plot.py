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
        self.assertTrue(any(t.startswith("σ²  (2/3  g)") for t, _ in lines))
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


class Boxes(unittest.TestCase):
    """The charts in boxes, their titles in the borders (a terminal of a normal size, or full screen)."""

    def lines(self, width, height, **kw):
        lines, n = plot.progress_lines(progress(50), width, height, title="job 7", boxed=True, **kw)
        return [t for t, _ in lines], n

    def test_stacked_each_in_its_box(self):
        lines, n = self.lines(60, 40)
        self.assertEqual(n, 3)
        self.assertEqual([l[:6] for l in lines if l.startswith("┌")], ["┌─ Ene", "┌─ σ² ", "┌─ R̂ "])
        self.assertTrue(lines[0].endswith(" job 7 ─┐"))
        self.assertTrue(lines[0].startswith("┌─ Energy -74.9 ± 0.05 ─"))
        self.assertIn(" log scale ─┐", lines[len(lines) // 3 + 1])
        self.assertTrue(lines[-1].endswith(" epoch 50 · showing the whole run (z) ─┘"))
        self.assertEqual(({len(l) for l in lines}, len(lines)), ({60}, 40))

    def test_side_by_side(self):
        lines, n = self.lines(120, 14)
        self.assertEqual((n, lines[0].count("┌─")), (3, 3))
        self.assertEqual({len(l) for l in lines}, {120})

    def test_one_at_a_time(self):
        lines, n = self.lines(44, 12, which=1)
        self.assertEqual((n, lines[0][:8]), (1, "┌─ σ² 0."))
        self.assertIn("2/3 g", lines[-1])

    def test_the_job_above_the_boxes_when_it_does_not_fit_in_the_border(self):
        lines, _ = plot.progress_lines(progress(50), 44, 40, title="a job with a very long name indeed", boxed=True)
        self.assertEqual(lines[0][0], "a job with a very long name indeed")
        self.assertTrue(lines[1][0].startswith("┌─ Energy"))

    def test_too_small_for_boxes(self):
        lines, n = self.lines(20, 5)
        self.assertFalse(any(l.startswith("┌") for l in lines))

    def test_the_colours_of_each_chart(self):
        lines, _ = plot.progress_lines(progress(50), 60, 40, boxed=True)
        colours = {name for _, styles in lines for _, _, name in styles}
        self.assertTrue({"plot", "plot2", "plot3", "dim"} <= colours)


class ManyQuantities(unittest.TestCase):
    """A log with more quantities than fit together: the main ones first, the others in the next pages."""

    def setUp(self):
        self.progress = Progress()
        for k in range(1, 31):
            self.progress.feed(f"[run] {k * 50} 2.6s/step | MC E={-9 - k} S2=2{k}.5 S2_G=3{k}.5 F_G={-20 - k} | "
                               f"|g|={10 ** (4 - k / 10)} beta=0.{k}")

    def heads(self, width, height, **kw):
        lines, n = plot.progress_lines(self.progress, width, height, boxed=True, title="job", **kw)
        self.assertEqual({len(t) for t, _ in lines}, {width})
        self.assertEqual(len(lines), height)
        return [t.split()[1] for text, _ in lines for t in text.split("┌")[1:]], n, lines

    def test_three_a_page_and_round(self):
        for size in ((80, 40), (150, 14)):
            for which, names in ((0, ["F_G", "E", "S2"]), (1, ["S2_G", "|g|", "beta"]), (2, ["F_G", "E", "S2"]),
                                 (-1, ["S2_G", "|g|", "beta"])):
                got, n, lines = self.heads(*size, which=which)
                self.assertEqual((got, n), (names, 3))
            self.assertIn("4–6/6 g", lines[-1][0])

    def test_one_a_page_in_a_small_pane(self):
        self.assertEqual([self.heads(44, 12, which=w)[0] for w in range(6)],
                         [["F_G"], ["E"], ["S2"], ["S2_G"], ["|g|"], ["beta"]])

    def test_plain(self):
        for size in ((60, 40), (120, 12), (40, 14)):
            for which in range(6):
                lines, n = plot.progress_lines(self.progress, *size, which=which)
                self.assertTrue(n and len(lines) <= size[1] and max(len(t) for t, _ in lines) <= size[0], size)
        self.assertIn("step 1500", plot.progress_lines(self.progress, 60, 40)[0][0][0])

    def test_steps_and_scales(self):
        _, _, lines = self.heads(80, 40, which=1)
        self.assertIn("log scale", "".join(t for t, _ in lines if "|g|" in t))              # over several decades
        self.assertTrue(lines[-2][0].strip("│ ").endswith("1500"))
        self.assertIn("step 1500 · showing the whole run (z)", lines[-1][0])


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
