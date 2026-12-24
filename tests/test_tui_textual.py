"""The Textual interface (tui/textual_app.py, textual_screens.py), run without a terminal, on the world of
tui_world.py."""
import importlib.util, json, os, unittest

from tracktor import config
from tracktor.config import S
from test_progress import run_log
from tui_world import World

HAVE_TEXTUAL = importlib.util.find_spec("textual") is not None


@unittest.skipUnless(HAVE_TEXTUAL, "Textual is not installed (only tracktor --tui textual needs it)")
class TextualInterface(unittest.IsolatedAsyncioTestCase):
    PREFS = None                                    # tui.json of the world (None: English, no welcome box)

    def setUp(self):
        from tracktor.tui import textual_app, textual_screens
        self.ui, self.screens = textual_app, textual_screens
        self.world = World().start(self, self.PREFS)
        self.world.logs["6"] = ("".join(f"step {k}\n" for k in range(300)), run_log(40))
        self.app = textual_app.TracktorApp(self.world.monitor())

    def shown(self):
        jl = self.app.query_one(self.ui.JobList)
        return [jl.get_option_at_index(i).prompt.plain for i in range(jl.option_count)]

    def log(self):
        return [l for l in self.app.query_one(self.ui.LogView).lines if l]

    def progress(self):
        return self.app.query_one(self.ui.ProgressView).render().plain

    def screen(self):
        """What is on the screen now (not what a widget would draw if asked)."""
        return "\n".join("".join(seg.text for seg in strip) for strip in self.app.screen._compositor.render_strips())

    def visible(self, pane):
        return not self.app.query_one(f"#{pane}_pane").has_class("-hidden")

    async def select(self, pilot, key, tab="run"):
        if self.app.tab != tab:
            self.app.other_tab()
            await pilot.pause()
        jl = self.app.query_one(self.ui.JobList)
        jl.highlighted = next(i for i, l in enumerate(self.app.lines) if l.key == key)
        await pilot.pause()


class TheTractor(TextualInterface):
    async def test_it_drives_where_the_log_goes_until_a_job_is_chosen(self):
        async with self.app.run_test(size=(130, 40)) as pilot:
            log = self.app.query_one(self.ui.LogView)
            log.tractor_timer.pause()                                # the frames, one by one
            log.frame = 14; log.next_frame()
            await pilot.pause()
            self.assertEqual(log.frame, 15)
            self.assertIn("█", self.screen())
            self.assertIn("Choose a job to see its log", self.screen())
            await self.select(pilot, ("alpha", "7"))
            self.assertIsNone(log.picture)
            self.assertNotIn("█", "".join(log.render_line(y).text for y in range(log.size.height)))
            self.assertIn("epoch 2", self.screen())

    async def test_it_waits_under_a_box(self):
        async with self.app.run_test(size=(130, 40)) as pilot:
            await pilot.press("escape")
            log = self.app.query_one(self.ui.LogView)
            before = log.frame
            log.next_frame()
            self.assertEqual(log.frame, before)


