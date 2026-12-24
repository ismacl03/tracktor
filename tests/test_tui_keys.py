"""The keys of the terminal interface (tui/keys.py), what it keeps between runs (tui/prefs.py) and its language
(tui/lang.py: every text has its Spanish)."""
import ast, glob, json, os, re, shutil, string, tempfile, unittest
from unittest import mock

from tracktor import config, jobs, rows, slurm
from tracktor.tui import keys, lang, model, plot, prefs, settings
from tracktor.tui.keys import COMMANDS, Keymap, allowed, key_label

SRC = os.path.join(os.path.dirname(__file__), "..", "src", "tracktor")


class Keys(unittest.TestCase):
    def test_the_defaults(self):
        km = Keymap()
        self.assertEqual((km.key("pane"), km.key("find"), km.command("K")), ("tab", "ctrl+f", "kill"))
        self.assertEqual(len(set(km.keys().values())), len(COMMANDS))       # no key does two things

    def test_a_key_taken_by_another_command_swaps_with_it(self):
        km = Keymap()
        self.assertEqual(km.rebind("find_next", "j"), None)
        self.assertEqual(km.rebind("quit", "j"), "find_next")
        self.assertEqual((km.key("quit"), km.key("find_next")), ("j", "q"))
        self.assertEqual(km.custom, {"quit": "j", "find_next": "q"})
        km.rebind("quit", "q"); km.rebind("find_next", "n")
        self.assertEqual(km.custom, {})                                      # back to the defaults: nothing kept

    def test_keys_that_cannot_be_given(self):
        for key in ("up", "enter", "escape", "ctrl+s", "ctrl+c", ",", "shift+tab", "alt+x", "ab"):
            self.assertFalse(allowed(key), key)
        for key in ("x", "?", "F", "ctrl+t", "f5", "tab", "delete", " "):
            self.assertTrue(allowed(key), key)
        with self.assertRaises(ValueError):
            Keymap().rebind("quit", "up")

    def test_saved_keys_that_make_no_sense_are_dropped(self):
        self.assertEqual(Keymap({"quit": "up", "nonsense": "x", "wrap": "W"}).custom, {"wrap": "W"})
        self.assertEqual(Keymap({"quit": "m"}).custom, {})               # m is the menu's: two on one key

    def test_how_keys_are_shown(self):
        self.assertEqual([key_label(k) for k in ("tab", "ctrl+f", "f5", " ", "?", "delete")],
                         ["Tab", "Ctrl+F", "F5", "Space", "?", "Del"])


class Prefs(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tracktor-prefs-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(config, "CONF_DIR", self.dir)
        p.start(); self.addCleanup(p.stop)

    def test_without_a_file_the_system_language_and_the_welcome_box(self):
        with mock.patch.dict(os.environ, {"LC_ALL": "", "LC_MESSAGES": "", "LANG": "es_ES.UTF-8"}):
            self.assertEqual(prefs.load_prefs(), {"language": "es", "welcome": True, "keys": {}})
        with mock.patch.dict(os.environ, {"LC_ALL": "C.UTF-8"}):
            self.assertEqual(prefs.load_prefs()["language"], "en")

    def test_what_is_saved_comes_back_and_what_is_wrong_is_ignored(self):
        prefs.save_prefs({"language": "es", "welcome": False, "keys": {"wrap": "W"}})
        self.assertEqual(prefs.load_prefs(), {"language": "es", "welcome": False, "keys": {"wrap": "W"}})
        with open(os.path.join(self.dir, "tui.json"), "w") as f:
            json.dump({"language": "fr", "welcome": "no", "keys": {"quit": "up"}}, f)
        got = prefs.load_prefs()
        self.assertEqual((got["welcome"], got["keys"]), (True, {}))
        self.assertIn(got["language"], lang.LANGUAGES)


def tr_texts():
    """Every text given to tr() as a literal in the code of the terminal interface (and in rows.py)."""
    out = set()
    for path in glob.glob(os.path.join(SRC, "tui", "*.py")) + [os.path.join(SRC, "rows.py"),
                                                                    os.path.join(SRC, "jobs.py")]:
        for node in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "tr" and node.args and \
                    isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                out.add(node.args[0].value)
    return out


def table_texts():
    """The texts the interface translates from its tables (tr(variable))."""
    out = {what for _, what in COMMANDS.values()} | {what for _, what in keys.FIXED}
    out |= set(model.LABELS.values()) | set(model.TABS.values()) | set(model.PANES.values()) | {jobs.NO_PROGRESS}
    out |= set(rows.RUN_COLS) | set(rows.HIST_COLS) | set(rows.HIST_SHOWN) | set(plot.ZOOM_NAMES)
    out |= {d[1] for d in config.DEFAULTS.values()} | {d[4] for d in config.DEFAULTS.values() if len(d) == 5}
    out |= {d[1] for d in config.CLUSTER_SETTINGS.values()} | {d[4] for d in config.CLUSTER_SETTINGS.values()}
    out |= {title for title, _ in config.SECTIONS} | set(config.QUEUE_COLS) | set(config.INFO_COLS)
    out |= {label for label, _ in settings.COLUMNS.values()} | {settings.FOLDERS, settings.TELEGRAM, settings.SAVED} | {settings.LISTS['folders']}
    out |= {r.text for r in settings.rows([{"name": "x", "host": "y"}]) if r.kind in ("section", "note", "cluster")}
    out |= set(slurm.SLURM_END.values()) | {"finished", "ok", "terminated", "killed", "interrupted", "error",
                                            "`track` not found (did you run install.sh?)."}
    out |= {d[2] for d in config.DEFAULTS.values() if len(d) == 3 and isinstance(d[2], str)}
    out |= set(config.DEFAULTS["plots_scale"][2])
    out.discard("x")
    return out


class Language(unittest.TestCase):
    def tearDown(self):
        lang.set_language("en")

    def test_every_text_has_its_spanish(self):
        missing = sorted(t for t in tr_texts() | table_texts() if t not in lang.ES)
        self.assertEqual(missing, [], "\n".join(missing))

    def test_the_spanish_keeps_the_fields_to_fill(self):
        def fields(text):
            return {f for _, f, _, _ in string.Formatter().parse(text) if f}
        wrong = [k for k, v in lang.ES.items() if fields(k) != fields(v)]
        self.assertEqual(wrong, [])

    def test_no_spanish_left_for_texts_that_are_gone(self):
        unused = sorted(set(lang.ES) - tr_texts() - table_texts())
        self.assertEqual(unused, [], "\n".join(unused))

    def test_tr_fills_in_the_chosen_language(self):
        lang.set_language("es")
        self.assertEqual(lang.tr("{n} running", n=3), lang.ES["{n} running"].format(n=3))
        self.assertEqual(lang.tr("not a known text"), "not a known text")
        lang.set_language("en")
        self.assertEqual(lang.tr("{n} running", n=3), "3 running")

    def test_texts_with_keys_name_them(self):
        """A text that names a key of keys.COMMANDS must get it from the keymap, not have it written in."""
        for text in tr_texts():
            self.assertIsNone(re.search(r"\((?:o / e|press l)\b", text), text)


if __name__ == "__main__":
    unittest.main()
