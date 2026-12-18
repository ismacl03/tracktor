"""Updates: once a day, ask GitHub whether there is a newer Tracktor; if so, a button in the top bar (and a
notification, also on Telegram if it is set up) opens a dialog with what changed and, for a clean clone on main, an
Update button (git pull + install.sh) and then Restart."""
import html, json, os, shutil, threading, time

from PyQt6.QtCore import QProcess, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from .. import telegram as tg
from ..config import APP, S, STATE_DIR
from ..local import running_jobs
from ..updates import CHECK_EVERY, UpdateError, check, install_info, updatable, update
from .common import ask, notify

SEEN_FILE = os.path.join(STATE_DIR, "update.json")     # the newest version already announced (not to repeat it)


class UpdatesMixin:
    def updates_init(self, top):
        """top: the layout of the top bar, where the button goes."""
        self.upd_btn = QPushButton("⬆ Update available"); self.upd_btn.hide()
        self.upd_btn.setToolTip(f"A newer {APP} is on GitHub: see what changed and update")
        self.upd_btn.clicked.connect(self.open_update)
        top.insertWidget(1, self.upd_btn)
        self.upd_t, self.upd_busy, self.upd_err = 0.0, False, ""
        self.upd_info, self.upd_new, self.upd_done = {}, None, False

    def update_check_tick(self):
        """From refresh(): start a check when one is due, show what the last one found."""
        if self.upd_done:
            return
        if not S["update_check"]:
            self.upd_btn.hide(); return
        if not self.upd_busy and time.time() - self.upd_t > CHECK_EVERY:
            self.upd_busy, self.upd_t = True, time.time()
            threading.Thread(target=self._update_check, daemon=True).start()
        r = self.upd_new
        self.upd_btn.setVisible(bool(r and r["new"]))
        if r and r["new"] and r["latest"] != _seen():
            _set_seen(r["latest"])
            n = len(r["new"])
            body = f"{n} change{'s' * (n > 1)}: " + "; ".join(m for _, m in r["new"][-3:])[:300]
            notify(f"{APP} update available", body)
            if tg.ready():
                try:
                    tg.send_text(tg.load_secret(), f"⬆ <b>{APP} update available</b>\n{html.escape(body)}\n"
                                                   "Update it from the window (button in the top bar).")
                except tg.TelegramError as e:
                    self.tg_errors.append(f"update notice: {e}")

    def _update_check(self):
        try:
            self.upd_info = install_info()
            self.upd_new, self.upd_err = check(self.upd_info), ""
        except UpdateError as e:
            self.upd_err = str(e)          # no connection now: try again at the next check
        finally:
            self.upd_busy = False

    def open_update(self):
        if self.upd_done:
            self.restart_app(); return
        r, info = self.upd_new, self.upd_info
        if not r:
            return
        d = QDialog(self); d.setWindowTitle(f"Update {APP}"); d.resize(640, 420)
        lay = QVBoxLayout(d)
        n = len(r["new"])
        lay.addWidget(QLabel(f"<b>{n} new change{'s' * (n > 1)}</b> on GitHub since the version you have:"))
        log = QPlainTextEdit("\n".join(f"{sha}  {msg}" for sha, msg in reversed(r["new"])))
        log.setReadOnly(True); lay.addWidget(log, 1)
        ok, why = updatable(info)
        busy = len(running_jobs()) if "track" in r["files"] else 0
        if ok and busy:
            ok, why = False, (f"This version changes <tt>track</tt>, and {busy} local job{'s' * (busy > 1)} started "
                              f"with it {'are' if busy > 1 else 'is'} running: update when "
                              f"{'they finish' if busy > 1 else 'it finishes'}.")
        note = QLabel(why if not ok else f"It runs <tt>git pull</tt> in {info['repo']} and then "
                                         "<tt>install.sh</tt>, and asks you to restart.")
        note.setWordWrap(True); lay.addWidget(note)
        bb = QDialogButtonBox(); lay.addWidget(bb)
        web = bb.addButton("Open on GitHub", QDialogButtonBox.ButtonRole.HelpRole)
        web.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(r["url"])))
        go = bb.addButton("Update", QDialogButtonBox.ButtonRole.AcceptRole); go.setEnabled(ok)
        bb.addButton("Close", QDialogButtonBox.ButtonRole.RejectRole).clicked.connect(d.reject)
        res = {}

        def run():
            res["out"] = update(info)

        def wait():
            if "out" not in res:
                return
            timer.stop()
            done, out = res["out"]
            if not done:
                note.setText("<b>The update failed</b>; nothing was changed in the installed copy if git pull "
                             "failed.  Output:"); log.setPlainText(out)
                go.setEnabled(False); return
            self.upd_done = True
            self.upd_btn.setText(f"⟳ Restart {APP}"); self.upd_btn.setToolTip("Restart to run the new version")
            d.accept()
            if ask(self, f"{APP} updated", "Updated.  Restart now to run the new version?"):
                self.restart_app()

        timer = QTimer(d); timer.timeout.connect(wait)
        go.clicked.connect(lambda: (go.setEnabled(False), note.setText("Updating…"),
                                    threading.Thread(target=run, daemon=True).start(), timer.start(300)))
        d.exec()

    def restart_app(self):
        """Quit and start again (a new instance once this one has gone, as only one may run)."""
        exe = shutil.which("tracktor") or os.path.expanduser("~/.local/bin/tracktor")
        QProcess.startDetached("/bin/sh", ["-c", 'sleep 2; exec "$0"', exe])
        self.quit_app()


def _seen():
    try:
        with open(SEEN_FILE) as f:
            return json.load(f).get("latest", "")
    except (OSError, ValueError):
        return ""


def _set_seen(sha):
    try:
        with open(SEEN_FILE, "w") as f:
            json.dump({"latest": sha, "t": int(time.time())}, f)
    except OSError:
        pass
