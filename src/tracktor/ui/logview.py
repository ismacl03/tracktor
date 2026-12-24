"""Main window: the log viewer on the right (tabs like a browser, Ctrl+F search), or the plots of the log."""
import html, re, time

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QTextCursor
from PyQt6.QtWidgets import QTextEdit

from ..config import S
from ..jobs import NO_PROGRESS
from ..local import read_tail
from .common import NO_SEL, ask


class LogViewMixin:
    """The log viewer on the right (tabs like a browser, Ctrl+F search)."""

    def split_logs(self, info=None):
        """Is the cluster job shown with its .out above and its .err below (Settings)?  Not when both go to the same
        file."""
        info = info or self.sel
        if not (S["log_split"] and info and info["kind"] == "cluster"):
            return False
        paths = self.cluster_paths(info)
        return not (paths and paths["out"] == paths["err"])

    def set_stream_buttons(self, info):
        """The buttons output / errors / plots.  Errors: only for cluster jobs, disabled if both go to the same file.
        With the split view (Settings) and for local jobs there is one button for the log: "Log"."""
        is_cl = bool(info) and info["kind"] == "cluster"
        split = is_cl and self.split_logs(info)
        plots = self.showing_plots(info)
        has_plots = bool(info) and info["kind"] in ("local", "cluster")
        self.out_btn.setText("Output (.out)" if is_cl and not split else "Log")
        self.out_btn.setVisible(has_plots); self.err_btn.setVisible(is_cl and not split)
        self.plot_btn.setVisible(has_plots)
        self.log_split.setVisible(not plots); self.plots.setVisible(plots)
        self.err_box.setVisible(split); self.out_head.setVisible(split)
        (self.plot_btn if plots else self.err_btn if is_cl and not split and self.eff_stream(info) == "err" else
         self.out_btn).setChecked(True)
        if split and not getattr(self, "_split_sized", False):
            h = self.log_split.height(); self.log_split.setSizes([h // 2, h - h // 2]); self._split_sized = True
        if not is_cl or split:
            self.out_btn.setToolTip("")
            return
        paths = self.cluster_paths(info)
        same = bool(paths) and paths["out"] == paths["err"]
        self.err_btn.setEnabled(not same)
        self.err_btn.setToolTip("This job writes its errors to the same file as its output (Slurm's default when "
                                "--error is not used)" if same else (paths["err"] if paths else ""))
        self.out_btn.setToolTip(paths["out"] if paths else "")

    def set_stream(self, stream):
        """Show the output ("out"), the errors ("err") or the plots ("plot")."""
        if stream != self.stream:
            self.stream = stream
            if self._cur_tab in self.tabdata:
                self.tabdata[self._cur_tab].update(stream=stream, auto=False)
            if stream == "plot":
                self.close_find()
            if self.sel:
                self.select(self.sel)

    # ── the plots ──
    def showing_plots(self, info=None):
        """Are the plots of the job shown instead of its log?"""
        info = info or self.sel
        return self.stream == "plot" and bool(info) and info["kind"] in ("local", "cluster")

    def show_plots(self):
        progress, message = self.job_progress(self.sel)
        tab = self.tabdata.get(self._cur_tab, {})
        if progress is None and message == NO_PROGRESS and tab.get("auto"):
            self.set_stream("out")               # opened on its plots by itself (Settings), but it has none
            return
        self.plots.show_progress(progress, message, S["plots_cols"])

    # ── selection and log ──
    def select(self, info):
        if not info:
            return
        self.sel = info
        extra = ""
        script = info["kind"] == "script"
        # no error/warning colours in scripts.  Adding / removing them changes the formats of the text shown, which
        # Qt reports as a text change: it must not count as an edit of the script (the log would become its text)
        self._loading = True
        self.hl.setDocument(None if script else self.out.document())
        self._loading = False
        if not script:
            self.out.setReadOnly(True)
        if script:
            self._title_paths, self._title_eff = None, ""
            self.title.setText(f"<b>{html.escape(info['label'])}</b>  —  {html.escape(info['cluster'])}  ·  "
                               f"{html.escape(info['path'])}<br><small>Edit it here; Ctrl+S saves it on the cluster"
                               + {"sbatch": "; «sbatch…» submits it", "bash": "; «Run…» runs it with bash"}.get(
                                   info.get("run"), "") + ".</small>")
            self.set_stream_buttons(None)
            self.show_script(force=True)
            return
        self.update_script_buttons()
        if info["kind"] == "local":
            where = info["log"]
        elif info["kind"] == "array":
            where = f"{info['cluster']}  ·  array {info['id']}"
        else:
            paths = self.cluster_paths(info)
            where = f"{info['cluster']}  ·  job {info['id']}" + (f"  ·  {paths[self.eff_stream()]}" if paths else "")
            if not info.get("running"):
                self.fetch_eff(info["cluster"], info["id"])
                st = self.cstate.get(info["cluster"])
                extra = (st.eff.get(info["id"]) if st else "") or ""
        self._title_paths = self.cluster_paths(info) if info["kind"] == "cluster" else None
        self._title_eff = extra
        self.title.setText(f"<b>{html.escape(info['label'])}</b>  —  {html.escape(where)}<br>"
                           f"<small>{html.escape(info.get('cmd', ''))}</small>"
                           + (f"<br><small>{extra}</small>" if extra else ""))
        self.set_stream_buttons(info)
        self.show_log(force=True)

    def eff_stream(self, info=None):
        """Which file is the log: "out" or "err"."""
        info = info or self.sel
        if self.split_logs(info) or self.stream == "plot":
            return "out"
        paths = self.cluster_paths(info)
        return "out" if (paths and paths["out"] == paths["err"]) else self.stream

    def current_log_text(self):
        i = self.sel
        if i["kind"] == "local":
            return read_tail(i["log"])
        if i["kind"] == "array":
            return (f"Array {i['id']} ({len(i.get('ids', []))} tasks in this list).\n"
                    "Expand it and click a task to see its log.")
        st = self.eff_stream()
        self.fetch_cluster_log(i["cluster"], i["id"], i.get("running", False), st)
        s = self.cstate.get(i["cluster"])
        got = s.logs.get((i["id"], st)) if s else None
        return got[0] if got else "(reading the log from the cluster…)"

    def show_err(self, force=False):
        """Split view: the .err of the cluster job in the lower half."""
        i = self.sel
        self.fetch_cluster_log(i["cluster"], i["id"], i.get("running", False), "err")
        s = self.cstate.get(i["cluster"])
        got = s.logs.get((i["id"], "err")) if s else None
        txt = got[0] if got else "(reading the errors from the cluster…)"
        paths = self.cluster_paths(i)
        for h, name, st in ((self.out_head, "Output (.out)", "out"), (self.err_head, "Errors (.err)", "err")):
            t = f"<b>{name}</b>" + (f"  <small>{html.escape(paths[st])}</small>" if paths else "")
            if h.text() != t:
                h.setText(t)
        sb = self.err_view.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 3
        if force or txt != self.err_view.toPlainText():
            pos = sb.value()
            self.err_view.setPlainText(txt)
            if force or at_bottom:
                self.err_view.moveCursor(QTextCursor.MoveOperation.End)
            else:
                sb.setValue(pos)

    def show_log(self, force=False):
        if not self.sel:
            return
        if self.sel["kind"] == "script":
            return self.show_script(force)
        if self.showing_plots():
            self.show_plots()
            self.refresh_title()
            return
        sb = self.out.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 3
        txt = self.current_log_text()
        if force or txt != self.out.toPlainText():
            pos = sb.value()
            self.out.setPlainText(txt)
            if self.searching():                 # while searching: do not jump to the end, stay where we were
                if not force:
                    sb.setValue(pos)
                self.update_find(jump=force)
            elif force or at_bottom:
                self.out.moveCursor(QTextCursor.MoveOperation.End)
            else:
                sb.setValue(pos)
        if self.split_logs():
            self.show_err(force)
        self.refresh_title()

    def refresh_title(self):
        """The paths or the efficiency of a cluster job are known after a while: then the title and the buttons too."""
        if self.sel and self.sel["kind"] == "cluster":
            st = self.cstate.get(self.sel["cluster"])
            eff = (st.eff.get(self.sel["id"]) if st and not self.sel.get("running") else "") or ""
            if self.cluster_paths(self.sel) != self._title_paths or eff != self._title_eff:
                self.select(self.sel)

    # ── log search ──
    def searching(self):
        return self.findbar.isVisible() and bool(self.find_edit.text())

    def open_find(self):
        if self.showing_plots():                 # the search is in the log
            self.set_stream("out")
        self.findbar.show(); self.find_edit.setFocus(); self.find_edit.selectAll()
        self.update_find(jump=True)

    def close_find(self):
        self.findbar.hide(); self.matches, self.find_idx = [], -1
        self.out.setExtraSelections([]); self.find_count.setText("")

    def update_find(self, jump=False):
        q = self.find_edit.text()
        if not q or not self.findbar.isVisible():
            self.matches = []; self.out.setExtraSelections([]); self.find_count.setText(""); return
        doc = self.out.toPlainText().lower()
        self.matches = [m.start() for m in re.finditer(re.escape(q.lower()), doc)][:5000]
        if not self.matches:
            self.find_idx = -1; self.out.setExtraSelections([])
            self.find_count.setText("no matches"); return
        if jump or self.find_idx < 0:
            top = self.out.cursorForPosition(self.out.viewport().rect().topLeft()).position()
            self.find_idx = next((i for i, p in enumerate(self.matches) if p >= top), 0)
            self.go_match(self.find_idx)
        else:
            self.find_idx = min(self.find_idx, len(self.matches) - 1)
            self.paint_matches()

    def find_step(self, d):
        if not self.matches:
            self.update_find(jump=True); return
        self.go_match((self.find_idx + d) % len(self.matches))

    def go_match(self, i):
        self.find_idx = i
        n = len(self.find_edit.text()); cur = QTextCursor(self.out.document())
        cur.setPosition(self.matches[i]); cur.setPosition(self.matches[i] + n, QTextCursor.MoveMode.KeepAnchor)
        self.out.setTextCursor(cur); self.out.ensureCursorVisible()
        self.paint_matches()

    def paint_matches(self):
        n = len(self.find_edit.text()); sels = []
        for i, p in enumerate(self.matches[:2000]):
            sel = QTextEdit.ExtraSelection(); cur = QTextCursor(self.out.document())
            cur.setPosition(p); cur.setPosition(p + n, QTextCursor.MoveMode.KeepAnchor); sel.cursor = cur
            sel.format.setBackground(QColor("#ff9632" if i == self.find_idx else "#f5e663"))
            sel.format.setForeground(QColor("black"))
            sels.append(sel)
        self.out.setExtraSelections(sels)
        self.find_count.setText(f"{self.find_idx + 1}/{len(self.matches)}")

    # ── log tabs (like a browser): click = open in the current tab, double click = open in a new tab; a job that
    # is already open in a tab just brings that tab to the front ──
    @staticmethod
    def tab_title(info):
        if info["kind"] == "script":
            return f"📝 {info['label']}"
        return info["label"] if info["kind"] == "local" else f"{info['label']}  [{info['id']}]"

    @staticmethod
    def tab_tip(info):
        if info["kind"] == "script":
            return f"{info['cluster']}  ·  {info['path']}"
        if info["kind"] == "local":
            return f"{info['label']}\n{info.get('log', '')}"
        return f"{info['label']}\n{info['cluster']}  ·  {'array' if info['kind'] == 'array' else 'job'} {info['id']}"

    def tab_index(self, tid):
        return next((i for i in range(self.logtabs.count()) if self.logtabs.tabData(i) == tid), -1)

    def find_tab(self, key):
        return next((i for i in range(self.logtabs.count())
                     if self.tabdata[self.logtabs.tabData(i)]["info"].get("key") == key), -1)

    def set_tab_info(self, i, info):
        d = self.tabdata.get(self.logtabs.tabData(i))
        dirty = bool(d) and d["info"] is info and self.script_dirty(d)
        self.logtabs.setTabText(i, ("● " if dirty else "") + self.tab_title(info))
        self.logtabs.setTabToolTip(i, self.tab_tip(info) + ("\n(unsaved changes)" if dirty else ""))

    def open_info(self, info, new=False):
        if not info:
            return
        key, cur = info.get("key"), self.logtabs.currentIndex()
        i = self.find_tab(key)
        lr = self._last_replace
        if (new and lr and i == cur >= 0 and lr[0] == self.logtabs.tabData(cur) and lr[2] == key
                and time.time() - lr[3] < 2):
            # the first click of this double click put the job in the current tab: give that tab its log back
            self.tabdata[lr[0]].update(lr[1]); self.set_tab_info(cur, lr[1]["info"])
            self._last_replace, i = None, -1
        elif i >= 0:
            if i != cur:
                self.logtabs.setCurrentIndex(i)          # -> tab_changed
            return
        if cur >= 0 and self.script_dirty(self.tabdata[self.logtabs.tabData(cur)]):
            new = True                                   # never replace a script with unsaved changes
        # from a tab with plots, the plots of the next job too; else as Settings say
        stay = cur >= 0 and self.tabdata[self.logtabs.tabData(cur)]["stream"] == "plot"
        auto = S["plots_open"] and info["kind"] in ("local", "cluster")
        view = dict(info=info, stream="plot" if stay or auto else "out", auto=auto, scroll=None)
        if new or cur < 0:
            self._tab_seq += 1; tid = self._tab_seq
            self.tabdata[tid] = view
            self._last_replace = None
            self.logtabs.blockSignals(True)
            i = self.logtabs.addTab(""); self.logtabs.setTabData(i, tid); self.set_tab_info(i, info)
            self.logtabs.blockSignals(False)
        else:
            self.save_scroll()
            i, tid = cur, self.logtabs.tabData(cur)
            self._last_replace = (tid, dict(self.tabdata[tid]), key, time.time())
            self.tabdata[tid] = view
            self.set_tab_info(i, info)
        if i != self.logtabs.currentIndex():
            self.logtabs.blockSignals(True); self.logtabs.setCurrentIndex(i); self.logtabs.blockSignals(False)
            self.save_scroll()
        self._cur_tab = None
        self.activate(i)

    def save_scroll(self):
        d = self.tabdata.get(self._cur_tab)
        if d and d["info"].get("kind") == "script" and d.get("orig") is not None:
            d["cursor"] = self.out.textCursor().position()
        if d and not self.showing_plots(d["info"]):
            sb = self.out.verticalScrollBar()
            d["scroll"] = None if sb.value() >= sb.maximum() - 3 else sb.value()

    def tab_changed(self, i):
        tid = self.logtabs.tabData(i) if i >= 0 else None
        if tid is not None and tid == self._cur_tab:
            return                                       # same tab, only its position changed
        self.save_scroll()
        self.activate(i)

    def activate(self, i):
        if i < 0 or not self.logtabs.count():
            self._cur_tab = None; self.clear_selection(); return
        tid = self.logtabs.tabData(i); d = self.tabdata[tid]
        self._cur_tab = tid; self.stream = d["stream"]
        self.select(d["info"])
        if d["scroll"] is not None:
            self.out.verticalScrollBar().setValue(d["scroll"])

    def close_tab(self, i):
        if i < 0:
            return
        tid = self.logtabs.tabData(i)
        d = self.tabdata.get(tid)
        if d and self.script_dirty(d):
            if i != self.logtabs.currentIndex():
                self.logtabs.setCurrentIndex(i)
            if not ask(self, "Close", f"«{d['info']['label']}» has unsaved changes.  Close it and lose them?"):
                return
        if tid == self._cur_tab:
            self._cur_tab = None
        self.tabdata.pop(tid, None)
        self._last_replace = None
        self.logtabs.removeTab(i)                        # -> tab_changed (another tab, or none)
        if not self.logtabs.count():
            self._cur_tab = None; self.clear_selection()

    def close_log_tabs(self, pred):
        for i in reversed(range(self.logtabs.count())):
            if pred(self.tabdata[self.logtabs.tabData(i)]["info"]):
                self.close_tab(i)

    def refresh_tabs(self):
        """Keep the jobs shown in the tabs up to date (e.g. a running job that has just finished)."""
        for i in range(self.logtabs.count()):
            tid = self.logtabs.tabData(i); d = self.tabdata[tid]; key = d["info"].get("key")
            p = None
            for t in (self.run_l, self.run_c, self.hist_l, self.hist_c):
                it = t._items.get(key)
                p = it.data(0, Qt.ItemDataRole.UserRole) if it is not None else None
                if p:
                    break
            if not p or p == d["info"]:
                continue
            if d["info"].get("running") and not p.get("running") and p["kind"] == "cluster":
                s = self.cstate.get(p["cluster"])         # it has just finished: read its log once more
                if s:
                    s.logs.pop((p["id"], "out"), None); s.logs.pop((p["id"], "err"), None)
                    self.progress_again(p)
            d["info"] = p; self.set_tab_info(i, p)
            if tid == self._cur_tab:
                self.sel = p

    def clear_selection(self):
        self.sel = None; self.set_text("", True); self.title.setText(NO_SEL); self.err_view.clear()
        self.set_stream_buttons(None); self.update_script_buttons()
