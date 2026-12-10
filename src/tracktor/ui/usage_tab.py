"""Main window: the "Usage" tab, next to Running and History (CPU / GPU hours on a cluster per day, week or month;
cost with a fixed price or by tiers, hours granted, and what was used vs asked for)."""
import html, threading, time

from PyQt6.QtCore import QDate, QLocale, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog,
                             QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QMenu, QPushButton, QRadioButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
                             QTabWidget, QToolTip, QTreeWidget, QVBoxLayout, QWidget)

from ..config import S, date_str, qt_date_fmt, save_clusters
from ..ssh import ssh_run
from ..usage import (ACCOUNT_RE, TARIFFS, aggregate, billed_jobs, billing, billing_periods, by_account, current_tier, fmt_h,
                     fmt_wait, group_script, parse_accounts, parse_group, parse_usage, pricing, tier_cost,
                     usage_script)
from .common import SortItem, apply_sort, english_buttons, sortable

USAGE_EVERY = 600            # read sacct again after 10 min (while the tab is shown)
METRICS = [("gpu_h", "GPU hours"), ("cpu_h", "CPU hours"), ("bill_h", "Billing units × hours"), ("jobs", "Jobs")]
PERIODS = [("day", "Day"), ("week", "Week"), ("month", "Month")]
BAR, LINE = QColor("#4a90d9"), QColor("#e08e00")


def ucfg(c):
    """Usage settings of a cluster (stored in clusters.json)."""
    return c.setdefault("usage", {})


# ───────────────────────────── chart ─────────────────────────────
class UsageChart(QWidget):
    """Bars per period and, on the right axis, the running total."""

    def __init__(self):
        super().__init__()
        self.rows, self.key, self.title = [], "gpu_h", ""
        self.setMinimumHeight(150); self.setMouseTracking(True)
        self._bars = []

    def set_data(self, rows, key, title):
        self.rows, self.key, self.title = rows, key, title
        self.update()

    @staticmethod
    def nice(v):
        """A round axis maximum >= v."""
        if v <= 0:
            return 1
        e = 10 ** (len(str(int(v))) - 1)
        for m in (1, 2, 2.5, 5, 10):
            if m * e >= v:
                return m * e
        return 10 * e

    def paintEvent(self, ev):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette(); fg = pal.color(pal.ColorRole.WindowText); grid = QColor(fg); grid.setAlpha(40)
        fm = p.fontMetrics(); fh = fm.height()
        self._bars = []
        if not self.rows:
            p.setPen(fg); p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No usage in this period.")
            return
        vals = [r[self.key] for r in self.rows]
        cum, acc = [], 0.0
        for v in vals:
            acc += v; cum.append(acc)
        ymax, cmax = self.nice(max(vals)), self.nice(cum[-1])
        lw, rw = fm.horizontalAdvance(fmt_h(ymax)) + 12, fm.horizontalAdvance(fmt_h(cmax)) + 12
        plot = QRectF(lw, fh + 6, self.width() - lw - rw, self.height() - 2 * fh - 14)
        if plot.width() < 20 or plot.height() < 20:
            return
        p.setPen(fg)
        p.drawText(QRectF(lw, 0, plot.width(), fh + 4), Qt.AlignmentFlag.AlignLeft, self.title)
        p.setPen(LINE)
        p.drawText(QRectF(lw, 0, plot.width(), fh + 4), Qt.AlignmentFlag.AlignRight, "— running total")
        for k in range(5):                               # grid and both axes
            y = plot.bottom() - plot.height() * k / 4
            p.setPen(QPen(grid, 1)); p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(fg)
            p.drawText(QRectF(0, y - fh / 2, lw - 6, fh), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       fmt_h(ymax * k / 4))
            p.setPen(LINE)
            p.drawText(QRectF(plot.right() + 6, y - fh / 2, rw, fh), Qt.AlignmentFlag.AlignLeft |
                       Qt.AlignmentFlag.AlignVCenter, fmt_h(cmax * k / 4))
        n = len(vals); bw = plot.width() / n
        gap = min(bw * 0.2, 3) if bw > 3 else 0
        for i, v in enumerate(vals):
            h = plot.height() * v / ymax
            bwi = min(max(bw - gap, 1), 60)                 # few periods: not one huge block
            r = QRectF(plot.left() + (i + 0.5) * bw - bwi / 2, plot.bottom() - h, bwi, h)
            p.fillRect(r, BAR)
            self._bars.append((QRectF(plot.left() + i * bw, plot.top(), bw, plot.height()), i))
        path = QPainterPath()
        for i, c in enumerate(cum):
            pt = QPointF(plot.left() + (i + 0.5) * bw, plot.bottom() - plot.height() * c / cmax)
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        p.setPen(QPen(LINE, 2)); p.drawPath(path)
        # x labels: as many as fit
        p.setPen(fg)
        lab_w = max(fm.horizontalAdvance(r["label"]) for r in self.rows) + 12
        step = max(1, int(lab_w / bw) + 1)
        for i in range(0, n, step):
            x = plot.left() + (i + 0.5) * bw
            p.drawText(QRectF(x - lab_w / 2, plot.bottom() + 3, lab_w, fh), Qt.AlignmentFlag.AlignHCenter,
                       self.rows[i]["label"])

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        for r, i in self._bars:
            if r.contains(pos):
                x = self.rows[i]
                cum = sum(y[self.key] for y in self.rows[:i + 1])
                QToolTip.showText(ev.globalPosition().toPoint(),
                                  f"<b>{x['label']}</b><br>{x['jobs']} jobs<br>{fmt_h(x['cpu_h'])} CPU·h · "
                                  f"{fmt_h(x['gpu_h'])} GPU·h<br>running total: {fmt_h(cum)}", self)
                return
        QToolTip.hideText()


