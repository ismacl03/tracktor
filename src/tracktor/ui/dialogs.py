"""Dialogs: add / edit a cluster, folders and file types of the Scripts tab, settings."""
import html, os, threading

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QGridLayout,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton,
                             QScrollArea, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
                             QWidget)

from ..config import (CLUSTER_EVERY_DEFAULT, CLUSTER_SETTINGS, CLUSTERS_FILE, DEFAULTS, FILE_TYPES, FILE_TYPES_DEFAULT,
                      RUN_ACTIONS, S, SCRIPT_DEPTH, SETTINGS_FILE, cset, type_exts)
from ..ssh import bad_host, ssh_config_hosts, ssh_run
from .common import INFO_COLS, QUEUE_COLS, english_buttons, tell
from .telegram_setup import TelegramSetup


# ───────────────────────────── add / edit cluster dialog ─────────────────────────────
class ClusterDialog(QDialog):
    def __init__(self, parent, existing=None, taken=()):
        super().__init__(parent)
        self.setWindowTitle("Edit cluster" if existing else "Add cluster")
        self.taken = set(taken)
        lay = QVBoxLayout(self)
        form = QFormLayout(); lay.addLayout(form)
        self.name = QLineEdit(existing["name"] if existing else "")
        self.name.setPlaceholderText("e.g. Group cluster")
        self.host = QComboBox(); self.host.setEditable(True)
        self.host.addItems(ssh_config_hosts())
        self.host.setCurrentText(existing["host"] if existing else "")
        self.host.lineEdit().setPlaceholderText("alias from ~/.ssh/config or user@server")
        self.host.currentTextChanged.connect(self.host_changed)
        help_ = QLabel("Tracktor uses your normal <b>ssh</b>, so any <i>Host</i> from ~/.ssh/config (the list) or "
                       "<i>user@server</i> works.  Port, key, ProxyJump, etc. are set in ~/.ssh/config.  If the "
                       "cluster asks for a password, key passphrase or 2FA, right-click the cluster &gt; "
                       "<b>Connect…</b> afterwards.")
        help_.setWordWrap(True)
        self.result_lbl = QLabel(""); self.result_lbl.setWordWrap(True)
        test = QPushButton("Test connection"); test.clicked.connect(self.test)
        form.addRow("Name:", self.name)
        form.addRow("SSH host:", self.host)
        self.pre = QLineEdit(existing.get("pre", "") if existing else "")
        self.pre.setPlaceholderText("optional, e.g.  module load slurm   (only if squeue is not found)")
        form.addRow("Setup commands:", self.pre)
        self.every = QSpinBox(); self.every.setRange(10, 3600); self.every.setSuffix(" s")
        self.every.setValue(int(existing.get("every", CLUSTER_EVERY_DEFAULT)) if existing else CLUSTER_EVERY_DEFAULT)
        self.every.setToolTip("How often squeue/sacct are queried.  Querying very often loads the login node.")
        form.addRow("Poll every:", self.every)
        lay.addWidget(help_)
        row = QHBoxLayout(); row.addWidget(test, 0, Qt.AlignmentFlag.AlignTop); row.addWidget(self.result_lbl, 1)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        english_buttons(bb); bb.accepted.connect(self.check_accept); bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.setMinimumWidth(620)
        self._test_res = None
        self.timer = QTimer(self); self.timer.timeout.connect(self.poll_test)

    def host_changed(self, h):
        if not self.name.text().strip() or self.name.text() == getattr(self, "_auto_name", None):
            self._auto_name = h.split("@")[-1].split(".")[0]
            self.name.setText(self._auto_name)

    def test(self):
        host, pre = self.host.currentText().strip(), self.pre.text()
        if not host:
            return
        self.result_lbl.setText("Testing…"); self._test_res = None

        def run():
            ok, out, err = ssh_run(host, "squeue --version 2>&1 || echo NO_SLURM", timeout=30, pre=pre)
            self._test_res = (ok, out.strip(), err)
        threading.Thread(target=run, daemon=True).start()
        self.timer.start(300)

    def poll_test(self):
        if self._test_res is None:
            return
        self.timer.stop()
        ok, out, err = self._test_res
        QTimer.singleShot(0, self.adjustSize)
        if not ok:
            self.result_lbl.setText(f"<span style='color:#d04040'>Cannot connect without interaction: {err}</span><br>"
                                    "That is normal if the cluster asks for a password, key passphrase or 2FA: press "
                                    "<b>OK</b> and then right-click the cluster &gt; <b>Connect…</b>.")
        elif "NO_SLURM" in out or "not found" in out:
            self.result_lbl.setText("<span style='color:#d04040'>Connected, but Slurm (squeue) was not found.</span>")
        else:
            self.result_lbl.setText(f"<span style='color:#2a9d3a'>Connected. {out.splitlines()[-1] if out else ''}</span>")

    def check_accept(self):
        n, h = self.name.text().strip(), self.host.currentText().strip()
        if not n or not h:
            tell(self, "Missing data", "Please enter a name and an SSH host."); return
        if bad_host(h):
            tell(self, "SSH host", "The SSH host cannot start with «-» or contain spaces."); return
        if n == "Local" or n in self.taken:
            tell(self, "Name in use", f"There is already a group called «{n}»."); return
        self.accept()

    def value(self):
        return dict(name=self.name.text().strip(), host=self.host.currentText().strip(), pre=self.pre.text().strip(),
                    every=self.every.value())


