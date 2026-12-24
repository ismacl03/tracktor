"""What the terminal interface shows and does (tui/model.py), on the world of tui_world.py."""
import importlib.util, io, os, shutil, signal, tempfile, types, unittest
from unittest import mock

from tracktor.config import S
from tracktor.tui import lang, model
from test_progress import run_log
from tui_world import World


def texts(lines):
    return [l.text for l in lines]


class Lists(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def test_groups_with_their_column_titles_and_jobs(self):
        lines = self.mon.lines("run", 120)
        self.assertTrue(lines[0].text.startswith("▾ Local   ·   1 running"))
        self.assertEqual(lines[1].text.split(), ["Job", "Time", "RAM", "CPU", "GPU", "State"])
        self.assertIsNone(lines[1].payload)                           # titles cannot be selected
        self.assertTrue(lines[2].text.startswith("  ● N25 "))
        self.assertIn("▾ alpha   ·   2 running, 5 queued", texts(lines)[3])
        self.assertIn("▾ beta   ·   not connected (press l to log in)", texts(lines)[-2])
        self.assertEqual(lines[-1].text, "  (nothing running)")

    def test_columns_are_lined_up(self):
        lines = self.mon.lines("run", 120)
        state = next(l for l in lines if l.key == ("titles", "run", "alpha")).text.index("State")
        for l in (l for l in lines if l.key[0] == "alpha"):
            self.assertEqual(l.text[state - 2:state + 1].strip(), l.text[state], l.text)  # a cell starts there

    def test_the_state_column_takes_the_colour_of_the_row(self):
        line = next(l for l in self.mon.lines("run", 120) if l.key == ("alpha", "8"))
        (start, end, colour), = line.styles
        self.assertEqual((line.text[start:end].strip(), colour), ("PD (Priority)", "grey"))

    def test_arrays_start_folded_and_unfold(self):
        lines = self.mon.lines("run", 120)
        array = next(l for l in lines if l.payload and l.payload["kind"] == "array")
        self.assertIn("▸ ● sweep  [9]  · array", array.text)
        self.assertTrue(self.mon.toggle("run", array))
        unfolded = texts(self.mon.lines("run", 120))
        self.assertTrue(any(t.startswith("      ● sweep  [9_1]") for t in unfolded))

    def test_a_folded_group_shows_only_its_header(self):
        header = self.mon.lines("run", 120)[0]
        self.mon.toggle("run", header)
        lines = self.mon.lines("run", 120)
        self.assertTrue(lines[0].text.startswith("▸ Local"))
        self.assertTrue(lines[1].text.startswith("▾ alpha"))

    def test_a_narrow_terminal_drops_columns_but_keeps_job_time_and_state(self):
        line = next(l for l in self.mon.lines("run", 50) if l.key == ("alpha", "7"))
        self.assertLessEqual(len(line.text), 50)
        self.assertEqual(line.text.split()[:4], ["●", "CvT3", "[7]", "1:00:00"])
        self.assertEqual(line.text.split()[-1], "R")

    def test_sorting_cycles_up_down_and_back(self):
        self.mon.sort_by("hist", 3)
        titles = texts(self.mon.lines("hist", 120))[4]
        self.assertIn("Duration ▲", titles)
        self.assertEqual([l.key[1] for l in self.mon.lines("hist", 120) if l.key[0] == "alpha"], ["5", "6"])
        self.mon.sort_by("hist", 3)
        self.assertEqual([l.key[1] for l in self.mon.lines("hist", 120) if l.key[0] == "alpha"], ["6", "5"])
        self.mon.sort_by("hist", 3)
        self.assertIsNone(self.mon.sort["hist"])

    def test_the_history_filter(self):
        self.mon.next_shown()                                     # errors only
        self.mon.refresh()
        self.assertEqual([l.key[1] for l in self.mon.lines("hist", 120) if l.key[0] == "alpha"], ["5"])
        self.mon.search = "crash"
        self.mon.refresh()
        hist = texts(self.mon.lines("hist", 120))
        self.assertTrue(any("crash" in t for t in hist))
        self.assertFalse(any("broken" in t for t in hist))


class Logs(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def test_a_local_job_shows_the_end_of_its_log(self):
        title, text = self.mon.log(self.mon.find(("local", "N25", 101)))
        self.assertEqual((title[1], text), ("python train.py", "step 1\nstep 2\n"))

    def test_a_cluster_job_shows_its_out_or_its_err(self):
        p = self.mon.find(("alpha", "7"))
        self.assertEqual(self.mon.log(p, "out")[1], "epoch 1\nepoch 2\n")
        title, text = self.mon.log(p, "err")
        self.assertEqual(text, "warning: slow\n")
        self.assertTrue(title[0].endswith("job-7.err"))
        self.assertIn(" .out  [.err]", title[-1])

    def test_a_finished_cluster_job_shows_its_efficiency(self):
        title, _ = self.mon.log(self.mon.find(("alpha", "5")))
        self.assertTrue(any(l.startswith("Efficiency: peak memory 2.0 GB") for l in title))

    def test_an_array_says_how_to_see_its_tasks(self):
        self.assertIn("Unfold it (Enter)", self.mon.log(self.mon.find(("alpha", "array", "9")))[1])


class Actions(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def commands(self, tab, key):
        return [c for c, _ in self.mon.actions(tab, self.mon.find(key))]

    def test_which_actions_apply_to_which_line(self):
        self.assertEqual(self.commands("run", ("local", "N25", 101)), ["terminate", "kill"])
        self.assertEqual(self.commands("run", ("alpha", "7")), ["out", "err", "cancel", "refresh", "login"])
        self.assertEqual(self.commands("hist", ("local", "crash", self.world.hist[0]["end"])),
                         ["rerun", "remove", "delete", "clear_all", "delete_all"])
        alpha = {"kind": "group", "group": "alpha"}
        self.assertEqual(self.mon.actions("hist", alpha), [("refresh", "refresh"), ("logout", "logout"),
                                                           ("remove", "clear"), ("delete", "wipe"),
                                                           ("clear_all", "clear all"), ("delete_all", "delete all")])
        self.assertEqual(self.mon.actions("run", {"kind": "group", "group": "Local"}), [])

    def test_the_menu_shows_the_keys_chosen_in_controls(self):
        self.mon.keymap.rebind("cancel", "Z")
        items, actions = self.mon.menu("run", self.mon.find(("alpha", "7")))
        self.assertIn(("Z", "Cancel (scancel)"), items)
        self.assertEqual(actions["Z"], "cancel")

    def test_terminate_asks_first(self):
        p = self.mon.find(("local", "N25", 101))
        q = self.mon.question("terminate", p)
        self.assertEqual(q.text, "Terminate «N25»?\n\npython train.py")
        self.mon.do("terminate", p, q, "n")
        self.assertEqual(self.world.stopped, [])
        self.mon.do("terminate", p, q, "y")
        self.assertEqual(self.world.stopped, [(101, signal.SIGTERM)])
        self.assertEqual(self.mon.notices[-1][1:], ("N25: SIGTERM sent", "info"))

    def test_cancel_runs_scancel_and_asks_the_cluster_again(self):
        p = self.mon.find(("alpha", "array", "9"))
        q = self.mon.question("cancel", p)
        self.assertEqual(q.text, "Cancel the whole array 9 on alpha?")
        self.mon.do("cancel", p, q, "y")
        self.assertEqual(self.world.cancelled, ["9"])
        self.assertEqual([r["id"] for r in self.mon.cstate["alpha"].running], ["7", "8"])
        polls = sum("@@Q" in s for s in self.world.scripts)
        self.mon.refresh()
        self.assertEqual(sum("@@Q" in s for s in self.world.scripts), polls + 1)

    def test_run_again_offers_to_overwrite_a_permanent_log(self):
        p = self.mon.find(("local", "crash", self.world.hist[0]["end"]))
        plan = dict(label="crash-2", can_keep_log=True, command="python bad.py", cwd="/w", log="/w/crash.log")
        with mock.patch.object(model.Monitor, "relaunch_plan", lambda self, r: plan):
            q = self.mon.question("rerun", p)
        self.assertEqual([k for k, _ in q.choices], ["o", "r", "n"])
        for text in ("Run «crash» again?", "python bad.py", "Label:  crash-2", "Its log was permanent: /w/crash.log"):
            self.assertIn(text, q.text)

    def test_deleting_a_cluster_job_asks_and_hides_it(self):
        p = self.mon.find(("alpha", "5"))
        q = self.mon.question("delete", p)
        self.assertIn("delete the .out/.err on the cluster", q.text)
        self.mon.do("delete", p, q, "y")
        self.assertEqual(self.world.saved[-1][0]["hidden"], ["5"])
        self.assertIsNone(self.mon.find(("alpha", "5")))

    def test_clearing_a_group_asks_what_it_will_do(self):
        q = self.mon.question("clear", {"kind": "group", "group": "alpha"})
        self.assertEqual(q.title, "Clear history of alpha")
        self.mon.do("clear", {"kind": "group", "group": "alpha"}, q, "y")
        self.assertEqual([l.text for l in self.mon.lines("hist", 120) if l.key[-1] == "alpha"][-1],
                         "  (no finished jobs)")

    def test_logging_in_runs_ssh_with_a_master_connection(self):
        c, argv = self.mon.login_argv({"kind": "group", "group": "beta"})
        self.assertEqual((c["name"], argv[-2:]), ("beta", ["down-beta", "true"]))
        self.assertIn("ControlMaster=yes", argv)
        self.assertEqual(self.mon.login_argv({"kind": "group", "group": "Local"}), (None, None))


class Notices(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def test_what_starts_and_finishes(self):
        self.world.queue = ["8|RUNNING|0:01|1:00:00|1|g012|long|ViT2D"]
        self.world.sacct.append("7|COMPLETED|2026-12-24T10:00:00|2026-12-24T11:00:00|01:00:00|0:0|short|CvT3")
        self.mon.poll_cluster(self.mon.cluster("alpha"), force=True)
        self.mon.refresh()
        got = [n[1:] for n in self.mon.notices]
        self.assertIn(("ViT2D (alpha 8): started", "info"), got)
        self.assertIn(("CvT3 (alpha 7): ok", "ok"), got)

    def test_a_local_job_that_failed(self):
        self.world.local = []
        self.world.hist.insert(0, dict(label="N25", start=int(self.world.now - 70), exit=1))
        self.mon.refresh()
        self.assertEqual(self.mon.notices[-1][1:], ("N25: error 1", "error"))


class Progress(unittest.TestCase):
    """Enter on a job: its progress, read from its log."""

    def setUp(self):
        self.world = World().start(self)
        self.world.logs["6"] = ("".join(f"step {k}\n" for k in range(300)), run_log(40))
        self.mon = self.world.monitor()

    def view(self, p, width=60, height=40):
        self.mon.chosen = p                               # the selected job: its charts
        return [l.text for l in self.mon.progress_view(width, height)]

    def test_a_local_job(self):
        path = self.world.file("train.log", "starting\n" + run_log(12))
        shown = self.view({"kind": "local", "label": "N12", "log": path, "key": ("local", "N12", 1)})
        self.assertEqual(shown[0], model.fit(f"N12  —  {path}", 60))
        self.assertTrue(shown[1].startswith("Energy -71.1 ± 0.07   σ² 5.5   R̂ 1.095   epoch 12"))
        self.assertEqual(shown[-1].split(), ["1", "epoch", "12"])

    def test_the_charts_chosen_in_settings_go_first(self):
        log = "".join(f"step {k} E=-{k}.5 F=-2{k}.0\n" for k in range(1, 6))
        p = {"kind": "local", "label": "N12", "log": self.world.file("steps.log", log), "key": ("local", "N12", 1)}
        self.assertTrue(self.view(p)[1].startswith("F -25 "))
        self.mon.change_setting(model.settings.Row("names", "plots_first"), ["E"])
        self.assertTrue(self.view(p)[1].startswith("E -5.5 "))
        self.mon.change_setting(model.settings.Row("names", "plots_hide"), ["F"])
        self.assertNotIn("F", " ".join(self.view(p)[1:]))

    def test_a_cluster_job_its_err_from_the_cluster(self):
        shown = self.view(self.mon.find(("alpha", "6")))          # its logs are found first, then what is in them
        self.assertTrue(shown[1].endswith("epoch 40"), shown[1])
        self.assertEqual(sum("Energy=" in s or "grep" in s for s in self.world.scripts[-1:]), 1)

    def test_a_job_whose_logs_are_not_there(self):
        self.assertIn("(log not found", " ".join(self.view(self.mon.find(("alpha", "8")))))

    def test_a_job_without_progress_says_what_it_looks_for(self):
        shown = self.view(self.mon.find(("local", "N25", 101)))
        self.assertIn("No progress in its log (yet)", " ".join(shown))

    def test_an_array_says_to_open_a_task(self):
        self.assertIn("unfold it (Enter)", " ".join(self.view(self.mon.find(("alpha", "array", "9")))))

    def test_nothing_chosen(self):
        self.mon.chosen = None
        self.assertIn("Choose a job to see its progress", " ".join(l.text for l in self.mon.progress_view(60, 10)))

    def test_a_running_job_that_finishes_is_read_once_more(self):
        self.world.logs["7"] = ("epoch 1\n", run_log(5))
        p = self.mon.find(("alpha", "7"))
        self.view(p); self.view(p)
        self.assertTrue(self.mon.cstate["alpha"].progress["7"].t)
        self.world.queue = [q for q in self.world.queue if not q.startswith("7|")]
        self.world.sacct.append("7|COMPLETED|2026-12-24T10:00:00|2026-12-24T11:00:00|01:00:00|0:0|short|CvT3")
        self.mon.poll_cluster(self.mon.cluster("alpha"), force=True)
        self.mon.refresh()
        self.assertFalse(self.mon.chosen["running"])
        self.assertEqual(self.mon.cstate["alpha"].progress["7"].t, 0.0)


class Bottom(unittest.TestCase):
    """The keys at the bottom, for the pane with the focus."""

    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def test_each_pane_its_keys(self):
        self.assertIn(("▶", "log", "right"), self.mon.hints("jobs"))
        self.assertIn(("▶", "another job", "right"), self.mon.hints("progress"))
        self.assertIn(("h", "History", "history"), self.mon.hints("jobs"))
        self.assertIn(("w", "wrap", "wrap"), self.mon.hints("log"))
        self.assertIn(("F", "full screen", "full"), self.mon.hints("progress"))
        self.assertEqual(self.mon.hints("progress", full=True)[0], ("Esc", "back", "escape"))

    def test_in_full_screen_the_last_line_says_how_to_go_back(self):
        self.world.logs["6"] = ("done\n", run_log(40))
        self.mon.chosen = self.mon.find(("alpha", "6"))
        self.mon.progress_view(60, 20)                                # its logs are found first
        lines = self.mon.progress_view(60, 20, boxed=True, full=True)
        self.assertEqual(len(lines), 20)
        self.assertTrue(lines[0].text.startswith("┌─ Energy"))
        self.assertTrue(lines[-1].text.startswith("↑ ↓ ← →: another job · Tab: another chart"))


class Neighbours(unittest.TestCase):
    """From job to job in a list (the arrows in the charts), skipping groups, column titles and arrays."""

    def test_the_next_and_the_previous_job(self):
        mon = World().start(self).monitor()
        lines = mon.lines("run", 120)
        keys = [l.key for l in lines]
        at = keys.index(("local", "N25", 101))
        self.assertEqual(lines[model.next_job(lines, at, 1)].key, ("alpha", "7"))     # past alpha and its titles
        self.assertIsNone(model.next_job(lines, keys.index(("alpha", "8")), 1))     # the array is not a job
        self.assertIsNone(model.next_job(lines, at, -1))                              # the first one
        self.assertEqual(model.job_position(lines, ("alpha", "8")), "3/3")


class Language(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def test_the_lists_in_spanish(self):
        lang.set_language("es")
        self.mon.refresh()
        lines = self.mon.lines("run", 120)
        self.assertTrue(lines[0].text.startswith("▾ Local   ·   1 en marcha"))
        self.assertEqual(lines[1].text.split()[:2], ["Trabajo", "Tiempo"])
        self.assertIn("sin conexión (pulsa l para iniciar sesión)", lines[-2].text)
        self.assertEqual(self.mon.tab_title("run"), "En marcha")

    def test_the_language_of_the_tui_json(self):
        self.world.start(self, prefs={"language": "es", "welcome": False})
        self.world.monitor()
        self.assertEqual(lang.language(), "es")


class WelcomeAndQuit(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def test_the_welcome_box_names_the_keys_chosen(self):
        self.mon.keymap.rebind("pane", "p")
        title, text = self.mon.welcome()
        self.assertEqual(title, "Welcome to Tracktor")
        self.assertIn("• p: next pane (jobs → log → progress)", text)

    def test_do_not_show_it_again_is_kept(self):
        self.mon.welcome_shown(False)
        self.assertFalse(model.load_prefs()["welcome"])

    def test_quitting_closes_the_connections_only_if_asked(self):
        with mock.patch.object(model, "close_all_masters") as close:
            self.mon.quit()
            S["close_on_exit"] = True
            self.mon.quit()
        self.assertEqual(close.call_count, 1)


class Selection(unittest.TestCase):
    def test_a_rebuilt_list_keeps_the_line_or_goes_to_the_nearest(self):
        job = {"kind": "local"}
        lines = [model.Line("a", ("a",), job), model.Line("-", ("t",)), model.Line("b", ("b",), job),
                 model.Line("c", ("c",), job)]
        self.assertEqual(model.nearest(lines, ("c",), 0), 3)
        self.assertEqual(model.nearest(lines, ("gone",), 1), 0)       # the nearest selectable, upwards first
        self.assertIsNone(model.nearest([model.Line("-", ("t",))], ("a",), 0))


class Command(unittest.TestCase):
    """tracktor --tui [textual]"""

    def setUp(self):
        from tracktor import tui
        self.tui, self.ran = tui, []
        self.own = tempfile.mkdtemp(prefix="tracktor-own-env-test-")     # Tracktor's own environment, empty
        self.addCleanup(shutil.rmtree, self.own, True)
        for p in (mock.patch.object(tui, "OWN_ENV", self.own),
                  mock.patch.object(tui.os, "execve", lambda path, args, env: self.ran.append((path, args, env))),
                  mock.patch.dict(tui.os.environ, {tui.AGAIN: ""})):
            p.start()
            self.addCleanup(p.stop)

    def run_tui(self, argv, tty=True, textual=True):
        tui = self.tui
        term = types.SimpleNamespace(isatty=lambda: tty)
        with mock.patch.object(tui.sys, "stdin", term), mock.patch.object(tui.sys, "stdout", term), \
                mock.patch.object(tui.sys, "stderr", io.StringIO()) as err, \
                mock.patch.object(tui.importlib.util, "find_spec", lambda name: object() if textual else None):
            return tui.tui_main(argv), err.getvalue()

    def own_env_with_textual(self):
        """Make the own environment: a python that finds Textual if it is in its site-packages."""
        os.makedirs(os.path.join(self.own, "bin"))
        python = os.path.join(self.own, "bin", "python")
        with open(python, "w") as f:
            f.write(f"#!/bin/sh\ntest -e {self.own}/lib/python3.14/site-packages/textual/__init__.py\n")
        os.chmod(python, 0o755)
        package = os.path.join(self.own, "lib", "python3.14", "site-packages", "textual")
        os.makedirs(package)
        open(os.path.join(package, "__init__.py"), "w").close()
        return python

    def test_without_textual_here_its_own_environment_runs_it(self):
        python = self.own_env_with_textual()
        self.run_tui([], textual=False)
        (path, args, env), = self.ran
        self.assertEqual((path, args), (python, [python, "-m", "tracktor", "--tui", "textual"]))
        src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(self.tui.__file__))))   # src/
        self.assertEqual(env["PYTHONPATH"].split(os.pathsep)[0], src)      # this same copy of Tracktor
        self.assertEqual(env[self.tui.AGAIN], "1")

    def test_only_once(self):
        from tracktor.tui import curses_app
        self.own_env_with_textual()
        with mock.patch.dict(self.tui.os.environ, {self.tui.AGAIN: "1"}), \
                mock.patch.object(curses_app, "run", lambda: "curses"):
            self.assertEqual(self.run_tui([], textual=False)[0], "curses")
        self.assertEqual(self.ran, [])

    def test_an_environment_of_another_python_version_is_not_used(self):
        from tracktor.tui import curses_app
        python = self.own_env_with_textual()
        with open(python, "w") as f:                  # the system's python3 was updated: it no longer finds Textual
            f.write("#!/bin/sh\nexit 1\n")
        with mock.patch.object(curses_app, "run", lambda: "curses"):
            self.assertEqual(self.run_tui([], textual=False)[0], "curses")
        self.assertEqual(self.ran, [])

    def test_an_environment_without_textual_is_not_used(self):
        from tracktor.tui import curses_app
        self.own_env_with_textual()
        shutil.rmtree(os.path.join(self.own, "lib"))
        with mock.patch.object(curses_app, "run", lambda: "curses"):
            self.assertEqual(self.run_tui([], textual=False)[0], "curses")
        self.assertEqual(self.ran, [])

    def test_an_unknown_interface_is_refused(self):
        code, err = self.run_tui(["vim"])
        self.assertEqual((code, err.split("\n")[0]), (2, "usage: tracktor --tui [textual | curses]"))

    def test_it_needs_a_terminal(self):
        code, err = self.run_tui([], tty=False)
        self.assertEqual(code, 1)
        self.assertIn("needs a terminal", err)

    def test_without_textual_it_says_how_to_install_it(self):
        code, err = self.run_tui(["textual"], textual=False)
        self.assertEqual(code, 1)
        self.assertIn("./install.sh installs it", err)
        self.assertIn("tracktor --tui curses", err)

    def test_without_a_choice_and_without_textual_curses(self):
        from tracktor.tui import curses_app
        with mock.patch.object(curses_app, "run", lambda: "curses"):
            self.assertEqual(self.run_tui([], textual=False)[0], "curses")

    @unittest.skipUnless(importlib.util.find_spec("textual"), "Textual is not installed")
    def test_without_a_choice_textual_if_it_is_installed(self):
        from tracktor.tui import textual_app
        with mock.patch.object(textual_app, "run", lambda: "textual"):
            self.assertEqual(self.run_tui([], textual=True)[0], "textual")


if __name__ == "__main__":
    unittest.main()
