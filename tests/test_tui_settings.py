"""Settings in the terminal (tui/settings.py): the rows, their values and how a change is saved, on the world of
tui_world.py (its files in a temporary folder)."""
import json, os, unittest

from tracktor import config
from tracktor.config import S
from tracktor.tui import settings
from tracktor.tui.settings import Row
from tui_world import World


class Settings(unittest.TestCase):
    def setUp(self):
        self.world = World().start(self)
        self.mon = self.world.monitor()

    def row(self, key, cluster=""):
        return next(r for r in settings.rows(self.mon.clusters) if r.key == key and r.cluster == cluster)

    def text(self, row):
        return settings.shown(row, self.mon.clusters, self.mon.prefs)[0]

    def file(self, path):
        with open(path) as f:
            return json.load(f)

    def test_the_rows_follow_the_window_after_the_terminal_s_own(self):
        rows = settings.rows(self.mon.clusters)
        sections = [r.text for r in rows if r.kind == "section"]
        self.assertEqual(sections, ["This terminal"] + [title for title, _ in config.SECTIONS])
        keys = [r.key for r in rows if r.kind in ("bool", "choice", "number") and not r.cluster]
        self.assertEqual(keys, [k for _, ks in config.SECTIONS for k in ks if not k.startswith("@")])
        alpha = [r.key for r in rows if r.cluster == "alpha"]
        self.assertEqual(alpha, list(config.CLUSTER_SETTINGS) + ["queue_hide", "parts_hide", "storage_dirs"])
        self.assertEqual(rows[-1].kind, "defaults")

    def test_how_rows_read(self):
        self.assertEqual(self.text(self.row("show_pending")), "[x] Show queued cluster jobs (PENDING)")
        self.assertEqual(self.text(self.row("local_every")), "Local refresh interval: 2 s")
        self.assertEqual(self.text(self.row("persist_hours", "alpha")),
                         "Keep the connection open after «Connect…» for: 9 h")
        self.assertTrue(self.text(self.row("tray")).endswith("   (window)"))
        self.assertEqual(self.text(self.row("queue_hide", "alpha")), "Queue columns: all shown   (window)")

    def test_a_row_that_depends_on_another(self):
        S["tray"] = False
        text, styles = settings.shown(self.row("tray_notice"), self.mon.clusters, self.mon.prefs)
        self.assertFalse(settings.enabled(self.row("tray_notice")))
        self.assertEqual(styles, ((0, len(text), "dim"),))

    def test_steps(self):
        step = settings.step
        self.assertEqual(step(self.row("show_gpus"), 1, self.mon.clusters, self.mon.prefs), False)
        self.assertEqual(step(self.row("local_every"), -1, self.mon.clusters, self.mon.prefs), 1)
        self.assertEqual(step(self.row("local_every"), -1, self.mon.clusters, {}) if S.update(local_every=1)
                         is None else None, 1)                                   # not below its minimum
        self.assertEqual(step(self.row("tail_kb"), 1, self.mon.clusters, self.mon.prefs), 500)   # wide: 100 a step
        self.assertEqual(step(self.row("date_fmt"), 1, self.mon.clusters, self.mon.prefs), "dd/mm/yyyy")
        self.assertEqual(step(Row("language"), 1, self.mon.clusters, self.mon.prefs), "es")
        self.assertIsNone(step(self.row("storage_dirs", "alpha"), 1, self.mon.clusters, self.mon.prefs))

    def test_typed_values(self):
        self.assertEqual(settings.parse(self.row("tg_tail"), " 40 "), 40)
        for wrong in ("x", "500", "-1"):
            with self.assertRaisesRegex(ValueError, "a whole number from 0 to 200"):
                settings.parse(self.row("tg_tail"), wrong)
        self.assertEqual(settings.parse(self.row("storage_dirs", "alpha"), "/gpfs/a, ~/b,,"), ["/gpfs/a", "~/b"])

    def test_a_change_is_saved_on_top_of_what_the_file_has_now(self):
        config.save_settings()
        on_disk = self.file(config.SETTINGS_FILE)
        on_disk["notify_ok"] = False                               # the window saved this meanwhile
        with open(config.SETTINGS_FILE, "w") as f:
            json.dump(on_disk, f)
        self.mon.change_setting(self.row("show_gpus"), False)
        saved = self.file(config.SETTINGS_FILE)
        self.assertEqual((saved["show_gpus"], saved["notify_ok"]), (False, False))

    def test_a_cluster_setting_keeps_the_clusters_added_meanwhile(self):
        config.save_clusters([{"name": "alpha", "host": "alpha-host"}, {"name": "gamma", "host": "g"}])
        self.mon.change_setting(self.row("hist_days", "alpha"), 14)
        saved = self.file(config.CLUSTERS_FILE)
        self.assertEqual([(c["name"], c.get("hist_days")) for c in saved], [("alpha", 14), ("gamma", None)])
        self.assertEqual(self.mon.cluster("alpha")["hist_days"], 14)
        self.assertTrue(any("@@Q" in s for s in self.world.scripts[-1:]))     # its history asked again

    def test_the_terminal_s_own_go_to_tui_json(self):
        self.mon.change_setting(Row("welcome"), True)
        self.assertTrue(self.file(os.path.join(config.CONF_DIR, "tui.json"))["welcome"])
        self.assertFalse(os.path.exists(config.SETTINGS_FILE))

    def test_the_charts_shown_first(self):
        row = Row("charts")
        self.assertEqual(self.text(row), "Progress: charts shown first: automatic")
        self.mon.change_setting(row, settings.parse(row, " F, loss,, F"))
        self.assertEqual(self.text(row), "Progress: charts shown first: F, loss")
        self.assertEqual(self.file(os.path.join(config.CONF_DIR, "tui.json"))["charts"], ["F", "loss"])

    def test_restore_the_defaults(self):
        S["local_every"] = 30
        self.mon.cluster("alpha")["queue_hide"] = ["User"]
        config.save_clusters(self.mon.clusters)
        self.mon.restore_defaults()
        self.assertEqual(self.file(config.SETTINGS_FILE)["local_every"], 2)
        self.assertEqual(self.file(config.CLUSTERS_FILE)[0]["queue_hide"], [])


if __name__ == "__main__":
    unittest.main()
