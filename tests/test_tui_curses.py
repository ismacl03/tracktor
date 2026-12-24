"""The curses interface (tui/curses_app.py), drawn on a window in memory, on the world of tui_world.py."""
import curses, unittest
from unittest import mock

from tracktor.tui import curses_app
from tracktor.tui.curses_app import ESC, CursesApp
from tui_world import World

RED = 1 << 8                      # what the fake curses.color_pair(1) gives


class NoMoreKeys(Exception):
    """The test has pressed all its keys: it stops the interface where it is."""


class FakeWindow:
    """A curses window in memory: what is written goes to a grid of characters and their attributes; get_wch()
    gives the keys of `keys` (None: no key in time), then raises NoMoreKeys."""

    def __init__(self, h=40, w=130):
        self.h, self.w, self.keys = h, w, []
        self.erase()

    def getmaxyx(self):
        return self.h, self.w

    def erase(self):
        self.chars = [[" "] * self.w for _ in range(self.h)]
        self.attrs = [[0] * self.w for _ in range(self.h)]

    def addnstr(self, y, x, text, n, attr=0):
        for i, ch in enumerate(text[:n]):
            if 0 <= y < self.h and 0 <= x + i < self.w:
                self.chars[y][x + i], self.attrs[y][x + i] = ch, attr

    def get_wch(self):
        if not self.keys:
            raise NoMoreKeys
        key = self.keys.pop(0)
        if key is None:
            raise curses.error("no input")
        return key

    def keypad(self, flag):
        pass

    def timeout(self, ms):
        pass

    def refresh(self):
        pass

    def text(self):
        return "\n".join("".join(row).rstrip() for row in self.chars)

    def find(self, text):
        """(row, column) where text is on the screen."""
        for y, row in enumerate(self.chars):
            x = "".join(row).find(text)
            if x >= 0:
                return y, x
        raise AssertionError(f"{text!r} is not on the screen:\n{self.text()}")


class CursesInterface(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.beeps = []
        fake = dict(curs_set=lambda n: None, set_escdelay=lambda ms: None, mousemask=lambda m: (m, 0),
                    has_colors=lambda: True, start_color=lambda: None, use_default_colors=lambda: None,
                    init_pair=lambda *a: None, color_pair=lambda i: i << 8, beep=lambda: self.beeps.append(1))
        for name, value in fake.items():
            p = mock.patch.object(curses_app.curses, name, value)
            p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(curses_app.curses, "COLORS", 256, create=True)
        p.start(); self.addCleanup(p.stop)
        self.scr = FakeWindow()
        self.app = CursesApp(self.scr, self.world.monitor())

    def press(self, *keys, select=None, tab=None):
        """Run the interface with these keys (after choosing the line with key `select`) -> the screen after them."""
        if tab:
            self.app.tab = tab
        if select:
            self.app.setup(); self.app.draw()
            self.app.select(next(i for i, l in enumerate(self.app.lines) if l.key == select))
        self.scr.keys, self.app.done = list(keys), False
        try:
            self.app.loop()
        except NoMoreKeys:
            pass
        return self.scr.text()

    def test_both_lists_and_the_log_of_the_selected_job(self):
        screen = self.press(select=("local", "N25", 101))
        for text in ("Tracktor   ·", "▾ Local   ·   1 running", "● N25", "▾ alpha   ·   2 running, 5 queued",
                     "not connected (press l to log in)", "N25  —", "step 2"):
            self.assertIn(text, screen)
        self.assertIn("\n  crash  ", self.press("\t"))

    def test_the_keys_move_the_selection_and_its_log_follows(self):
        screen = self.press(curses.KEY_DOWN, curses.KEY_DOWN, curses.KEY_DOWN, select=("local", "N25", 101))
        self.assertEqual(self.app.keys["run"], ("alpha", "8"))       # down skips the column titles
        self.assertIn("ViT2D  —  alpha  ·  job 8", screen)

    def test_e_shows_the_errors_of_a_cluster_job(self):
        self.assertIn("epoch 2", self.press(select=("alpha", "7")))
        screen = self.press("e")
        self.assertIn("warning: slow", screen)
        self.assertIn(" .out  [.err]", screen)

    def test_enter_unfolds_an_array(self):
        self.assertIn("      ● sweep  [9_1]", self.press("\n", select=("alpha", "array", "9")))

    def test_cancel_asks_first(self):
        screen = self.press("c", None, select=("alpha", "7"))
        self.assertIn("Cancel «CvT3» (job 7) on alpha?", screen)
        self.assertIn("[y] Yes", screen)
        self.press("e", "c", "\t")                               # the keys of the list wait
        self.assertEqual((self.app.stream, self.app.tab, self.world.cancelled), ("out", "run", []))
        self.press("y")
        self.assertEqual(self.world.cancelled, ["7"])

    def test_escape_answers_no(self):
        self.press("k", ESC, select=("local", "N25", 101))
        self.assertEqual(self.world.stopped, [])

    def test_a_key_that_does_not_apply_beeps(self):
        self.press("c", select=("local", "N25", 101))
        self.assertEqual((self.beeps, self.app.modal), ([1], None))

    def test_search_the_history(self):
        screen = self.press("/", "c", "r", "a", "\n")
        self.assertIn("crash", screen)
        self.assertNotIn("broken", screen)
        self.assertIn("broken", self.press("/", ESC))

    def test_failures_are_red(self):
        self.press(tab="hist")
        y, x = self.scr.find("error 1")
        self.assertEqual(self.scr.attrs[y][x], RED)

    def test_brackets_scroll_the_log_and_the_end_follows_it_again(self):
        self.press(tab="hist", select=("alpha", "6"))
        self.assertIn("step 299", self.scr.text())
        self.assertNotIn("step 299", self.press("[", "["))
        self.assertIn("step 299", self.press("}"))
        self.press("[", "]", "]")                                  # down to the end again: it follows it
        self.assertTrue(self.app.follow)

    def test_find_in_the_log(self):
        screen = self.press("\x06", "1", "0", "\n", tab="hist", select=("alpha", "6"))
        self.assertIn("find «10»: 1/", screen)
        y, x = self.scr.find("step 10")
        self.assertEqual(self.scr.chars[y][x + 5:x + 7], ["1", "0"])

    def test_the_help_lists_every_key_and_any_key_closes_it(self):
        screen = self.press("?", None)
        for key, (_, what) in curses_app.KEYS.items():
            self.assertIn(what, screen)
        self.press("z")
        self.assertIsNone(self.app.modal)


if __name__ == "__main__":
    unittest.main()