class MainScreen(TextualInterface):
    async def test_both_lists(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            running = self.shown()
            self.assertTrue(any(t.startswith("  ● N25 ") for t in running))
            self.assertTrue(any(t.startswith("  ● CvT3  [7]") for t in running))
            await pilot.press("h")
            self.assertTrue(any(t.startswith("  crash ") for t in self.shown()))
            await pilot.press("h")
            self.assertEqual(self.app.tab, "run")

    async def test_the_arrows_move_the_log_from_the_list(self):
        self.world.logs["7"] = ("abc" + "x" * 400 + "\n", "")
        async with self.app.run_test(size=(45, 40)) as pilot:             # a phone: the log under the list
            await self.select(pilot, ("alpha", "7"))
            await pilot.press("right")
            self.assertEqual((self.app.focus_pane, self.app.tab), ("jobs", "run"))
            self.assertGreater(self.app.query_one(self.ui.LogView).scroll_x, 0)
            await pilot.press("left")
            self.assertEqual(self.app.query_one(self.ui.LogView).scroll_x, 0)

    async def test_the_selected_job_shows_its_log_and_e_its_errors(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            await self.select(pilot, ("local", "N25", 101))
            self.assertEqual(self.log(), ["step 1", "step 2"])
            await self.select(pilot, ("alpha", "7"))
            self.assertEqual(self.log(), ["epoch 1", "epoch 2"])
            await pilot.press("e")
            self.assertEqual(self.log(), ["warning: slow"])

    async def test_brackets_scroll_the_log_and_the_end_follows_it_again(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            await self.select(pilot, ("alpha", "6"), tab="hist")
            log = self.app.query_one(self.ui.LogView)
            self.assertEqual(log.scroll_y, log.max_scroll_y)          # it starts at the end
            await pilot.press("left_square_bracket", "left_square_bracket")
            self.assertLess(log.scroll_y, log.max_scroll_y)
            await pilot.press("right_curly_bracket")
            self.assertEqual(log.scroll_y, log.max_scroll_y)

    async def test_enter_unfolds_an_array(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            await self.select(pilot, ("alpha", "array", "9"))
            await pilot.press("enter")
            self.assertTrue(any(t.startswith("      ● sweep  [9_1]") for t in self.shown()))

    async def test_cancel_asks_first_and_other_keys_wait(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            await self.select(pilot, ("alpha", "7"))
            await pilot.press("c")
            self.assertIsInstance(self.app.screen, self.screens.QuestionScreen)
            await pilot.press("c", "e", "tab")           # keys of the main screen do nothing while it asks
            self.assertEqual((len(self.app.screen_stack), self.app.focus_pane), (2, "jobs"))
            self.assertEqual(self.log(), ["epoch 1", "epoch 2"])
            await pilot.press("y")
            self.assertEqual(self.world.cancelled, ["7"])
            self.assertEqual(len(self.app.screen_stack), 1)

    async def test_escape_answers_no(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            await self.select(pilot, ("local", "N25", 101))
            await pilot.press("k", "escape")
            self.assertEqual(self.world.stopped, [])

    async def test_search_the_history(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            await pilot.press("slash", "c", "r", "a")
            shown = self.shown()
            self.assertTrue(any("crash" in t for t in shown))
            self.assertFalse(any("broken" in t for t in shown))
            await pilot.press("escape")
            self.assertTrue(any("broken" in t for t in self.shown()))
            self.assertEqual(len(self.app.screen_stack), 1)             # Esc closed the search, not the menu


class Panes(TextualInterface):
    async def test_enter_shows_the_charts_where_the_log_was_and_they_follow_the_list(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            self.assertEqual(self.app.mode, "stacked")
            await self.select(pilot, ("alpha", "6"), tab="hist")
            self.assertEqual((self.visible("log"), self.visible("progress")), (True, False))
            await pilot.press("enter")
            self.assertEqual(self.app.focus_pane, "jobs")                 # the list keeps the keys …
            self.assertEqual((self.visible("log"), self.visible("progress")), (False, True))
            self.assertIn("epoch 40", self.progress())
            await pilot.press("down")                                     # … and the charts follow it
            self.assertIn("broken  —  alpha  ·  job 5", self.progress())
            await pilot.press("tab")                                      # jobs -> log
            self.assertEqual((self.app.focus_pane, self.visible("log"), self.visible("progress")),
                             ("log", True, False))

    async def test_a_big_terminal_shows_the_three_panes(self):
        async with self.app.run_test(size=(160, 45)) as pilot:
            await self.select(pilot, ("alpha", "6"), tab="hist")                    # no Enter: it follows the list
            self.assertEqual((self.app.mode, self.app.focus_pane), ("three", "jobs"))
            self.assertTrue(all(self.visible(p) for p in ("jobs", "log", "progress")))
            self.assertIn("┌─ σ² 5.5 ─", self.progress())                    # its charts in boxes
            self.assertIn(" log scale ─┐", self.progress())
            self.assertTrue(self.app.query_one("#body").has_class("-boxed"))
            self.assertEqual(str(self.app.query_one("#log_pane").border_title), "Log · done")

    async def test_a_small_terminal_one_pane_at_a_time(self):
        async with self.app.run_test(size=(50, 16)) as pilot:
            self.assertEqual(self.app.mode, "single")
            self.assertEqual([p for p in ("jobs", "log", "progress") if self.visible(p)], ["jobs"])
            await pilot.press("tab")
            self.assertEqual([p for p in ("jobs", "log", "progress") if self.visible(p)], ["log"])
            await self.app.run_action("pane('progress')")         # a click on the pane bar
            await pilot.pause()
            self.assertEqual([p for p in ("jobs", "log", "progress") if self.visible(p)], ["progress"])

    async def test_the_log_moves_sideways_or_wraps(self):
        self.world.logs["7"] = ("x" * 400 + "\n", "")
        async with self.app.run_test(size=(100, 30)) as pilot:
            await self.select(pilot, ("alpha", "7"))
            await pilot.press("tab", "right")
            log = self.app.query_one(self.ui.LogView)
            self.assertGreater(log.scroll_x, 0)
            x = log.scroll_x
            for _ in range(5):
                self.app.log_shown = None                            # the log written again (new lines, a resize):
                self.app.draw_log()                                  # it stays where it was
                for _ in range(100):                                 # (its width is measured in a thread)
                    await pilot.pause(0.01)
                    if log.scroll_x == x:
                        break
                self.assertEqual(log.scroll_x, x)
            await pilot.press("w")
            self.assertGreater(len(self.log()), 3)                 # the long line in pieces
            self.assertEqual({len(l) for l in self.log()[:-1]}, {len(self.log()[0])})


class FullScreen(TextualInterface):
    async def test_enter_again_puts_the_progress_in_full_screen_and_esc_brings_it_back(self):
        async with self.app.run_test(size=(60, 20)) as pilot:             # small: no boxes but in full screen
            await self.select(pilot, ("alpha", "6"), tab="hist")
            self.assertFalse(self.app.boxed)
            await pilot.press("enter", "enter")
            view = self.app.query_one(self.ui.ProgressView)
            self.assertIs(self.app.screen.maximized, view)
            self.assertIn("┌─ Energy", self.progress())
            self.assertIn("job 6  ·  2/3", self.progress())                # History: the last to end first
            self.assertIn("another job", self.progress())
            await pilot.press("c", "h")                                   # the other keys wait
            self.assertEqual((len(self.app.screen_stack), self.app.screen.maximized, self.app.tab), (1, view, "hist"))
            await pilot.press("escape")
            self.assertIsNone(self.app.screen.maximized)

    async def test_in_full_screen_the_arrows_go_from_job_to_job(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            await self.select(pilot, ("alpha", "6"), tab="hist")
            await pilot.press("F")
            self.assertIn("job 6  ·  2/3", self.progress())
            await pilot.press("down")
            self.assertIn("job 5  ·  3/3", self.screen())                 # its log and its charts, drawn at once
            self.assertEqual(self.log()[:1], ["Traceback (most recent call last):"])
            await pilot.press("left", "up")
            self.assertIn("crash  —", self.progress())
            await pilot.press("up")                                       # the first one: it stays
            self.assertIn("crash  —", self.progress())
            await pilot.press("right")
            self.assertIn("job 6  ·  2/3", self.progress())
            self.assertIsNotNone(self.app.screen.maximized)

    async def test_tab_shows_another_chart_when_only_one_fits(self):
        async with self.app.run_test(size=(44, 12)) as pilot:
            await self.select(pilot, ("alpha", "6"), tab="hist")
            await pilot.press("F")
            self.assertIn("1/3 Tab", self.progress())
            await pilot.press("tab")
            self.assertIn("┌─ σ² 5.5", self.progress())

    async def test_enter_twice_in_a_list_with_the_charts_below(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            await self.select(pilot, ("alpha", "6"), tab="hist")
            await pilot.press("enter")
            self.assertIsNone(self.app.screen.maximized)                 # the charts where the log was …
            await pilot.press("enter")
            self.assertIsNotNone(self.app.screen.maximized)              # … and then in full screen

    async def test_f_from_the_list(self):
        async with self.app.run_test(size=(60, 20)) as pilot:
            await self.select(pilot, ("alpha", "6"), tab="hist")
            await pilot.press("enter", "tab", "F")                       # open it, back to the list, F
            self.assertIsNotNone(self.app.screen.maximized)
            await pilot.press("F")
            self.assertIsNone(self.app.screen.maximized)


class Mouse(TextualInterface):
    async def test_a_click_on_a_job_shows_its_log_and_its_charts(self):
        async with self.app.run_test(size=(160, 45)) as pilot:
            self.app.other_tab()
            await pilot.pause()
            jl = self.app.query_one(self.ui.JobList)
            row = next(i for i, l in enumerate(self.app.lines) if l.key == ("alpha", "6"))
            await pilot.click(self.ui.JobList, offset=(10, row - int(jl.scroll_y)))
            self.assertEqual(self.app.mon.chosen["key"], ("alpha", "6"))
            self.assertIn("done  —  alpha  ·  job 6", self.progress())
            self.assertEqual(self.log()[-1], "step 299")


class Bottom(TextualInterface):
    def hints(self):
        return str(self.app.query_one("#hints").render())

    async def test_the_keys_at_the_bottom_follow_the_pane(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            self.assertIn("◀ ▶ log", self.hints())
            await pilot.press("tab")
            self.assertIn("◀ ▶ sideways", self.hints())
            await pilot.press("tab")
            self.assertIn("F full screen", self.hints())

    async def test_a_tap_on_them(self):
        self.world.logs["7"] = ("abc" + "x" * 400 + "\n", "")
        async with self.app.run_test(size=(100, 30)) as pilot:
            await self.select(pilot, ("alpha", "7"))
            await pilot.click("#hints", offset=(self.hints().index("▶") + 1, 0))
            self.assertGreater(self.app.query_one(self.ui.LogView).scroll_x, 0)
            await pilot.click("#hints", offset=(self.hints().index("Esc") + 1, 0))
            self.assertIsInstance(self.app.screen, self.screens.MenuScreen)


class Menu(TextualInterface):
    async def test_escape_opens_the_menu_and_settings_change_a_setting(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            await pilot.press("escape")
            self.assertIsInstance(self.app.screen, self.screens.MenuScreen)
            await pilot.press("enter")
            settings = self.app.screen
            self.assertIsInstance(settings, self.screens.SettingsScreen)
            settings.query_one("OptionList").highlighted = next(i for i, r in enumerate(settings.rows)
                                                                if r.key == "show_gpus")
            await pilot.press("enter")
            self.assertFalse(S["show_gpus"])
            with open(config.SETTINGS_FILE) as f:
                self.assertFalse(json.load(f)["show_gpus"])
            settings.query_one("OptionList").highlighted = next(i for i, r in enumerate(settings.rows)
                                                                if r.key == "local_every")
            await pilot.press("enter", "backspace", "5", "enter")
            self.assertEqual(S["local_every"], 5)
            await pilot.press("escape")
            self.assertEqual(len(self.app.screen_stack), 1)

    async def test_the_charts_shown_first_are_typed(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            await pilot.press("escape", "enter")
            settings = self.app.screen
            settings.query_one("OptionList").highlighted = next(i for i, r in enumerate(settings.rows)
                                                                if r.key == "plots_first")
            await pilot.press("enter", "F", "comma", "E", "enter")
            self.assertEqual(S["plots_first"], "F, E")

    async def test_controls_change_a_key(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            await pilot.press("question_mark")
            controls = self.app.screen
            self.assertIsInstance(controls, self.screens.ControlsScreen)
            controls.query_one("OptionList").highlighted = controls.commands.index("filter")
            await pilot.press("enter", "j")
            self.assertEqual(self.app.mon.keymap.key("filter"), "j")
            with open(os.path.join(config.CONF_DIR, "tui.json")) as f:
                self.assertEqual(json.load(f)["keys"], {"filter": "j"})
            await pilot.press("escape", "j")                          # the new key works at once
            self.assertEqual(self.app.mon.shown, "Errors only")

    async def test_the_language(self):
        async with self.app.run_test(size=(100, 30)) as pilot:
            await pilot.press("escape", "down", "down", "enter")      # Language
            await pilot.press("down", "enter")                        # Español
            self.assertEqual(str(self.app.query_one("#run").label), "En marcha")
            self.assertTrue(any(t.startswith("▾ Local   ·   1 en marcha") for t in self.shown()))


class Welcome(TextualInterface):
    PREFS = {"language": "en", "welcome": True}

    async def test_the_welcome_box_and_do_not_show_it_again(self):
        async with self.app.run_test(size=(80, 30)) as pilot:
            box = self.app.screen
            self.assertIsInstance(box, self.screens.QuestionScreen)
            self.assertEqual(box.question.title, "Welcome to Tracktor")
            await pilot.press("n")
            self.assertEqual(len(self.app.screen_stack), 1)
        with open(os.path.join(config.CONF_DIR, "tui.json")) as f:
            self.assertFalse(json.load(f)["welcome"])

    async def test_escape_only_closes_it(self):
        async with self.app.run_test(size=(80, 30)) as pilot:
            await pilot.press("escape")
            self.assertEqual(len(self.app.screen_stack), 1)
        self.assertTrue(self.app.mon.prefs["welcome"])



if __name__ == "__main__":
    unittest.main()