class ScriptFoldersDialog(QDialog):
    """Where the "Scripts" tab of a cluster looks for batch scripts."""

    def __init__(self, parent, c):
        super().__init__(parent)
        self.setWindowTitle(f"Folders and file types · {c['name']}"); self.resize(640, 560)
        lay = QVBoxLayout(self)
        lab = QLabel(f"<b>Folders</b> on {html.escape(c['name'])} where to look, one per line (<tt>~/</tt> = your "
                     f"home there).  They are searched {SCRIPT_DEPTH} levels deep, skipping hidden folders.")
        lab.setWordWrap(True); lay.addWidget(lab)
        self.edit = QPlainTextEdit("\n".join(c.get("script_dirs", [])))
        self.edit.setPlaceholderText("~/project/scripts\n/scratch/me/runs")
        lay.addWidget(self.edit, 1)
        self.auto = QCheckBox(f"Also look in the folders of my jobs of the last {cset(c, 'hist_days')} days "
                              f"(only that folder, not below)")
        self.auto.setChecked(c.get("script_auto", True)); lay.addWidget(self.auto)
        lab = QLabel("<b>File types</b> (for all clusters): each category is a group of the list.  Extensions "
                     "separated by spaces.  Any listed file with <tt>#SBATCH</tt> lines goes to the sbatch "
                     "category.")
        lab.setWordWrap(True); lay.addWidget(lab)
        self.types = QTableWidget(0, 3); self.types.setHorizontalHeaderLabels(["Category", "Extensions", "Action"])
        self.types.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.types.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.types.verticalHeader().setVisible(False)
        for t in FILE_TYPES:
            self.add_type(t)
        lay.addWidget(self.types, 1)
        add = QPushButton("+ Add category"); add.clicked.connect(lambda: self.add_type(dict(name="", exts="", run="")))
        rm = QPushButton("− Remove selected"); rm.clicked.connect(lambda: self.types.removeRow(self.types.currentRow()))
        dflt = QPushButton("Defaults"); dflt.clicked.connect(self.default_types)
        row = QHBoxLayout(); row.addWidget(add); row.addWidget(rm); row.addStretch(1); row.addWidget(dflt)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        english_buttons(bb); bb.accepted.connect(self.accept); bb.rejected.connect(self.reject); lay.addWidget(bb)

    def add_type(self, t):
        r = self.types.rowCount(); self.types.insertRow(r)
        self.types.setItem(r, 0, QTableWidgetItem(t["name"])); self.types.setItem(r, 1, QTableWidgetItem(t["exts"]))
        cb = QComboBox()
        for k, v in RUN_ACTIONS.items():
            cb.addItem(v, k)
        cb.setCurrentIndex(list(RUN_ACTIONS).index(t.get("run", "")))
        self.types.setCellWidget(r, 2, cb)
        if not t["name"]:
            self.types.setCurrentCell(r, 0); self.types.editItem(self.types.item(r, 0))

    def default_types(self):
        self.types.setRowCount(0)
        for t in FILE_TYPES_DEFAULT:
            self.add_type(t)

    def value(self):
        dirs = [l.strip() for l in self.edit.toPlainText().splitlines() if l.strip()]
        return list(dict.fromkeys(dirs)), self.auto.isChecked()

    def type_values(self):
        out = []
        for r in range(self.types.rowCount()):
            n, e = self.types.item(r, 0), self.types.item(r, 1)
            t = dict(name=(n.text().strip() if n else ""), exts=(e.text().strip() if e else ""),
                     run=self.types.cellWidget(r, 2).currentData())
            if t["name"] and type_exts(t) and t["name"] not in [x["name"] for x in out]:
                out.append(t)
        return out


