"""settings.json and clusters.json with two Tracktors open at once (the window and the terminal): each one saves only
what it changed.  The files are in a temporary folder."""
import json, os, shutil, tempfile, unittest
from unittest import mock

from tracktor import config


class TwoAtOnce(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tracktor-config-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        for p in (mock.patch.object(config, "CONF_DIR", self.dir),
                  mock.patch.object(config, "CLUSTERS_FILE", os.path.join(self.dir, "clusters.json")),
                  mock.patch.object(config, "SETTINGS_FILE", os.path.join(self.dir, "settings.json")),
                  mock.patch.dict(config.S), mock.patch.object(config, "_settings_base", dict(config.S))):
            p.start()
            self.addCleanup(p.stop)
        config.save_clusters([{"name": "a", "host": "ha"}, {"name": "b", "host": "hb", "hidden": ["1"]}])
        self.window, self.terminal = config.load_clusters(), config.load_clusters()

    def saved(self):
        return {c["name"]: c for c in config.load_clusters()}

    def test_a_cluster_and_prices_from_the_window_survive_the_terminal(self):
        self.window.append({"name": "new", "host": "hn"})
        self.window[1]["usage"] = {"price": 3}
        config.save_clusters(self.window)
        self.terminal[1]["hidden"] = ["1", "2"]
        config.save_clusters(self.terminal)
        self.assertEqual(list(self.saved()), ["a", "b", "new"])
        self.assertEqual(self.saved()["b"], {"name": "b", "host": "hb", "hidden": ["1", "2"], "usage": {"price": 3}})

    def test_and_the_other_way_round(self):
        config.change_clusters(self.terminal, lambda c: c.update(hist_days=30))
        self.window[0]["every"] = 90
        config.save_clusters(self.window)
        self.assertEqual((self.saved()["a"]["hist_days"], self.saved()["a"]["every"]), (30, 90))

    def test_a_change_is_not_saved_twice_over_a_later_one(self):
        config.change_clusters(self.terminal, lambda c: c.update(hist_days=30))
        window = config.load_clusters()
        window[0]["hist_days"] = 5
        config.save_clusters(window)
        self.terminal[1]["hidden"] = []
        config.save_clusters(self.terminal)
        self.assertEqual(self.saved()["a"]["hist_days"], 5)

    def test_jobs_hidden_in_both_stay_hidden(self):
        self.window[1]["hidden"] = ["1", "2"]
        config.save_clusters(self.window)
        self.terminal[1]["hidden"] = ["3"]                 # "1" is no longer in sacct: taken out of the list
        config.save_clusters(self.terminal)
        self.assertEqual(self.saved()["b"]["hidden"], ["2", "3"])

    def test_a_removed_cluster_does_not_come_back(self):
        del self.window[0]
        config.save_clusters(self.window)
        self.terminal[0]["hidden"] = ["9"]
        config.save_clusters(self.terminal)
        self.assertEqual(list(self.saved()), ["b"])

    def test_a_renamed_cluster_keeps_its_place_and_what_the_other_saved(self):
        self.terminal[0]["hidden"] = ["9"]
        config.save_clusters(self.terminal)
        self.window[0]["name"] = "z"
        config.save_clusters(self.window)
        self.assertEqual(list(self.saved()), ["z", "b"])
        self.assertEqual(self.saved()["z"]["hidden"], ["9"])

    def test_a_file_that_cannot_be_read_is_written_whole(self):
        with open(config.CLUSTERS_FILE, "w") as f:
            f.write("{broken")
        config.save_clusters(self.window)
        self.assertEqual(list(self.saved()), ["a", "b"])

    def test_settings(self):
        config.save_settings()
        with open(config.SETTINGS_FILE) as f:
            other = json.load(f)
        other["tail_kb"] = 1000                            # the other one saved this meanwhile
        with open(config.SETTINGS_FILE, "w") as f:
            json.dump(other, f)
        config.S["local_every"] = 7
        config.save_settings()
        with open(config.SETTINGS_FILE) as f:
            got = json.load(f)
        self.assertEqual((got["tail_kb"], got["local_every"], config.S["tail_kb"]), (1000, 7, 1000))


if __name__ == "__main__":
    unittest.main()