# ───────────────────────────── prices and hours granted ─────────────────────────────
class UsagePricesDialog(QDialog):
    """A fixed price per CPU / GPU hour, or a base price per CPU hour that drops with the hours used (tiers, as
    in BIFI's Agustina); and the hours granted."""

    def __init__(self, parent, c, accounts):
        """accounts: [(account, description)] to offer, the one you use most first."""
        super().__init__(parent)
        self.setWindowTitle(f"Prices & project — {c['name']}")
        self.resize(600, 860)
        u = ucfg(c); outer = QVBoxLayout(self)
        inner = QWidget(); lay = QVBoxLayout(inner)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff); scroll.setWidget(inner)
        outer.addWidget(scroll, 1)
        self.accounts = accounts
        intro = QLabel("For clusters where hours are paid for or granted by project.  0 = not used.  The hours "
                       "granted are counted from the <b>Since</b> date of the Usage tab.")
        intro.setWordWrap(True); lay.addWidget(intro)

        def spin(val, dec, mx, suffix=""):
            b = QDoubleSpinBox(); b.setDecimals(dec); b.setRange(0, mx); b.setValue(float(val or 0))
            b.setGroupSeparatorShown(True); b.setSuffix(suffix); b.setMaximumWidth(170)
            return b
        self.fixed_rb, self.tiers_rb = QRadioButton("Fixed price"), QRadioButton("By tiers: the price per hour "
                                                                                    "drops with the hours used")
        grp = QButtonGroup(self); grp.addButton(self.fixed_rb); grp.addButton(self.tiers_rb)
        (self.tiers_rb if u.get("mode") == "tiers" else self.fixed_rb).setChecked(True)
        # fixed
        self.fixed_box = QGroupBox(); f = QFormLayout(self.fixed_box)
        self.pc, self.pg = spin(u.get("price_cpu"), 4, 1e6), spin(u.get("price_gpu"), 4, 1e6)
        f.addRow("Price per CPU hour:", self.pc); f.addRow("Price per GPU hour:", self.pg)
        f.addRow(QLabel("<small>The CPUs of GPU jobs are counted as CPU hours too: set the CPU price to 0 if your "
                        "cluster only charges the GPUs.</small>"))
        # tiers
        self.tiers_box = QGroupBox(); t = QFormLayout(self.tiers_box)
        self.base = spin(u.get("base"), 4, 1e6)
        self.eq = spin(u.get("gpu_equiv"), 1, 1e4, " CPU hours")
        self.eq.setToolTip("How many CPU hours one GPU hour is charged as, on top of the CPUs of the job.  0 if the "
                           "job already reserves the CPUs that pay for the GPU (BIFI: 16 cores per GPU).")
        t.addRow("Base price per CPU hour:", self.base)
        t.addRow("1 GPU hour adds:", self.eq)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["From (CPU·h)", "Up to (CPU·h)", "× base price", "Max cost"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False); self.table.setMinimumHeight(190)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setToolTip("Each tier: the hours up to that number cost base price × factor (0 = free).  "
                              "Leave «Up to» empty in the last one: no limit.  «Max cost»: what the tier costs once all its "
                              "hours are used; past it, the hours are charged at the next tier's price.")
        for upto, fac in (u.get("tiers") or [[None, 1.0]]):
            self.add_tier(upto, fac)
        t.addRow(self.table)
        bar = QHBoxLayout()
        for txt, fn in (("+ Tier", lambda: self.add_tier(None, 1.0)), ("− Tier", self.del_tier)):
            b = QPushButton(txt); b.clicked.connect(fn); bar.addWidget(b)
        bar.addSpacing(16)
        load = QPushButton("Load tariff ▾"); menu = QMenu(load)
        for name, (tip, val) in TARIFFS.items():
            a = menu.addAction(name, lambda v=val: self.load_tariff(v)); a.setToolTip(tip)
        menu.setToolTipsVisible(True); load.setMenu(menu)
        load.setToolTip("Fill in the prices of a known cluster"); bar.addWidget(load)
        bar.addStretch(1); t.addRow(bar)
        self.preview_lbl = QLabel(); self.preview_lbl.setWordWrap(True); t.addRow(self.preview_lbl)
        # common
        common = QGroupBox(); g = QFormLayout(common)
        self.cur = QLineEdit(u.get("currency", "€")); self.cur.setMaximumWidth(80)
        self.bc, self.bg = spin(u.get("budget_cpu"), 0, 1e12), spin(u.get("budget_gpu"), 0, 1e12)
        g.addRow("Currency:", self.cur); g.addRow("CPU hours granted:", self.bc); g.addRow("GPU hours granted:", self.bg)
        # who pays, and from when
        billing = QGroupBox("Billing"); b = QFormLayout(billing)
        self.me_rb = QRadioButton("You: only your own hours count")
        self.acct_rb = QRadioButton("A project (Slurm account): the price depends on the hours of all its users")
        grp2 = QButtonGroup(self); grp2.addButton(self.me_rb); grp2.addButton(self.acct_rb)
        (self.acct_rb if u.get("billed") == "account" else self.me_rb).setChecked(True)
        self.acct = QComboBox(); self.acct.setEditable(True); self.acct.setMinimumWidth(260)
        for name, desc in accounts:
            self.acct.addItem(f"{name}  ({desc})" if desc else name, name)
        self.acct.setCurrentText(u.get("account") or (accounts[0][0] if accounts else ""))
        self.acct.setToolTip("The account the cluster bills: the one your jobs run under (sbatch -A), or the one "
                             "it hangs from if that is what is paid for")
        acct_note = QLabel("<small>Your cost = what the account pays − what it would pay without your hours.  The "
                           "account's hours are read with sreport (the other users' jobs stay hidden).</small>")
        acct_note.setWordWrap(True)
        self.yearly = QCheckBox("The billing period starts again every year on")
        self.bill_day = QDateEdit(); self.bill_day.setLocale(QLocale(QLocale.Language.English))
        self.bill_day.setDisplayFormat("d MMMM"); self.bill_day.setMaximumWidth(160)
        m, d = (int(x) for x in (u.get("bill_start") or "01-01").split("-"))
        self.bill_day.setDate(QDate(2001, m, d)); self.yearly.setChecked(bool(u.get("bill_start")))
        self.yearly.setToolTip("The tiers start from zero again on that day.  Unticked: everything is counted from "
                               "the «Since» date of the Usage tab.")
        day_row = QHBoxLayout(); day_row.addWidget(self.yearly); day_row.addWidget(self.bill_day); day_row.addStretch(1)
        acct_row = QHBoxLayout(); acct_row.addSpacing(22); acct_row.addWidget(QLabel("Account:"))
        acct_row.addWidget(self.acct); acct_row.addStretch(1)
        b.addRow(self.me_rb); b.addRow(self.acct_rb); b.addRow(acct_row); b.addRow(acct_note); b.addRow(day_row)
        self.acct_rb.toggled.connect(lambda on: (self.acct.setEnabled(on), acct_note.setEnabled(on)))
        self.acct.setEnabled(self.acct_rb.isChecked()); acct_note.setEnabled(self.acct_rb.isChecked())
        self.yearly.toggled.connect(self.bill_day.setEnabled); self.bill_day.setEnabled(self.yearly.isChecked())
        for w in (self.fixed_rb, self.fixed_box, self.tiers_rb, self.tiers_box, billing, common):
            lay.addWidget(w)
        lay.addStretch(1)
        bb = english_buttons(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject); outer.addWidget(bb)
        self.fixed_rb.toggled.connect(self.mode_changed); self.mode_changed()
        for w in (self.base, self.eq):
            w.valueChanged.connect(self.update_preview)
        self.cur.textChanged.connect(self.update_preview)
        self.table.itemChanged.connect(lambda _: self.update_preview())
        self.preview = self.preview_lbl
        self.update_preview()

    def mode_changed(self):
        self.fixed_box.setEnabled(self.fixed_rb.isChecked()); self.tiers_box.setEnabled(self.tiers_rb.isChecked())

    def add_tier(self, upto, fac):
        self.table.blockSignals(True)
        r = self.table.rowCount(); self.table.insertRow(r)
        for col in (0, 3):                               # computed
            x = QTableWidgetItem(""); x.setFlags(Qt.ItemFlag.ItemIsEnabled); self.table.setItem(r, col, x)
        self.table.setItem(r, 1, QTableWidgetItem("" if upto is None else
                                                  f"{upto:.0f}" if float(upto).is_integer() else f"{upto}"))
        self.table.setItem(r, 2, QTableWidgetItem(f"{float(fac):g}"))
        self.table.blockSignals(False); self.update_preview()

    def del_tier(self):
        r = self.table.currentRow()
        self.table.removeRow(r if r >= 0 else self.table.rowCount() - 1); self.update_preview()

    def load_tariff(self, v):
        self.tiers_rb.setChecked(True); self.base.setValue(v["base"]); self.eq.setValue(v["gpu_equiv"])
        self.cur.setText(v["currency"])
        if v.get("billed") == "account":
            self.acct_rb.setChecked(True)
            if not self.account() and self.accounts:
                self.acct.setCurrentText(self.accounts[0][0])
        if v.get("bill_start"):
            m, d = (int(x) for x in v["bill_start"].split("-"))
            self.yearly.setChecked(True); self.bill_day.setDate(QDate(2001, m, d))
        self.table.setRowCount(0)
        for upto, fac in v["tiers"]:
            self.add_tier(upto, fac)

    def tiers(self):
        """-> ([[up to, factor]] in increasing order, error text)"""
        out, err = [], ""
        for r in range(self.table.rowCount()):
            up = (self.table.item(r, 1).text() if self.table.item(r, 1) else "").strip().replace(",", "")
            fa = (self.table.item(r, 2).text() if self.table.item(r, 2) else "").strip().replace(",", ".")
            try:
                out.append([float(up) if up else None, float(fa or 0)])
            except ValueError:
                err = f"tier {r + 1}: not a number"
        ups = [x[0] for x in out]
        if None in ups[:-1]:
            err = err or "only the last tier can have no limit"
        elif [x for x in ups if x is not None] != sorted(x for x in ups if x is not None):
            err = err or "the «Up to» values must increase"
        return out, err

    def update_preview(self):
        if not hasattr(self, "preview"):
            return                                       # still being built
        tiers, err = self.tiers()
        cur, base = self.cur.text().strip() or "€", self.base.value()
        self.table.blockSignals(True)
        lo = 0.0
        for r, (up, fac) in enumerate(tiers):
            if self.table.item(r, 0):
                self.table.item(r, 0).setText(f"{lo:,.0f}")
            if self.table.item(r, 3):
                self.table.item(r, 3).setText("—" if up is None or err else f"{(up - lo) * base * fac:,.0f} {cur}")
                self.table.item(r, 3).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lo = up if up is not None else lo
        self.table.blockSignals(False)
        if err:
            self.preview.setText(f"<span style='color:#d04040'>{err}</span>"); return
        ex = [h for h in (1e4, 5e4, 1e5, 5e5, 1e6) if not tiers or tiers[-1][0] is None or h <= tiers[-1][0] * 2]
        self.preview.setText("<small>Cost of " + ",  ".join(f"{h:,.0f} h: {tier_cost(h, base, tiers):,.0f} {cur}"
                                                             for h in ex) + "</small>")

    def account(self):
        """The account chosen (the drop-down shows «name  (description)»)."""
        i = self.acct.findText(self.acct.currentText())
        return (self.acct.itemData(i) if i >= 0 else self.acct.currentText().split()[0]
                if self.acct.currentText().split() else "")

    def accept(self):
        if self.tiers_rb.isChecked() and self.tiers()[1]:
            return
        if self.acct_rb.isChecked() and not ACCOUNT_RE.match(self.account()):
            self.preview.setText("<span style='color:#d04040'>Write the Slurm account that is billed</span>")
            return
        super().accept()

    def value(self):
        return dict(mode="tiers" if self.tiers_rb.isChecked() else "fixed",
                    price_cpu=self.pc.value(), price_gpu=self.pg.value(),
                    base=self.base.value(), gpu_equiv=self.eq.value(), tiers=self.tiers()[0],
                    currency=self.cur.text().strip() or "€", budget_cpu=self.bc.value(), budget_gpu=self.bg.value(),
                    billed="account" if self.acct_rb.isChecked() else "me", account=self.account(),
                    bill_start=self.bill_day.date().toString("MM-dd") if self.yearly.isChecked() else None)