# ───────────────────────────── settings ─────────────────────────────
class WrapCheck(QWidget):
    """A checkbox whose text wraps (a long label does not widen the dialog)."""

    def __init__(self, text):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.box = QCheckBox(); self.lab = QLabel(text); self.lab.setWordWrap(True)
        lay.addWidget(self.box, 0, Qt.AlignmentFlag.AlignTop); lay.addWidget(self.lab, 1)
        self.toggled, self.isChecked, self.setChecked = self.box.toggled, self.box.isChecked, self.box.setChecked
        self.lab.mousePressEvent = lambda ev: self.box.toggle() if self.isEnabled() else None


class DurationEdit(QWidget):
    """A number of hours, typed in hours or in days."""

    def __init__(self, max_h):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        self.max_h = max_h
        self.n = QSpinBox(); self.n.setMaximumWidth(90)
        self.unit = QComboBox(); self.unit.addItems(["hours", "days"])
        lay.addWidget(self.n); lay.addWidget(self.unit); lay.addStretch(1)
        self.unit.currentIndexChanged.connect(self.unit_changed)
        self.unit_changed()

    def unit_changed(self):
        days = self.unit.currentIndex() == 1
        self.n.setRange(1, self.max_h // 24 if days else self.max_h)

    def setValue(self, h):
        h = int(h)
        days = h >= 24 and h % 24 == 0
        self.unit.setCurrentIndex(int(days)); self.unit_changed()
        self.n.setValue(h // 24 if days else h)

    def value(self):
        return self.n.value() * (24 if self.unit.currentIndex() == 1 else 1)


SECTIONS = [   # sections of the settings dialog (left sidebar)
    ("General", ["tray", "tray_notice", "update_check", "date_fmt", "log_font", "wrap_log", "tail_kb"]),
    ("Local", ["local_every"]),
    ("Clusters", ["show_pending", "show_gpus", "log_split", "close_on_exit"]),
    ("Notifications", ["@desktop", "notify_local", "notify_cluster", "notify_ok", "notify_start", "@telegram",
                       "tg_cluster", "tg_local", "tg_ok", "tg_min_min", "tg_tail", "tg_log", "tg_plots", "tg_max_plots",
                       "tg_quiet", "tg_commands"]),
]


class SettingsDialog(QDialog):
    def __init__(self, parent, clusters=()):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        body = QHBoxLayout(); lay.addLayout(body, 1)
        self.side = QListWidget(); self.side.setFixedWidth(150)
        self.pages = QStackedWidget()
        body.addWidget(self.side); body.addWidget(self.pages, 1)
        self.w, self.cl_vals = {}, {}
        for title, keys in SECTIONS:
            page = QWidget(); pl = QVBoxLayout(page); form = QFormLayout(); pl.addLayout(form)
            form.addRow(QLabel(f"<b>{title}</b>"))
            if title == "Clusters":
                if clusters:
                    # one cluster at a time: nothing is shown until one is picked in the drop-down
                    self.cl_vals = {c["name"]: dict({k: cset(c, k) for k in CLUSTER_SETTINGS},
                                                    queue_hide=list(c.get("queue_hide", [])),
                                                    parts_hide=list(c.get("parts_hide", [])),
                                                    storage_dirs=list(c.get("storage_dirs", []))) for c in clusters}
                    self.cl_combo = QComboBox(); self.cl_combo.addItem("Choose a cluster…", "")
                    for n in self.cl_vals:
                        self.cl_combo.addItem(n, n)
                    self.cl_combo.setMaximumWidth(260)
                    form.addRow("Cluster:", self.cl_combo)
                    self.cl_box = QWidget(); cf = QFormLayout(self.cl_box); cf.setContentsMargins(20, 0, 0, 0)
                    self.cl_spins = {}
                    for k, (dv, label, lo, hi, unit, tip) in CLUSTER_SETTINGS.items():
                        w = DurationEdit(hi) if unit == "h" else QSpinBox()
                        if unit != "h":
                            w.setRange(lo, hi); w.setSuffix(f" {unit}"); w.setMaximumWidth(140)
                        w.setToolTip(tip); cf.addRow(f"{label}:", w); self.cl_spins[k] = w
                    # which columns its status panel shows (the first one of each table always stays)
                    self.cl_cols = {}
                    for key, title_, cols in (("queue_hide", "Queue columns", QUEUE_COLS[1:]),
                                              ("parts_hide", "Partition columns", INFO_COLS[1:])):
                        box = QWidget(); grid = QGridLayout(box); grid.setContentsMargins(0, 0, 0, 0)
                        grid.setHorizontalSpacing(14); grid.setVerticalSpacing(2)
                        for n, col in enumerate(cols):
                            cb = QCheckBox(col); grid.addWidget(cb, n // 4, n % 4)
                            self.cl_cols[(key, col)] = cb
                        cf.addRow(f"{title_}:", box)
                    self.cl_storage = QPlainTextEdit(); self.cl_storage.setMaximumHeight(70)
                    self.cl_storage.setPlaceholderText("/gpfs/projects/mygroup\n~/data")
                    self.cl_storage.setToolTip(
                        "Folders to show in the Storage tab besides those found by themselves (your home, $SCRATCH, "
                        "$WORK…, and folders named after your user at the top of a disk or one level below).  One per "
                        "line: absolute, or starting with ~/")
                    cf.addRow("Extra storage folders:", self.cl_storage)
                    form.addRow(self.cl_box); self.cl_box.hide()
                    self._cl_cur = None
                    self.cl_combo.currentIndexChanged.connect(lambda _: self.cluster_picked(self.cl_combo.currentData()))
                    form.addRow(QLabel(""))
                    form.addRow(QLabel("<b>All clusters</b>"))
                else:
                    form.addRow(QLabel("<i>No clusters yet (add them with the + button).</i>"))
            for k in keys:
                if k == "@desktop":
                    form.addRow(QLabel("On this computer (desktop notifications):"))
                    continue
                if k == "@telegram":
                    form.addRow(QLabel(""))
                    form.addRow(QLabel("<b>Telegram</b>: on your phone, with the log and the plots"))
                    self.tg_setup = TelegramSetup(self); form.addRow(self.tg_setup)
                    form.addRow(QLabel("Send to Telegram:"))
                    continue
                d = DEFAULTS[k]
                if isinstance(d[0], bool):
                    w = WrapCheck(d[1]); w.setChecked(S[k]); form.addRow(w)
                elif isinstance(d[0], str):
                    w = QComboBox(); w.addItems(d[2]); w.setCurrentText(S[k]); w.setMaximumWidth(160)
                    form.addRow(d[1] + ":", w)
                else:
                    w = QSpinBox(); w.setRange(d[2], d[3]); w.setValue(S[k]); w.setSuffix(f" {d[4]}")
                    w.setMaximumWidth(140); form.addRow(d[1] + ":", w)
                self.w[k] = w
            pl.addStretch(1)
            scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            self.pages.addWidget(scroll); self.side.addItem(title)
        self.side.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.side.setCurrentRow(0)
        self.w["tray_notice"].setEnabled(S["tray"])
        self.w["tray"].toggled.connect(self.w["tray_notice"].setEnabled)
        self.w["notify_ok"].setEnabled(S["notify_local"] or S["notify_cluster"])
        for k in ("notify_local", "notify_cluster"):
            self.w[k].toggled.connect(lambda _: self.w["notify_ok"].setEnabled(
                self.w["notify_local"].isChecked() or self.w["notify_cluster"].isChecked()))
        self.w["tg_max_plots"].setEnabled(S["tg_plots"])
        self.w["tg_plots"].toggled.connect(self.w["tg_max_plots"].setEnabled)
        self.finished.connect(lambda _: self.tg_setup.stop())
        note = QLabel(f"<small>Saved in {SETTINGS_FILE.replace(os.path.expanduser('~'), '~')} "
                      f"(per-cluster settings in {CLUSTERS_FILE.replace(os.path.expanduser('~'), '~')}).</small>")
        note.setWordWrap(True); lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
                              | QDialogButtonBox.StandardButton.RestoreDefaults)
        english_buttons(bb); bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self.defaults)
        lay.addWidget(bb)

    def defaults(self):
        for k, d in DEFAULTS.items():
            w = self.w.get(k)
            if w is None:
                continue
            (w.setChecked if isinstance(d[0], bool) else w.setCurrentText if isinstance(d[0], str) else w.setValue)(d[0])
        for v in self.cl_vals.values():
            v.update({k: d[0] for k, d in CLUSTER_SETTINGS.items()}, queue_hide=[], parts_hide=[])
        if self.cl_vals:
            self._cl_cur = None; self.cluster_picked(self.cl_combo.currentData())

    def cluster_picked(self, name):
        self.save_cluster_fields()
        self._cl_cur = name
        self.cl_box.setVisible(name in self.cl_vals)
        if name in self.cl_vals:
            for k, w in self.cl_spins.items():
                w.setValue(self.cl_vals[name][k])
            for (key, col), cb in self.cl_cols.items():
                cb.setChecked(col not in self.cl_vals[name][key])
            self.cl_storage.setPlainText("\n".join(self.cl_vals[name]["storage_dirs"]))

    def save_cluster_fields(self):
        if self._cl_cur in self.cl_vals:
            v = self.cl_vals[self._cl_cur]
            v.update({k: w.value() for k, w in self.cl_spins.items()})
            for key in ("queue_hide", "parts_hide"):
                v[key] = [col for (k, col), cb in self.cl_cols.items() if k == key and not cb.isChecked()]
            v["storage_dirs"] = [x.strip() for x in self.cl_storage.toPlainText().splitlines() if x.strip()]

    def values(self):
        return {k: (w.isChecked() if isinstance(w, (QCheckBox, WrapCheck)) else w.currentText() if isinstance(w, QComboBox)
                    else w.value()) for k, w in self.w.items()}

    def cluster_values(self):
        """-> {cluster name: {setting: value}} (see CLUSTER_SETTINGS)"""
        if self.cl_vals:
            self.save_cluster_fields()
        return self.cl_vals
