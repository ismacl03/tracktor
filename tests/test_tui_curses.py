"""The curses interface (tui/curses_app.py, curses_boxes.py), drawn on a window in memory, on the world of
tui_world.py."""
import curses, json, os, unittest
from unittest import mock

from tracktor import config
from tracktor.config import S
from tracktor.tui import curses_app, curses_boxes
from tracktor.tui.curses_app import CursesApp
from test_progress import run_log
from tui_world import World

RED = 1 << 8                      # what the fake curses.color_pair(1) gives
ESC, TAB, ENTER, CTRL_F = "\x1b", "\t", "\n", "\x06"
UP, DOWN, LEFT, RIGHT = curses.KEY_UP, curses.KEY_DOWN, curses.KEY_LEFT, curses.KEY_RIGHT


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
    SIZE, PREFS = (40, 130), None

    def setUp(self):
        self.world = World().start(self, self.PREFS)
        self.world.logs["6"] = ("".join(f"step {k}\n" for k in range(300)), run_log(40))
        self.beeps = []
        fake = dict(curs_set=lambda n: None, set_escdelay=lambda ms: None, mousemask=lambda m: (m, 0),
                    has_colors=lambda: True, start_color=lambda: None, use_default_colors=lambda: None,
                    init_pair=lambda *a: None, color_pair=lambda i: i << 8, beep=lambda: self.beeps.append(1))
        for module in (curses_app, curses_boxes):
            for name, value in fake.items():
                p = mock.patch.object(module.curses, name, value)
                p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(curses_app.curses, "COLORS", 256, create=True)
        p.start(); self.addCleanup(p.stop)
        self.scr = FakeWindow(*self.SIZE)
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


class TheTractor(CursesInterface):
    def yellow(self):
        look = self.app.attrs["tractor"]
        return {(y, x) for y, row in enumerate(self.scr.attrs) for x, attr in enumerate(row) if attr == look}

    def test_it_drives_where_the_log_goes_until_a_job_is_chosen(self):
        self.press(*[None] * 15)
        first = self.yellow()
        self.press(*[None] * 5)
        self.assertTrue(first and self.yellow() and first != self.yellow())
        y, x, h, w = self.app.tractor_area
        self.assertTrue(all(y <= a < y + h and x <= b < x + w for a, b in self.yellow()))
        self.assertIn("Choose a job to see its log", self.scr.text())
        self.press(None, select=("alpha", "7"))
        self.assertEqual((self.yellow(), self.app.tractor_area), (set(), None))

    def test_it_waits_under_a_box(self):
        self.press("\x1b", None, None, None)
        self.assertIsNotNone(self.app.modal)
        self.assertEqual(self.app.frame, 0)


class MainScreen(CursesInterface):
    def test_both_lists_and_the_log_of_the_selected_job(self):
        screen = self.press(select=("local", "N25", 101))
        for text in ("Tracktor   ·", "▾ Local   ·   1 running", "● N25", "▾ alpha   ·   2 running, 5 queued",
                     "not connected (press l to log in)", "N25  —", "step 2"):
            self.assertIn(text, screen)
        self.assertIn("  crash  ", self.press("h"))                       # h: History

    def test_the_keys_move_the_selection_and_its_log_follows(self):
        screen = self.press(DOWN, DOWN, DOWN, select=("local", "N25", 101))
        self.assertEqual(self.app.keys["run"], ("alpha", "8"))       # down skips the column titles
        self.assertIn("ViT2D  —  alpha  ·  job 8", screen)

    def test_e_shows_the_errors_of_a_cluster_job(self):
        self.assertIn("epoch 2", self.press(select=("alpha", "7")))
        screen = self.press("e")
        self.assertIn("warning: slow", screen)
        self.assertIn(" .out  [.err]", screen)

    def test_enter_unfolds_an_array(self):
        self.assertIn("      ● sweep  [9_1]", self.press(ENTER, select=("alpha", "array", "9")))

    def test_cancel_asks_first(self):
        screen = self.press("c", None, select=("alpha", "7"))
        self.assertIn("Cancel «CvT3» (job 7) on alpha?", screen)
        self.assertIn("[y] Yes", screen)
        self.press("e", "c", TAB)                               # the keys of the main screen wait
        self.assertEqual((self.app.stream, self.app.focus_pane, self.world.cancelled), ("out", "jobs", []))
        self.press("y")
        self.assertEqual(self.world.cancelled, ["7"])

    def test_escape_answers_no(self):
        self.press("k", ESC, select=("local", "N25", 101))
        self.assertEqual((self.world.stopped, self.app.modal), ([], None))

    def test_a_key_that_does_not_apply_beeps(self):
        self.press("c", select=("local", "N25", 101))
        self.assertEqual((self.beeps, self.app.modal), ([1], None))

    def test_search_the_history(self):
        screen = self.press("/", "c", "r", "a", ENTER)
        self.assertIn("crash", screen)
        self.assertNotIn("broken", screen)
        self.assertIn("broken", self.press("/", ESC))
        self.assertIsNone(self.app.modal)                       # Esc closed the search, not the menu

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
        screen = self.press(CTRL_F, "1", "0", ENTER, tab="hist", select=("alpha", "6"))
        self.assertIn("find «10»: 1/", screen)
        y, x = self.scr.find("step 10")
        self.assertEqual(self.scr.chars[y][x + 5:x + 7], ["1", "0"])


