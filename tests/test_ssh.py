"""SSH helpers (ssh.py)."""
import unittest

from tracktor import ssh


class Login(unittest.TestCase):
    def test_logging_in_by_hand_leaves_a_master_connection_for_the_queries(self):
        argv = ssh.login_argv({"name": "alpha", "host": "alpha-host", "persist_hours": 48})
        self.assertEqual(argv[0], ssh.SSH)
        self.assertEqual(argv[-2:], ["alpha-host", "true"])
        for opt in ("ControlMaster=yes", "ControlPersist=48h", f"ControlPath={ssh.CTRL_DIR}/%C"):
            self.assertIn(opt, argv)


if __name__ == "__main__":
    unittest.main()
