"""Main window: scancel, connecting and adding / editing clusters (the queries to the clusters are in ..jobs)."""
import shlex, threading

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QDialog, QMessageBox

from ..config import save_clusters
from ..slurm import ClusterState
from ..ssh import connect_in_terminal, login_argv, ssh_run
from .common import ask, notify, tell
from .dialogs import ClusterDialog


class ClustersMixin:
    """scancel, connecting and adding / editing clusters."""

    def cluster_paths(self, info):
        s = self.cstate.get(info.get("cluster")) if info else None
        return s.log_paths.get(info["id"]) if s else None

    def logs_deleted(self, c, text):
        notify(f"{c['name']}: logs deleted", text)

    def remote(self, c, script, done, timeout=60):
        """Run a command on a cluster in the background; done(ok, out, err) is called in the window's thread."""
        res = {}

        def run():
            try:
                res["r"] = ssh_run(c["host"], script, timeout=timeout, pre=c.get("pre", ""))
            except Exception as e:
                res["r"] = (False, "", str(e))
        th = threading.Thread(target=run, daemon=True); th.start()

        def check():
            if th.is_alive():
                QTimer.singleShot(200, check); return
            done(*res["r"])
        QTimer.singleShot(200, check)

    def repoll(self, c):
        """Query a cluster's jobs now (after scancel / sbatch…) and once more a few seconds later, when Slurm has
        caught up (a cancelled job is still listed while it is being killed)."""
        self.poll_cluster(c, force=True)
        QTimer.singleShot(5000, lambda: self.poll_cluster(c, force=True))

    def scancel(self, p):
        c = self.cluster(p["cluster"])
        if not c or not ask(self, "Cancel", f"Cancel «{p['label']}» (job {p['id']}) on "
                                         f"{c['name']}?"):
            return
        res = {}

        def run():
            res["r"] = self.scancel_job(c, p)
        th = threading.Thread(target=run, daemon=True); th.start()

        def done():
            if th.is_alive():
                QTimer.singleShot(300, done); return
            ok, out, err = res["r"]
            if ok and not out.strip():           # gone from "Running" right away; the re-poll confirms it
                self.drop_cancelled(c, p)
                self.refresh()
            self.repoll(c)
            if not ok or out.strip():
                tell(self, "Cancel", f"scancel: {(out.strip() or err)}")
        QTimer.singleShot(300, done)

    def connect(self, c):
        if not connect_in_terminal(c):
            tell(self, "Connect", "No terminal emulator found.  Open one and run:\n\n"
                 + " ".join(shlex.quote(x) for x in login_argv(c)),
                 QMessageBox.Icon.Information)
            return
        s = self.cstate.get(c["name"])
        # retry a few times while the user logs in
        for k in range(1, 13):
            QTimer.singleShot(k * 5000, lambda: self.poll_cluster(c, force=not (s and s.ok)))

    # ── add / edit / remove clusters ──
    def add_cluster(self):
        d = ClusterDialog(self, taken=[c["name"] for c in self.clusters])
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        c = d.value(); self.clusters.append(c); save_clusters(self.clusters)
        self.cstate[c["name"]] = ClusterState()
        self.refresh()

    def edit_cluster(self, c):
        d = ClusterDialog(self, existing=c, taken=[x["name"] for x in self.clusters if x is not c])
        if d.exec() != QDialog.DialogCode.Accepted:
            return
        v = d.value()
        self.cstate.pop(c["name"], None)
        c.update(v); save_clusters(self.clusters)
        self.cstate[c["name"]] = ClusterState()
        self.refresh()

    def remove_cluster(self, c):
        if not ask(self, "Remove cluster", f"Remove «{c['name']}» from the window?\n(Nothing is changed "
                                f"on the cluster or in your ~/.ssh/config.)"):
            return
        self.clusters.remove(c); save_clusters(self.clusters); self.cstate.pop(c["name"], None)
        self.close_log_tabs(lambda i: i.get("cluster") == c["name"])
        self.refresh()