class Panes(CursesInterface):
    def test_enter_shows_the_charts_where_the_log_was_and_they_follow_the_list(self):
        self.assertIn("step 299", self.press(tab="hist", select=("alpha", "6")))
        screen = self.press(ENTER)
        self.assertEqual((self.app.mode, self.app.focus_pane), ("stacked", "jobs"))   # the list keeps the keys …
        self.assertIn("Energy -73.9 ± 0.07", screen)
        self.assertNotIn("step 299", screen)
        self.assertIn("broken  —  alpha  ·  job 5", self.press(DOWN))               # … and the charts follow it
        self.assertIn("Traceback", self.press(TAB))                                  # jobs -> log

    def test_a_click_on_a_job_shows_its_log_and_its_charts(self):
        self.press(ENTER, tab="hist", select=("alpha", "6"))                         # the charts beside the list
        y, x = self.scr.find("broken")
        click = mock.patch.object(curses_app.curses, "getmouse", lambda: (0, x, y, 0, curses.BUTTON1_CLICKED))
        with click:
            screen = self.press(curses.KEY_MOUSE)
        self.assertEqual(self.app.mon.chosen["key"], ("alpha", "5"))
        self.assertIn("broken  —  alpha  ·  job 5", screen)
        self.assertEqual(self.app.second, "progress")                                # the click kept the charts

    def test_the_log_moves_sideways_or_wraps(self):
        self.world.logs["7"] = ("abc" + "x" * 400 + "\n", "")
        self.press(TAB, select=("alpha", "7"))
        self.assertIn(" abcxxx", self.scr.text())
        self.assertNotIn("abc", self.press(RIGHT))
        screen = self.press("w")
        self.assertIn(" abcxxx", screen)
        self.assertGreater(screen.count("xxxxxxxxxx"), 3)        # the long line in pieces


class SmallScreen(CursesInterface):
    SIZE = (16, 50)

    def test_no_boxes(self):
        self.assertNotIn("┌─ Jobs", self.press(None))

    def test_one_pane_at_a_time(self):
        screen = self.press(tab="hist", select=("alpha", "6"))
        self.assertEqual(self.app.mode, "single")
        self.assertIn("▾ alpha", screen)
        self.assertNotIn("step 299", screen)
        screen = self.press(TAB)
        self.assertIn("step 299", screen)
        self.assertNotIn("▾ alpha", screen)
        screen = self.press(TAB)                                      # the charts of the selected job
        self.assertIn("Energy  (1/3  g)", screen)
        self.assertIn("σ²  (2/3  g)", self.press("g"))
        self.assertIn("broken  —  alpha  ·  job 5", self.press(RIGHT))   # the arrows: another job


class Boxes(CursesInterface):
    def test_a_normal_terminal_draws_its_panes_in_boxes(self):
        screen = self.press(select=("alpha", "7"))
        self.assertIn("┌─ Jobs ─", screen)
        self.assertIn("┌─ Log · CvT3 ─", screen)

    def test_the_arrows_move_the_log_from_the_list(self):
        self.world.logs["7"] = ("abc" + "x" * 400 + "\n", "")
        self.assertIn("│ abcxxx", self.press(select=("alpha", "7")))
        screen = self.press(RIGHT)
        self.assertEqual((self.app.focus_pane, self.app.tab), ("jobs", "run"))
        self.assertNotIn("abc", screen)
        self.assertIn("│ abcxxx", self.press(LEFT))

    def test_a_tap_on_the_keys_at_the_bottom(self):
        self.world.logs["7"] = ("abc" + "x" * 400 + "\n", "")
        screen = self.press(select=("alpha", "7"))
        y, x = self.scr.find("◀ ▶ log")
        click = mock.patch.object(curses_app.curses, "getmouse", lambda: (0, x + 2, y, 0, curses.BUTTON1_CLICKED))
        with click:
            self.assertNotIn("abc", self.press(curses.KEY_MOUSE))
        self.assertIn("abc", screen)


