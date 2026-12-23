"""Main window: the Running / History tables (groups, hover ✓ / 🗑, context menus, history)."""
import signal

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QHBoxLayout, QMenu, QMessageBox, QToolButton, QTreeWidgetItem, QWidget

from ..local import alive, stop_job
from ..rows import history_filter, sort_key
from .common import ROW_COLORS, JobItem, ask, tell

class TablesMixin:
    """The Running / History tables (groups, hover ✓ / 🗑, context menus, history)."""

    # ── building the trees ──
    # Groups open/close by clicking their header (▸/▾).  Everything starts collapsed.
    def group_clicked(self, it, col=0):
        p = it.data(0, Qt.ItemDataRole.UserRole)
        is_group = it.data(0, Qt.ItemDataRole.UserRole + 1) and not p
        if (is_group or (p and p.get("kind") == "array")) and col not in it.treeWidget()._xcols:
            it.setExpanded(not it.isExpanded())     # -> on_fold

    def on_current(self, t, it):
        """Selection: "Running" has two tables; selecting in one clears the selection of the other."""
        pairs = {self.run_l: self.run_c, self.run_c: self.run_l, self.hist_l: self.hist_c, self.hist_c: self.hist_l}
        if it is not None and t in pairs:
            other = pairs[t]
            other.blockSignals(True); other.setCurrentItem(None); other.clearSelection(); other.blockSignals(False)
        if it is not None:
            self.open_info(it.data(0, Qt.ItemDataRole.UserRole))

    def fit_local(self):
        self.fit_top(self.run_l); self.fit_top(self.hist_l)

    def fit_top(self, t):
        """The local table takes just the height of its rows (up to half the tab); the clusters table the rest."""
        if not self.clusters:
            t.setMinimumHeight(0); t.setMaximumHeight(16777215); return
        rows, stack = 0, [t.invisibleRootItem()]
        while stack:
            it = stack.pop()
            for i in range(it.childCount()):
                ch = it.child(i); rows += 1
                if ch.isExpanded():
                    stack.append(ch)
        rowh = t.sizeHintForRow(0) if t.topLevelItemCount() else t.fontMetrics().height() + 6
        rowh = max(rowh, t.fontMetrics().height() + 4)
        h = t.header().sizeHint().height() + max(rows, 1) * rowh + 2 * t.frameWidth() + 4
        h = min(h, max(120, int(self.tabs.height() * 0.5)))
        t.setMinimumHeight(h); t.setMaximumHeight(h)

    def on_fold(self, tab, it, folded):
        g = it.data(0, Qt.ItemDataRole.UserRole + 1)
        if g:                                       # every group opens and closes on its own
            (self.open_groups.discard if folded else self.open_groups.add)((tab, g))
            self.set_group_text(it)
            if it.treeWidget() in (self.run_l, self.hist_l):
                self.fit_local()
            self.place_hover()
            return
        k = it.data(0, Qt.ItemDataRole.UserRole + 3)
        if k is not None:
            (self.open_arrays.discard if folded else self.open_arrays.add)((tab, k))
            if it.treeWidget() in (self.run_l, self.hist_l):
                self.fit_local()
            self.place_hover()

    def sort_clicked(self, t, col):
        """Click a column header: ascending, descending, then back to the usual order.  Both tables of the tab (local
        and clusters) sort the same way; the cluster groups keep their place."""
        A, D = Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder
        cur = t._sort
        new = (col, A) if not cur or cur[0] != col else (col, D) if cur[1] == A else None
        pair = (self.run_l, self.run_c) if t in (self.run_l, self.run_c) else (self.hist_l, self.hist_c)
        for x in pair:
            x._sort = new
            x.header().setSortIndicatorShown(new is not None)
            if new:
                x.header().setSortIndicator(*new)
            x._layout = None                    # rebuilt: back in the usual order, or sorted
        self.refresh()

    def update_columns(self, t, tab):
        t.setHeaderHidden(False)

    @staticmethod
    def set_group_text(gi):
        head = gi.data(0, Qt.ItemDataRole.UserRole + 2) or ""
        txt = ("▾  " if gi.isExpanded() else "▸  ") + head
        if gi.text(0) != txt:
            gi.setText(0, txt)

    def fill(self, t, tabname, groups, flat=None):
        """groups = [(group, header, rows)], row = (key, columns, payload, color[, children]).  Without clusters,
        no groups.  Updated in place: only the rows that change are removed/added (the list is not rebuilt and does
        not jump).  It is only rebuilt when the groups change (a cluster is added/removed)."""
        KEY = Qt.ItemDataRole.UserRole + 3
        if flat is None:
            flat = len(groups) == 1 and groups[0][0] == "Local"
        layout = (flat, [g for g, _, _ in groups])
        cur = t.currentItem(); cur_key = cur.data(0, KEY) if cur else None
        t.blockSignals(True)
        if layout != t._layout:
            t.clear(); t._items, t._groups, t._hover = {}, {}, None
            t.setRootIsDecorated(False)     # no Qt arrows on groups: click the header (▸/▾ in the text)
            if not flat:
                for g, head, _ in groups:
                    gi = JobItem(t, [head]); gi.setData(0, Qt.ItemDataRole.UserRole + 1, g)
                    gi.setData(0, JobItem.RANK_ROLE, len(t._groups))
                    gi.setToolTip(0, "Click to expand or collapse")
                    f = gi.font(0); f.setBold(True); gi.setFont(0, f)
                    gi.setFirstColumnSpanned(True)
                    gi.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                    gi.setExpanded((tabname, g) in self.open_groups)
                    t._groups[g] = gi
            t._layout = layout
        for g, head, rows in groups:
            self._sync(t, tabname, t.invisibleRootItem() if flat else t._groups[g], rows)
        if cur_key is not None and cur_key in t._items and t.currentItem() is not t._items[cur_key]:
            t.setCurrentItem(t._items[cur_key])
        t.blockSignals(False)
        for g, head, rows in groups:
            if g in t._groups:
                t._groups[g].setData(0, Qt.ItemDataRole.UserRole + 2, head)
                self.set_group_text(t._groups[g])
            self._update(t, rows)
        if t._sort:
            t.sortItems(*t._sort)
        self.update_columns(t, tabname)

    def _forget(self, t, it):
        t._items.pop(it.data(0, Qt.ItemDataRole.UserRole + 3), None)
        if t._hover is it:
            t._hover = None
        for i in range(it.childCount()):
            self._forget(t, it.child(i))

    def _sync(self, t, tab, parent, rows):
        KEY = Qt.ItemDataRole.UserRole + 3
        want = {r[0] for r in rows}
        for i in range(parent.childCount() - 1, -1, -1):        # remove rows that are gone
            ch = parent.child(i)
            if ch.data(0, KEY) not in want:
                self._forget(t, ch); parent.takeChild(i)
        for i, r in enumerate(rows):                              # insert new rows in place
            key, cols = r[0], r[1]
            ch = parent.child(i) if i < parent.childCount() else None
            it = t._items.get(key)
            if ch is not None and ch.data(0, KEY) == key:
                it = ch
            elif t._sort and it is not None and (it.parent() or t.invisibleRootItem()) is parent:
                pass                                              # sorted by a column: fill() sorts it afterwards
            else:
                if it is not None:                                # it was somewhere else: move it
                    par = it.parent() or t.invisibleRootItem()
                    par.takeChild(par.indexOfChild(it))
                else:
                    it = JobItem(cols); it.setData(0, KEY, key); t._items[key] = it
                parent.insertChild(min(i, parent.childCount()), it)
            kids = r[4] if len(r) > 4 else None
            self._sync(t, tab, it, kids or [])
            if kids:
                it.setExpanded((tab, key) in self.open_arrays)

    def _update(self, t, rows):
        for r in rows:
            key, cols, payload, color = r[:4]
            color = ROW_COLORS.get(color)
            it = t._items[key]
            for c, v in enumerate(cols):
                if c in t._xcols:
                    continue
                if it.text(c) != v:
                    it.setText(c, v)
                it.setData(c, Qt.ItemDataRole.ForegroundRole, color if (color and c == t._color_col) else None)
            it.setData(0, Qt.ItemDataRole.UserRole, payload)
            sk = (payload or {}).get("sort", {})
            for c, v in enumerate(cols):
                it.setData(c, JobItem.SORT_ROLE, sk[c] if c in sk else sort_key(t.headerItem().text(c), v))
            if payload and (payload.get("tip") or payload.get("cmd")):
                tip = payload.get("tip") or payload["cmd"]
                for c in range(len(cols)):
                    if c not in t._xcols:
                        it.setToolTip(c, tip)
            if len(r) > 4 and r[4]:
                self._update(t, r[4])

    # ── ✓ (remove from the history) and 🗑 (remove and delete its logs) on the row under the mouse ──
    def hover_target(self, t, it):
        """-> ("row", key, payload) for a job / array, ("group", name) for a Local / cluster header, or None."""
        if it is None:
            return None
        p = it.data(0, Qt.ItemDataRole.UserRole)
        if p:
            return ("row", it.data(0, Qt.ItemDataRole.UserRole + 3))
        g = it.data(0, Qt.ItemDataRole.UserRole + 1)
        return ("group", g) if g else None

    def hover_item(self, t, it):
        tgt = self.hover_target(t, it)
        if tgt is None:
            self.unhover(); return
        self._hover = (t, tgt)
        if self.hover_box is not None and self.hover_box.parent() is not t.viewport():
            self.hover_box.hide()
        self.hover_box = getattr(t, "_hover_box", None)
        if self.hover_box is None:
            box = QWidget(t.viewport()); t._hover_box = box; lay = QHBoxLayout(box); lay.setContentsMargins(0, 0, 4, 0); lay.setSpacing(2)
            box.btns = []
            for txt, color, delete in (("✓", "#2e9e48", False), ("🗑", "#d04040", True)):
                b = QToolButton(box); b.setText(txt); b.setAutoRaise(True)
                b.setStyleSheet(f"QToolButton {{ color: {color}; font-weight: bold; padding: 0 4px; }}")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _, d=delete: self.hover_action(d))
                lay.addWidget(b); box.btns.append(b)
            self.hover_box = box
        group = tgt[0] == "group"
        what = (f"all the jobs of {tgt[1]}" if group else "this job")
        self.hover_box.btns[0].setToolTip(f"Remove {what} from the history (logs are kept)")
        self.hover_box.btns[1].setToolTip(f"Remove {what} from the history and delete {'their logs' if group else 'its log'} "
                                          f"(temporary local logs, or the .out/.err on the cluster; logs saved with -l "
                                          f"are never deleted)")
        self.place_hover()

    def hover_item_of(self, t, tgt):
        return t._items.get(tgt[1]) if tgt[0] == "row" else t._groups.get(tgt[1])

    def place_hover(self):
        """Put the ✓ / 🗑 buttons at the right end of the hovered row (it may have moved after a refresh)."""
        if not self._hover or self.hover_box is None:
            return
        t, tgt = self._hover
        it = self.hover_item_of(t, tgt)
        r = t.visualItemRect(it) if it is not None else None
        if r is None or not r.isValid() or r.height() <= 0:
            self.unhover(); return
        box = self.hover_box
        h = r.height(); [b.setFixedHeight(h) for b in box.btns]
        box.adjustSize()
        box.setGeometry(t.viewport().width() - box.width(), r.top(), box.width(), h)
        box.show(); box.raise_()

    def unhover(self):
        self._hover = None
        if self.hover_box is not None:
            self.hover_box.hide()

    def eventFilter(self, obj, ev):
        for t in (self.hist_l, self.hist_c):
            if obj is t.viewport():
                if ev.type() == ev.Type.Leave:
                    if self.hover_box is None or not self.hover_box.underMouse():
                        self.unhover()
                elif ev.type() == ev.Type.MouseMove:
                    it = t.itemAt(ev.position().toPoint())
                    tgt = self.hover_target(t, it)
                    if tgt is None:
                        self.unhover()
                    elif not self._hover or self._hover != (t, tgt):
                        self.hover_item(t, it)
                elif ev.type() == ev.Type.Resize:
                    self.place_hover()
        return False

    def hover_action(self, delete):
        if not self._hover:
            return
        t, tgt = self._hover
        it = self.hover_item_of(t, tgt)
        p = it.data(0, Qt.ItemDataRole.UserRole) if it is not None else None
        self.unhover()
        # Act once Qt has finished handling the click: refresh() rebuilds parts of the tree (crash otherwise).
        if tgt[0] == "group":
            QTimer.singleShot(0, lambda: self.clear_history(delete, only=tgt[1]))
        elif p:
            QTimer.singleShot(0, lambda: self.remove_from_history(p, delete))

    def hist_filter(self):
        """The history search box and its drop-down -> match(*texts, error=False) (see rows.history_filter)."""
        return history_filter(self.hsearch.text(), self.hfilter.currentText())

    # ── right-click menus ──
    def context_menu(self, t, pos):
        it = t.itemAt(pos)
        if not it:
            return
        g = it.data(0, Qt.ItemDataRole.UserRole + 1)
        p = it.data(0, Qt.ItemDataRole.UserRole)
        menu = QMenu(self); acts = {}
        if g and g != "Local":
            c = self.cluster(g)
            acts[menu.addAction("Refresh now")] = lambda: self.poll_cluster(c, force=True)
            if t is self.run_c:
                acts[menu.addAction("Show cluster status")] = lambda: self.show_cluster_info(c)
            st = self.cstate.get(c["name"])
            if st and st.ok:
                acts[menu.addAction("Disconnect")] = lambda: self.disconnect_cluster(c)
            else:
                acts[menu.addAction("Connect… (log in from a terminal)")] = lambda: self.connect(c)
            menu.addSeparator()
            acts[menu.addAction("Edit…")] = lambda: self.edit_cluster(c)
            acts[menu.addAction("Remove cluster")] = lambda: self.remove_cluster(c)
        elif p and t in (self.run_l, self.run_c) and p["kind"] == "local":
            acts[menu.addAction("Terminate (SIGTERM)")] = lambda: self.stop(p, signal.SIGTERM, "Terminate")
            acts[menu.addAction("Kill (SIGKILL)")] = lambda: self.stop(p, signal.SIGKILL, "Kill")
        elif p and t in (self.run_l, self.run_c) and p["kind"] == "cluster":
            acts[menu.addAction("Cancel (scancel)")] = lambda: self.scancel(p)
        elif p and t in (self.run_l, self.run_c) and p["kind"] == "array":
            acts[menu.addAction(f"Cancel the whole array {p['id']} (scancel)")] = lambda: self.scancel(p)
        elif p and t in (self.hist_l, self.hist_c) and p["kind"] == "local":
            acts[menu.addAction("Run again…")] = lambda: self.relaunch(p)
        if not acts:
            return
        a = menu.exec(t.viewport().mapToGlobal(pos))
        if a in acts:
            acts[a]()

    def stop(self, j, sig, verb):
        if not alive(j["pid"]):
            self.refresh(); return
        if not ask(self, verb, f"{verb} «{j['label']}»?\n\n{j['cmd']}"):
            return
        try:
            stop_job(j["pid"], sig)
        except PermissionError:
            tell(self, verb, "Not allowed to send a signal to that process (or it is not a job started with track).")
        QTimer.singleShot(500, self.refresh)

    def relaunch(self, r):
        """Run a local job from the history again with `track`, in its folder, registering it in the same list."""
        try:
            plan = self.relaunch_plan(r)
        except FileNotFoundError as e:
            tell(self, "Run again", str(e)); return
        box = QMessageBox(self); box.setWindowTitle("Run again"); box.setIcon(QMessageBox.Icon.Question)
        box.setText(plan["text"])
        keep = box.addButton("Run, overwriting that log", QMessageBox.ButtonRole.AcceptRole) if plan["can_keep_log"] else None
        go = box.addButton("Run with a new temporary log" if keep else "Run", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        b = box.clickedButton()
        if b is not go and (keep is None or b is not keep):
            return
        self.relaunch_now(plan, keep_log=keep is not None and b is keep)
        self.tabs.setCurrentIndex(0)
        QTimer.singleShot(800, self.refresh)

    def clear_history(self, delete=False, only=None):
        """Clear history (✓) or Delete history (🗑) after asking (see JobsMixin.history_to_clear); only = "Local" or
        the name of one cluster; None = everything."""
        plan = self.history_to_clear(delete, only)
        if ask(self, plan["title"], plan["text"]):
            self.clear_history_now(plan)
