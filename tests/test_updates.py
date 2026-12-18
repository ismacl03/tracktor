"""The update check: which GitHub repository, what is new, and when updating is refused."""
import io, json, os, tempfile, unittest
from unittest import mock

from tracktor import updates


def fake_urlopen(payload):
    return mock.MagicMock(return_value=mock.MagicMock(
        __enter__=lambda s: io.BytesIO(json.dumps(payload).encode()), __exit__=lambda *a: False))


class GithubRepoTests(unittest.TestCase):
    def test_from_remote(self):
        for remote in ("git@github.com:someone/tracktor.git", "https://github.com/someone/tracktor",
                       "https://github.com/someone/tracktor.git/"):
            self.assertEqual(updates.github_repo({"remote": remote}), "someone/tracktor")

    def test_default(self):
        self.assertEqual(updates.github_repo({}), updates.DEFAULT_REPO)
        self.assertEqual(updates.github_repo({"remote": "git@gitlab.com:x/y.git"}), updates.DEFAULT_REPO)


class CheckTests(unittest.TestCase):
    def test_new_commits(self):
        payload = {"ahead_by": 2, "status": "ahead", "html_url": "u", "files": [{"filename": "track"}],
                   "commits": [{"sha": "a" * 40, "commit": {"message": "First\n\nbody"}},
                               {"sha": "b" * 40, "commit": {"message": "Second"}}]}
        with mock.patch("urllib.request.urlopen", fake_urlopen(payload)):
            r = updates.check({"commit": "c" * 40})
        self.assertEqual(r["new"], [("aaaaaaa", "First"), ("bbbbbbb", "Second")])
        self.assertEqual((r["latest"], r["files"]), ("b" * 40, ["track"]))

    def test_up_to_date(self):
        with mock.patch("urllib.request.urlopen", fake_urlopen({"ahead_by": 0, "status": "identical", "commits": []})):
            self.assertEqual(updates.check({"commit": "c" * 40})["new"], [])

    def test_nothing_to_compare(self):
        self.assertIsNone(updates.check({}))


class UpdatableTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.repo = self.dir.name
        os.mkdir(os.path.join(self.repo, ".git")); open(os.path.join(self.repo, "install.sh"), "w").close()

    def tearDown(self):
        self.dir.cleanup()

    def git(self, branch, dirty=""):
        def run(cmd, **kw):
            out = branch if "rev-parse" in cmd else dirty
            return mock.MagicMock(stdout=out + "\n", returncode=0)
        return mock.patch("subprocess.run", run)

    def test_clean_main(self):
        with self.git("main"):
            self.assertEqual(updates.updatable({"repo": self.repo}), (True, ""))

    def test_other_branch_or_changes_refused(self):
        with self.git("develop"):
            self.assertIn("branch develop", updates.updatable({"repo": self.repo})[1])
        with self.git("main", " M src/x.py"):
            self.assertIn("not committed", updates.updatable({"repo": self.repo})[1])

    def test_not_a_clone(self):
        self.assertFalse(updates.updatable({"repo": tempfile.gettempdir() + "/nowhere"})[0])


if __name__ == "__main__":
    unittest.main()