class FullScreen(CursesInterface):
    def test_enter_again_or_f_puts_the_progress_in_full_screen(self):
        self.press(tab="hist", select=("alpha", "6"))
        screen = self.press(ENTER, ENTER)
        self.assertTrue(self.app.fullscreen)
        self.assertNotIn("Tracktor   ·", screen)                          # only the charts
        self.assertIn("┌─ Energy -73.9 ± 0.07 ─", screen)
        self.assertIn("job 6  ·  2/3", screen)
        self.assertIn("↑ ↓ ← →: another job", screen)
        self.press("c", "h")                                             # the other keys wait
        self.assertEqual((self.app.fullscreen, self.app.modal, self.app.tab), (True, None, "hist"))
        self.press(ESC)
        self.assertFalse(self.app.fullscreen)
        self.press("F")                                                  # from the list
        self.assertTrue(self.app.fullscreen)

    def test_in_full_screen_the_arrows_go_from_job_to_job(self):
        self.press("F", tab="hist", select=("alpha", "6"))
        screen = self.press(DOWN)
        self.assertIn("job 5  ·  3/3", screen)
        self.assertEqual(self.app.mon.chosen["key"], ("alpha", "5"))       # its log too
        self.assertIn("crash  —", self.press(LEFT, UP))
        self.assertIn("crash  —", self.press(UP))                         # the first one: it stays
        self.assertEqual(self.beeps, [1])
        self.assertIn("job 6  ·  2/3", self.press(RIGHT))
        self.assertTrue(self.app.fullscreen)


class SmallFullScreen(CursesInterface):
    SIZE = (12, 44)

    def test_tab_shows_another_chart_when_only_one_fits(self):
        screen = self.press("F", tab="hist", select=("alpha", "6"))
        self.assertIn("1/3 Tab", screen)
        self.assertIn("┌─ σ² 5.5", self.press(TAB))
        self.assertTrue(self.app.fullscreen)


class Menu(CursesInterface):
    def test_escape_opens_the_menu_and_settings_change_a_setting(self):
        self.assertIn("Controls (keys)", self.press(ESC))
        self.press(ENTER)
        page = self.app.page
        self.assertIsInstance(page, curses_boxes.SettingsPage)
        page.index = next(i for i, r in enumerate(page.items) if r.key == "show_gpus")
        self.press(ENTER)
        self.assertFalse(S["show_gpus"])
        with open(config.SETTINGS_FILE) as f:
            self.assertFalse(json.load(f)["show_gpus"])
        page.index = next(i for i, r in enumerate(page.items) if r.key == "local_every")
        self.press(ENTER, "\x7f", "5", ENTER)
        self.assertEqual(S["local_every"], 5)
        self.press(ESC)
        self.assertIsNone(self.app.page)

    def test_the_charts_shown_first_are_typed(self):
        self.press(ESC, ENTER)
        page = self.app.page
        page.index = next(i for i, r in enumerate(page.items) if r.key == "plots_first")
        self.assertIn("Plots shown first: F, E", self.press(ENTER, "F", ",", "E", ENTER))
        self.assertEqual(S["plots_first"], "F, E")

    def test_a_wrong_number_is_refused(self):
        self.press(ESC, ENTER)
        page = self.app.page
        page.index = next(i for i, r in enumerate(page.items) if r.key == "tg_tail")
        self.assertIn("a whole number from 0 to 200", self.press(ENTER, "9", "9", "9", ENTER))
        self.assertEqual(S["tg_tail"], 30)

    def test_controls_change_a_key(self):
        self.assertIn("next pane: jobs → log → progress", self.press("?"))
        page = self.app.page
        page.index = page.commands.index("filter")
        self.assertIn("j: history: all / errors only / OK only.", self.press(ENTER, "j"))
        with open(os.path.join(config.CONF_DIR, "tui.json")) as f:
            self.assertEqual(json.load(f)["keys"], {"filter": "j"})
        self.press(ESC, "j")                                     # the new key works at once
        self.assertEqual(self.app.mon.shown, "Errors only")

    def test_a_key_that_cannot_be_given(self):
        self.press("?")
        self.app.page.index = self.app.page.commands.index("quit")
        self.assertIn("Ctrl+S cannot be given to a command", self.press(ENTER, "\x13"))     # the terminal's
        self.assertEqual(self.app.mon.keymap.key("quit"), "q")

    def test_the_language(self):
        self.press(ESC, DOWN, DOWN, ENTER)                        # Language
        screen = self.press(DOWN, ENTER)                          # Español
        self.assertIn("▾ Local   ·   1 en marcha", screen)
        self.assertIn(" Trabajos ", screen)


class Welcome(CursesInterface):
    PREFS = {"language": "en", "welcome": True}

    def test_the_welcome_box_and_do_not_show_it_again(self):
        screen = self.press(None)
        self.assertIn("Welcome to Tracktor", screen)
        self.assertIn("[n] Do not show this again", screen)
        self.press("n")
        self.assertIsNone(self.app.modal)
        with open(os.path.join(config.CONF_DIR, "tui.json")) as f:
            self.assertFalse(json.load(f)["welcome"])


if __name__ == "__main__":
    unittest.main()