def account_line(u, x, bold=False):
    """«account smairt, this billing period (since …): 165,450 CPU·h, 1,363 GPU·h · you: 6,274 CPU·h (4 %), …»"""
    b = (lambda t: f"<b>{t}</b>") if bold else (lambda t: t)
    pct = lambda a, t: f" ({100 * a / t:.1f} %)" if t else ""
    when = (f"this billing period (since {date_str(x['start'])})" if u.get("bill_start")
            else f"since {date_str(x['start'])}")
    tot = [f"{fmt_h(x.get('cpu_h', 0))} CPU·h"] + ([f"{fmt_h(x['gpu_h'])} GPU·h"] if x.get("gpu_h") else [])
    mine = [f"{fmt_h(x.get('my_cpu_h', 0))} CPU·h{pct(x.get('my_cpu_h', 0), x.get('cpu_h', 0))}"]
    if x.get("gpu_h"):
        mine.append(f"{fmt_h(x.get('my_gpu_h', 0))} GPU·h{pct(x.get('my_gpu_h', 0), x['gpu_h'])}")
    return (f"Account {b(html.escape(u['account']))}, {when}: " + ", ".join(b(t) for t in tot)
            + "  ·  you: " + ", ".join(mine))


# ───────────────────────────── the tab ─────────────────────────────
class UsageMixin:
    """The "Usage" tab of the main window: one cluster at a time (drop-down)."""

    PERIOD_COLS = ["Period", "Jobs", "CPU·h", "GPU·h", "Billing·h", "Cost", "Total CPU·h", "Total GPU·h", "Total cost"]
    GROUP_COLS = ["", "Jobs", "CPU·h", "GPU·h", "Billing·h", "Cost", "% CPU·h", "% GPU·h"]

    def usage_page(self):
        w = QWidget(); w._cluster = None; w._usage_shown = None
        v = QVBoxLayout(w); v.setContentsMargins(4, 6, 4, 0)
        w.u_cluster = QComboBox(); w.u_cluster.setMinimumWidth(140)
        w.u_always = QCheckBox("since always"); w.u_since = QDateEdit(); w.u_since.setCalendarPopup(True)
        w.u_per = QComboBox(); [w.u_per.addItem(t, k) for k, t in PERIODS]
        w.u_metric = QComboBox(); [w.u_metric.addItem(t, k) for k, t in METRICS]
        prices = QPushButton("Set prices & project…")
        prices.setToolTip("What an hour costs (a fixed price or by tiers, or «Load tariff» for a known cluster), "
                          "who pays (you or a project's Slurm account: then your hours are compared with the "
                          "account's), when the billing year starts, and the hours granted")
        again = QPushButton("Refresh"); again.setToolTip("Read the accounting (sacct) again")
        w.u_lbl = QLabel(); w.u_lbl.setTextFormat(Qt.TextFormat.RichText)
        bar = QHBoxLayout()
        for x in (QLabel("Cluster"), w.u_cluster, QLabel("   Since"), w.u_since, w.u_always):
            bar.addWidget(x)
        bar.addStretch(1); bar.addWidget(prices); bar.addWidget(again)
        bar2 = QHBoxLayout()
        for x in (QLabel("Per"), w.u_per, QLabel("   Chart"), w.u_metric):
            bar2.addWidget(x)
        bar2.addWidget(w.u_lbl, 1)

        def changed(*_):
            c = self.cluster(w._cluster)
            if not c or w._loading_controls:
                return
            w.u_since.setEnabled(not w.u_always.isChecked())
            ucfg(c).update(since=None if w.u_always.isChecked() else w.u_since.date().toString("yyyy-MM-dd"),
                           per=w.u_per.currentData(), metric=w.u_metric.currentData())
            save_clusters(self.clusters)
            self.redraw_usage(w)
        w._loading_controls = False
        w.u_always.toggled.connect(changed); w.u_since.dateChanged.connect(changed)
        w.u_per.currentIndexChanged.connect(changed); w.u_metric.currentIndexChanged.connect(changed)
        w.u_cluster.currentTextChanged.connect(lambda name: self.usage_pick(w, name))
        prices.clicked.connect(lambda: self.usage_prices(w))
        again.clicked.connect(lambda: self.fetch_usage(self.cluster(w._cluster)))

        w.u_sum = QLabel(); w.u_sum.setWordWrap(True)
        w.u_sum.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        w.u_sum.setTextFormat(Qt.TextFormat.RichText)
        w.u_sum.setToolTip("In orange: you ask for much more than you use.  Asking for less (CPUs, --mem, --time) "
                           "gets your jobs started sooner, and costs less where hours are paid for.")
        w.u_chart = UsageChart()
        w.u_tabs = QTabWidget(); w.u_tabs.setDocumentMode(True)
        w.u_period, w.u_part, w.u_name = (self.usage_tree(self.PERIOD_COLS, w), self.usage_tree(self.GROUP_COLS, w),
                                          self.usage_tree(self.GROUP_COLS, w))
        w.u_part.headerItem().setText(0, "Partition"); w.u_name.headerItem().setText(0, "Job name")
        w.u_tabs.addTab(w.u_period, "By period"); w.u_tabs.addTab(w.u_part, "By partition")
        w.u_tabs.addTab(w.u_name, "By job name")
        split = QSplitter(Qt.Orientation.Vertical); split.setChildrenCollapsible(False)
        split.addWidget(w.u_chart); split.addWidget(w.u_tabs); split.setSizes([300, 300])
        v.addLayout(bar); v.addLayout(bar2); v.addWidget(w.u_sum); v.addWidget(split, 1)
        return w

    def usage_sync_clusters(self, w):
        """Keep the drop-down in step with the clusters (added, removed, renamed)."""
        names = [c["name"] for c in self.clusters]
        if [w.u_cluster.itemText(i) for i in range(w.u_cluster.count())] != names:
            cur = w._cluster
            w.u_cluster.blockSignals(True); w.u_cluster.clear(); w.u_cluster.addItems(names)
            w.u_cluster.setCurrentText(cur if cur in names else (names[0] if names else ""))
            w.u_cluster.blockSignals(False)
            self.usage_pick(w, w.u_cluster.currentText())

    def usage_pick(self, w, name):
        """Another cluster: its own Since / Per / Chart."""
        w._cluster = name or None; w._usage_shown = None
        c = self.cluster(name)
        if c:
            u = ucfg(c); w._loading_controls = True
            since = u.get("since")
            w.u_since.setDate(QDate.fromString(since, "yyyy-MM-dd") if since else QDate.currentDate().addMonths(-1))
            w.u_always.setChecked(not since); w.u_since.setEnabled(bool(since))
            w.u_per.setCurrentIndex(next((i for i, (k, _) in enumerate(PERIODS) if k == u.get("per", "day")), 0))
            w.u_metric.setCurrentIndex(next((i for i, (k, _) in enumerate(METRICS) if k == u.get("metric", "gpu_h")), 0))
            w._loading_controls = False
        self.render_usage(w)

    def usage_tree(self, cols, w):
        t = QTreeWidget(); t.setHeaderLabels(cols); t.setRootIsDecorated(False); t.setUniformRowHeights(True)
        t.setFont(self.run_c.font())
        t.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        t.header().setStretchLastSection(False)
        tips = {"CPU·h": "CPU hours: run time × CPUs given to the job",
                "GPU·h": "GPU hours: run time × GPUs given to the job",
                "Billing·h": "Run time × the job's «billing» weight (what Slurm's fairshare counts; on some "
                             "clusters, what is charged)",
                "Cost": "With the prices of «Set prices & project…» (by tiers: what the hours of that period cost, "
                        "given the hours used before them; per partition or job name: its share of the total)",
                "Total cost": "Cost from the «Since» date to the end of that period"}
        for k, name in enumerate(cols):
            if name in tips:
                t.headerItem().setToolTip(k, tips[name])
        sortable(t, lambda w=w: self.redraw_usage(w))
        return t

    def usage_prices(self, w):
        c = self.cluster(w._cluster)
        if not c:
            return
        d = UsagePricesDialog(self, c, self.usage_accounts(c))
        if d.exec() == QDialog.DialogCode.Accepted:
            ucfg(c).update(d.value()); save_clusters(self.clusters); self.redraw_usage(w)

    def usage_accounts(self, c):
        """[(account, description)] for the prices dialog: yours, the one with most hours first, then the ones
        they hang from."""
        s = self.cstate.get(c["name"])
        hours = {}
        for j in (s.usage or []) if s else []:
            if j.get("account"):
                hours[j["account"]] = hours.get(j["account"], 0.0) + j["cpus"] * j["elapsed"] / 3600
        parents = dict(s.assoc) if s else {}
        mine = sorted(set(hours) | set(parents), key=lambda a: (a == "none", -hours.get(a, 0.0), a))
        out = [(a, f"yours, {fmt_h(hours.get(a, 0.0))} CPU·h" + (f", under {parents[a]}" if parents.get(a) else ""))
               for a in mine]
        out += [(p, "parent of " + ", ".join(a for a in mine if parents.get(a) == p))
                for p in sorted({p for p in parents.values() if p and p not in mine and p != "root"})]
        return out

    def fetch_usage(self, c):
        s = self.cstate.get(c["name"]) if c else None
        if not s or s.usage_busy:
            return
        s.usage_busy = True

        def run():
            try:
                ok, out, err = ssh_run(c["host"], usage_script(), timeout=240, pre=c.get("pre", ""))
                if not ok:
                    raise OSError(err)
                jobs = parse_usage(out)
                if not jobs and "sacct" in out.lower() and ("error" in out.lower() or "not found" in out.lower()):
                    raise OSError(out.strip()[:200])
                s.usage, s.usage_err, s.assoc = jobs, "", parse_accounts(out)
            except Exception as e:
                s.usage_err = str(e) or "no connection"
            finally:
                s.usage_t, s.usage_busy = time.time(), False
        threading.Thread(target=run, daemon=True).start()

    def fetch_group(self, c, account, periods, key):
        """The hours of the whole account (sreport), per billing period, in the background."""
        s = self.cstate.get(c["name"])
        s.group_busy, s.group_key = True, key

        def run():
            try:
                ok, out, err = ssh_run(c["host"], group_script(account, periods), timeout=120, pre=c.get("pre", ""))
                if not ok:
                    raise OSError(err)
                s.group, s.group_err = parse_group(out, account), ""
            except Exception as e:
                s.group, s.group_err = None, str(e) or "no connection"
            finally:
                s.group_t, s.group_busy = time.time(), False
        threading.Thread(target=run, daemon=True).start()

    def usage_costs(self, w, c, s, u, since, per, now):
        """-> (aggregate of the billed jobs, billing() result or None, note while the account's hours are missing,
        the account's hours in the current billing period: dict(start, cpu_h, gpu_h, my_cpu_h, my_gpu_h) or None).
        The account's hours are read whenever a project is set, with or without prices."""
        jobs = billed_jobs(s.usage, u, s.assoc)
        a = aggregate(jobs, since, per, now)
        lo = since if since is not None else (a["summary"]["first"] or now)
        group, note, acct = None, "", None
        if by_account(u):
            periods = billing_periods(lo, now, u.get("bill_start"))
            key = (u["account"], tuple(int(p) for p, _ in periods))
            stale = s.group_key != key or now - s.group_t > USAGE_EVERY
            if w is not None and self.tabs.currentWidget() is w and not s.group_busy and stale:
                self.fetch_group(c, u["account"], periods, key)
            if s.group_key == key and s.group is not None:
                group = s.group
                acct = dict(group.get(int(periods[-1][0])) or {}, start=periods[-1][0])
            elif s.group_err and not s.group_busy:
                note = f"could not read the hours of account {u['account']}: {s.group_err[:150]}"
            else:
                note = f"reading the hours of account {u['account']} (sreport)…"
        return a, billing(u, jobs, a["rows"], lo, now, group), note, acct

    def redraw_usage(self, w):
        w._usage_shown = None; self.render_usage(w)

    def render_usage(self, w):
        """Called on every refresh: reads sacct when the tab is shown and the data is missing or old; redraws
        when something changed."""
        self.usage_sync_clusters(w)
        if w.u_since.displayFormat() != qt_date_fmt():
            w.u_since.setDisplayFormat(qt_date_fmt())
        name = w._cluster; c = self.cluster(name); s = self.cstate.get(name)
        if not c or not s:
            w.u_sum.setText("Add a cluster with the <b>+</b> button (top right) to see your usage there.")
            w.u_chart.set_data([], "gpu_h", ""); return
        if self.tabs.currentWidget() is w and not s.usage_busy and (
                s.usage is None and not s.usage_err or time.time() - s.usage_t > USAGE_EVERY):
            self.fetch_usage(c)
        u = ucfg(c)
        stamp = (name, s.usage_t, s.usage_busy, s.usage_err, s.group_t, s.group_busy, s.group_key,
                 repr(sorted(u.items())), S["date_fmt"], time.strftime("%Y%m%d%H"))
        if w._usage_shown == stamp:
            return
        w._usage_shown = stamp
        when = time.strftime("%H:%M", time.localtime(s.usage_t)) if s.usage_t else ""
        if s.usage_busy:
            w.u_lbl.setText("  reading the accounting (sacct)…")
        elif s.usage_err:
            w.u_lbl.setText(f"  <span style='color:#d04040'>could not read it: {html.escape(s.usage_err[:150])}</span>")
        else:
            w.u_lbl.setText(f"  <small>read at {when}</small>" if when else "")
        if s.usage is None:
            w.u_sum.setText("Reading your jobs from the cluster's accounting…" if s.usage_busy or not s.usage_err
                            else "Could not read the accounting of this cluster.")
            for t in (w.u_period, w.u_part, w.u_name):
                t.clear()
            w.u_chart.set_data([], "gpu_h", ""); return
        since = None if not u.get("since") else time.mktime(time.strptime(u["since"], "%Y-%m-%d"))
        per, key = u.get("per", "day"), u.get("metric", "gpu_h")
        now = time.time()
        a = aggregate(s.usage, since, per, now)
        cur = u.get("currency", "€")
        pr = pricing(u)
        units = pr[0] if pr else (lambda x: 0.0)
        tot = a["summary"]
        ab, bill, note, acct = self.usage_costs(w, c, s, u, since, per, now)
        row_cost, periods = bill if bill else ({}, [])
        total_cost = sum(row_cost.values())
        w.u_sum.setText(self.usage_summary(tot, u, since, total_cost if bill else None, cur, periods, note, acct))
        w.u_chart.set_data(a["rows"], key, dict(METRICS)[key] + " per " + dict(PERIODS)[per].lower())
        no_bill = all(abs(x["bill_h"] - x["cpu_h"]) < 1e-6 for x in a["rows"])    # billing = CPUs: nothing new
        # periods (in time order for the running totals; the newest first in the table)
        acc = dict(cpu=0.0, gpu=0.0, cost=0.0)
        info = {}
        for x in a["rows"]:
            cost = row_cost.get(x["t"], 0.0)
            acc["cpu"] += x["cpu_h"]; acc["gpu"] += x["gpu_h"]; acc["cost"] += cost
            info[x["t"]] = (acc["cpu"], acc["gpu"], cost, acc["cost"])
        t = w.u_period; vbar = t.verticalScrollBar().value(); t.clear()
        for x in reversed(a["rows"]):
            tc, tg, cost, tcost = info[x["t"]]
            vals = [x["jobs"], x["cpu_h"], x["gpu_h"], x["bill_h"], cost, tc, tg, tcost]
            it = SortItem([x["label"], str(x["jobs"]), fmt_h(x["cpu_h"]), fmt_h(x["gpu_h"]), fmt_h(x["bill_h"]),
                           f"{cost:,.2f} {cur}", fmt_h(tc), fmt_h(tg), f"{tcost:,.2f} {cur}"])
            it.setData(0, SortItem.SORT_ROLE, float(x["t"]))
            for k, val in enumerate(vals, 1):
                it.setData(k, SortItem.SORT_ROLE, float(val))
                it.setTextAlignment(k, Qt.AlignmentFlag.AlignRight)
            if not (x["cpu_h"] or x["gpu_h"]):
                for k in range(len(self.PERIOD_COLS)):
                    it.setForeground(k, QColor("#999"))
            t.addTopLevelItem(it)
        apply_sort(t); t.verticalScrollBar().setValue(vbar)
        tu = units(ab["summary"])          # the cost of a partition / job name: its share of the billed hours
        for t, groups, billed in ((w.u_part, a["parts"], ab["parts"]), (w.u_name, a["names"], ab["names"])):
            vbar = t.verticalScrollBar().value(); t.clear()
            for k_, x in sorted(groups.items(), key=lambda kv: -(kv[1]["gpu_h"] or 0) - kv[1]["cpu_h"] / 1e6):
                pcpu = 100 * x["cpu_h"] / tot["cpu_h"] if tot["cpu_h"] else 0
                pgpu = 100 * x["gpu_h"] / tot["gpu_h"] if tot["gpu_h"] else 0
                cost = total_cost * units(billed[k_]) / tu if tu and k_ in billed else 0.0
                it = SortItem([k_, str(x["jobs"]), fmt_h(x["cpu_h"]), fmt_h(x["gpu_h"]), fmt_h(x["bill_h"]),
                               f"{cost:,.2f} {cur}", f"{pcpu:.1f} %", f"{pgpu:.1f} %"])
                for k, val in enumerate([x["jobs"], x["cpu_h"], x["gpu_h"], x["bill_h"], cost, pcpu, pgpu], 1):
                    it.setData(k, SortItem.SORT_ROLE, float(val))
                    it.setTextAlignment(k, Qt.AlignmentFlag.AlignRight)
                t.addTopLevelItem(it)
            apply_sort(t); t.verticalScrollBar().setValue(vbar)
        for t, cols in ((w.u_period, self.PERIOD_COLS), (w.u_part, self.GROUP_COLS), (w.u_name, self.GROUP_COLS)):
            for col in ("Cost", "Total cost"):
                if col in cols:
                    t.setColumnHidden(cols.index(col), not bill)
            t.setColumnHidden(cols.index("Billing·h"), no_bill)

    @staticmethod
    def usage_summary(s, u, since, cost, cur, periods, note, acct):
        def pct(a, b):
            return f"{100 * a / b:.0f} %" if b else "—"
        warn = lambda txt: f"<span style='color:#d08000'>{txt}</span>"
        cur = html.escape(cur)
        first = date_str(s["first"]) if s["first"] else "—"
        head = (f"<b>Since {'always' if since is None else date_str(since)}</b>"
                f"  (first job that ran: {first})  ·  {s['jobs']:,} jobs ran")
        if s["running"] or s["pending"]:
            head += f"  ·  now {s['running']} running, {s['pending']} queued"
        lines = [head,
                 f"<b>{fmt_h(s['cpu_h'])} CPU·h</b>  ·  <b>{fmt_h(s['gpu_h'])} GPU·h</b>"
                 f"  ·  last 7 days: {fmt_h(s['last7']['cpu_h'])} CPU·h, {fmt_h(s['last7']['gpu_h'])} GPU·h"
                 f"  ·  last 30 days: {fmt_h(s['last30']['cpu_h'])} CPU·h, {fmt_h(s['last30']['gpu_h'])} GPU·h"
                 + (f"  ·  busiest: {s['busiest']['label']}" if s["busiest"] else "")]
        if acct is not None:
            lines.append(account_line(u, acct, bold=True))
        elif note:
            lines.append(warn(html.escape(note)))
        money = []
        if cost is not None:
            money.append(f"your cost: <b>{cost:,.2f} {cur}</b>")
            p = periods[-1] if periods else None
            if p and u.get("bill_start"):
                money.append(f"this billing period (since {date_str(p['start'])}): <b>{p['cost']:,.2f} {cur}</b>")
            if p and p["group"] is not None:
                money.append(f"the account pays <b>{p['group_cost']:,.2f} {cur}</b> for {fmt_h(p['group'])} h")
            if p and u.get("mode") == "tiers":
                h = p["group"] if p["group"] is not None else p["mine"]
                n, f, left = current_tier(h, u.get("tiers") or [])
                money.append(f"{'the account is' if p['group'] is not None else 'you are'} in tier {n} "
                             f"(× {float(f):g})" + (f", {fmt_h(left)} h until the next one" if left is not None else ""))
        for k, name in (("cpu", "CPU"), ("gpu", "GPU")):
            b = float(u.get(f"budget_{k}") or 0)
            if b:
                used = s[f"{k}_h"]
                txt = f"{name} hours granted: {pct(used, b)} used, {fmt_h(max(b - used, 0))} left"
                money.append(warn(txt) if used > 0.8 * b else txt)
        if money:
            lines.append("  ·  ".join(money))
        st = s["states"]
        if st:
            order = ["COMPLETED", "RUNNING", "PENDING", "CANCELLED", "TIMEOUT", "FAILED", "OUT_OF_MEMORY", "NODE_FAIL"]
            names = sorted(st, key=lambda k: (order.index(k) if k in order else 99, k))
            lines.append("Jobs submitted: " + ", ".join(f"{st[k]:,} {k.lower().replace('_', ' ')}" for k in names)
                         + f"  ·  queue wait: median {fmt_wait(s['wait_median'])}, longest {fmt_wait(s['wait_max'])}")
        b = s["bad"]
        if b["cpu_h"] or b["gpu_h"]:
            lines.append(f"In failed, cancelled or timed-out jobs: {fmt_h(b['cpu_h'])} CPU·h ({pct(b['cpu_h'], s['cpu_h'])})"
                         f", {fmt_h(b['gpu_h'])} GPU·h ({pct(b['gpu_h'], s['gpu_h'])})")
        eff = []
        if s["cpu_eff"] is not None:
            t = f"CPUs busy {100 * s['cpu_eff']:.0f} % of the time"
            eff.append(warn(t) if s["cpu_eff"] < 0.5 else t)
        if s["mem_eff"] is not None:
            t = f"memory peak {100 * s['mem_eff']:.0f} % of what was asked for"
            eff.append(warn(t) if s["mem_eff"] < 0.5 else t)
        if s["time_eff"] is not None:
            t = f"run time {100 * s['time_eff']:.0f} % of the time limit (median)"
            eff.append(warn(t) if s["time_eff"] < 0.3 else t)
        if eff:
            lines.append("Used vs asked for (finished jobs): " + "  ·  ".join(eff))
        return "<br>".join(lines)
