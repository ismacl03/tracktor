"""The Textual interface (tui/textual_app.py), run without a terminal, on the world of tui_world.py."""
import importlib.util, unittest

from tui_world import World

HAVE_TEXTUAL = importlib.util.find_spec("textual") is not None


@unittest.skipUnless(HAVE_TEXTUAL, "Textual is not installed (only tracktor --tui textual needs it)")
class TextualInterface(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from tracktor.tui.textual_app import JobList, QuestionScreen, TracktorApp
        self.JobList, self.QuestionScreen = JobList, QuestionScreen
        self.world = World().start(self)
        self.app = TracktorApp(self.world.monitor())

    def shown(self):
        jl = self.app.query_one(self.JobList)
        return [jl.get_option_at_index(i).prompt.plain for i in range(jl.option_count)]

    def log(self):
        from textual.widgets import Log
        return [l for l in self.app.query_one(Log).lines if l]

    async def select(self, pilot, key):
        jl = self.app.query_one(self.JobList)
        jl.highlighted = next(i for i, l in enumerate(self.app.lines) if l.key == key)
        await pilot.pause()

    async def test_both_lists(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            running = self.shown()
            self.assertTrue(any(t.startswith("  ● N25 ") for t in running))
            self.assertTrue(any(t.startswith("  ● CvT3  [7]") for t in running))
            await pilot.press("tab")
            self.assertTrue(any(t.startswith("  crash ") for t in self.shown()))

    async def test_the_selected_job_shows_its_log_and_e_its_errors(self):
        async with self.app.run_test(size=(120, 40)) as pilot:
            await self.select(pilot, ("local", "N25", 101))
            self.assertEqual(self.log(), ["step 1", "step 2"])
            await self.select(pilot, ("alpha", "7"))
            self.assertEqual(self.log(), ["epoch 1", "epoch 2"])
            await pilot.press("e")
            self.assertEqual(self.log(), ["warning: slow"])

    async def test_brackets_scroll_the_log_and_the_end_follows_it_again(self):
        from textual.widgets import Log
        async with self.app.run_test(size=(120, 40)) as pilot:
            await pilot.press("tab")
            await self.select(pilot, ("alpha", "6"))
            log = self.app.query_one(Log)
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
            self.assertIsInstance(self.app.screen, self.QuestionScreen)
            await pilot.press("c", "e", "tab")           # keys of the list do nothing while it asks
            self.assertEqual((len(self.app.screen_stack), self.app.tab), (2, "run"))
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


if __name__ == "__main__":
    unittest.main()
