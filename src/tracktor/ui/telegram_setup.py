"""Settings > Notifications > Telegram: the steps to make your bot, the token, connecting it to your chat, a test."""
import html, os, threading

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from .. import telegram as tg
from .common import logo_jpg
from ..report import PLOT_MARK

STEPS = (
    "<ol style='margin-left:-20px'>"
    "<li>In Telegram (phone or computer) open <a href='https://t.me/BotFather'>@BotFather</a>, send it "
    "<tt>/newbot</tt> and answer its two questions: a name (e.g. <i>My Tracktor</i>) and a username ending in "
    "<i>bot</i> (e.g. <i>ana_tracktor_bot</i>).  It answers with a <b>token</b>, a line like "
    "<tt>123456789:AAH…</tt>.</li>"
    "<li>Paste the token below and press <b>Connect</b>.</li>"
    "<li>In Telegram, where you are logged in (easiest: the app on your phone), search your bot by its username, "
    "open it and press <b>Start</b> (or open the link that appears).  Tracktor then knows where to write.</li>"
    "<li>Press <b>Send test</b>.  That's all: what is sent and when is chosen below (the defaults are fine).</li>"
    "</ol>")
PLOTS = (f"<b>Which plots</b>: those your job announces by printing a line <tt>{PLOT_MARK} path/to/figure.png</tt> "
         "(relative to the folder it runs in), or, if it announces none, the newest images (png, jpg, pdf) written in "
         "its folder while it ran.  PDFs are shown as a picture of their first page and also sent as the file.")
NOTE = (f"<small>The token is kept in {tg.SECRET_FILE.replace(os.path.expanduser('~'), '~')}, readable only by you.  "
        "Messages, logs and plots go through Telegram's servers.  Tracktor sends them while it is running "
        "(window or tray).</small>")


class TelegramSetup(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.labels = []
        for txt in (STEPS, PLOTS, NOTE):
            lab = QLabel(txt); lab.setWordWrap(True); lab.setOpenExternalLinks(True); lay.addWidget(lab)
            self.labels.append(lab)
        self.steps_lbl = self.labels[0]
        form = QFormLayout(); lay.addLayout(form)
        self.token = QLineEdit(); self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("123456789:AAH…  (from @BotFather)")
        self.show_btn = QPushButton("Show"); self.show_btn.setCheckable(True)
        self.show_btn.toggled.connect(lambda on: self.token.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.token_row = QWidget(); row = QHBoxLayout(self.token_row); row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Bot token:")); row.addWidget(self.token, 1); row.addWidget(self.show_btn)
        form.addRow(self.token_row)
        self.connect_btn, self.test_btn, self.off_btn = (QPushButton("Connect"), QPushButton("Send test"),
                                                         QPushButton("Disconnect (use another bot)"))
        self.connect_btn.clicked.connect(self.start_connect); self.test_btn.clicked.connect(self.send_test)
        self.off_btn.clicked.connect(self.disconnect)
        row = QHBoxLayout()
        for b in (self.connect_btn, self.test_btn, self.off_btn):
            row.addWidget(b)
        row.addStretch(1); form.addRow(row)
        self.status = QLabel(); self.status.setWordWrap(True); self.status.setOpenExternalLinks(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        form.addRow("Status:", self.status)
        self._job, self._stop = None, False
        self.timer = QTimer(self); self.timer.timeout.connect(self.poll)
        sec = tg.load_secret()
        self.token.setText(sec.get("token", ""))
        self.show_state(sec)

    def set_status(self, text):
        """(A word-wrapped label in a form does not grow by itself when its text gets longer.)"""
        self.status.setText(text)
        QTimer.singleShot(0, lambda: self.status.setMinimumHeight(
            self.status.heightForWidth(max(self.status.width(), 300))))

    def show_state(self, sec=None):
        sec = tg.load_secret() if sec is None else sec
        if tg.ready(sec):
            self.set_status(f"<span style='color:#2a9d3a'>Connected</span>: bot "
                                f"<a href='https://t.me/{sec.get('bot', '')}'>@{html.escape(sec.get('bot', ''))}</a> "
                                f"writes to {html.escape(str(sec.get('chat_name', sec.get('chat'))))}.")
        else:
            self.set_status("Not set up.")
        on = tg.ready(sec)
        # the steps and the token only while no bot is connected
        for w in (self.steps_lbl, self.token_row, self.connect_btn):
            w.setVisible(not on)
        self.test_btn.setVisible(on); self.off_btn.setVisible(on)
        self.test_btn.setEnabled(on); self.off_btn.setEnabled(on)

    # ── background work, checked from a timer (Qt widgets only in this thread) ──
    def run(self, fn):
        self._res, self._stop = None, False
        self._job = threading.Thread(target=lambda: setattr(self, "_res", self._safe(fn)), daemon=True)
        self._job.start(); self.timer.start(300)
        for b in (self.connect_btn, self.test_btn, self.off_btn):
            b.setEnabled(False)

    @staticmethod
    def _safe(fn):
        try:
            return fn()
        except tg.TelegramError as e:
            return ("error", str(e))

    def poll(self):
        if getattr(self, "_link", None):
            self.set_status(self._link); self._link = None
        if self._job and self._job.is_alive():
            return
        self.timer.stop(); self._job = None
        tg.LISTEN_PAUSE.clear()
        self.connect_btn.setEnabled(True)
        kind, msg = self._res or ("error", "stopped")
        self.show_state()
        if kind == "error":
            self.set_status(f"<span style='color:#d04040'>{html.escape(msg)}</span>")
        elif kind == "info":
            self.set_status(msg)

    def stop(self):
        self._stop = True

    def start_connect(self):
        token = self.token.text().strip()
        if not token:
            self.set_status("<span style='color:#d04040'>Paste the token first (step 1).</span>"); return
        self.set_status("Checking the token…")
        tg.LISTEN_PAUSE.set()                     # the main window stops reading the bot's messages meanwhile
        logo = logo_jpg()

        def work():
            bot = tg.bot_name(token)
            code = tg.start_code()
            url = f"https://t.me/{bot}?start={code}"
            self._link = (f"Token OK.  Now, in Telegram (where you are logged in, e.g. on your phone), search "
                          f"<b>@{html.escape(bot)}</b>, open it and press <b>Start</b>.<br>"
                          f"Or open <a href='{url}'>{url}</a> in a browser or app where you are logged in.<br>"
                          f"Waiting for it (5 minutes)…")
            got = tg.wait_for_start(token, code, stop=lambda: self._stop)
            if not got:
                return "error", "No Start received in 5 minutes.  Press Connect again."
            chat, name = got
            sec = dict(token=token, bot=bot, chat=chat, chat_name=name)
            try:
                tg.set_profile(token, logo)       # Tracktor's logo, description and menu of commands
                sec["profile"] = tg.PROFILE_VERSION
            except tg.TelegramError:
                pass                              # not essential: the main window tries again
            tg.save_secret(sec)
            tg.send_text(tg.load_secret(), "✅ <b>Tracktor</b> is connected.  Finished jobs will be reported here; "
                                           "send /help to see what else I can do.")
            return "ok", ""
        self.run(work)

    def send_test(self):
        self.set_status("Sending…")

        def work():
            tg.send_text(tg.load_secret(), "🚜 <b>Tracktor</b>: test message.\nIf you read this, notifications work.")
            return "info", "<span style='color:#2a9d3a'>Sent: look at Telegram.</span>"
        self.run(work)

    def disconnect(self):
        try:
            os.remove(tg.SECRET_FILE)
        except OSError:
            pass
        self.token.clear(); self.show_state({})
