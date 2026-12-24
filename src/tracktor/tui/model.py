"""What the terminal interface shows and does, without drawing anything: the Running and History lists as lines of
text (columns lined up, colours named), the log of the chosen job, the questions to ask before an action and the
actions themselves.  The Textual and the curses interfaces both draw a Monitor, so they show and do the same."""
import signal, threading, time
from collections import deque
from dataclasses import dataclass

from ..config import S, cset, load_clusters, load_settings
from ..jobs import JobsMixin
from ..local import alive, fmt_bytes, history, local_exit_text, meminfo, read_tail, running_jobs, stop_job
from ..rows import (HIST_COLS, HIST_SHOWN, RUN_COLS, LocalUsage, cluster_counts, cluster_head, cluster_hist_rows,
                    cluster_run_rows, history_filter, local_hist_rows, sort_rows)
from ..slurm import ClusterState
from ..ssh import login_argv

TABS = {"run": "Running", "hist": "History"}
CONNECT_HINT = "press l to log in"
REPOLL_AFTER = 5          # s: a cluster is queried right after scancel and once more this much later

# Columns of each list (indices of RUN_COLS / HIST_COLS) in the order the window shows them; when the terminal is
# too narrow, the columns of DROP_FIRST go, in that order.
COLUMNS = {("run", "local"): [0, 1, 2, 3, 4, 5], ("run", "cluster"): [0, 7, 1, 4, 5, 6],
           ("hist", "local"): [0, 2, 3, 4], ("hist", "cluster"): [0, 1, 2, 3, 4]}
DROP_FIRST = {("run", "local"): [4, 2, 3], ("run", "cluster"): [4, 6, 7], ("hist", "local"): [3],
              ("hist", "cluster"): [1, 3]}
STATE_COL = {"run": 5, "hist": 4}          # the column that takes the row's colour, as in the window
JOB_WIDTH, MIN_JOB_WIDTH = 48, 16          # characters of the Job column: at most / at least
GAP = "  "                                 # between columns

# Keys that move around, in both interfaces (for the help).
NAVIGATION = [("↑ ↓ PgUp PgDn", "move"), ("Enter", "unfold a group / an array, or the actions of a job"),
              ("m", "the actions of the selected line"), ("Tab", "Running ⇄ History"),
              ("[ ]", "scroll the log up / down"), ("{ }", "the start / the end of the log (it follows the end)"),
              ("/", "search the history"), ("f", "history: all / errors only / OK only"), ("s", "sort by a column"),
              ("Ctrl+F", "find in the log (Enter / n: next · N: previous · Esc: close)"), ("q", "quit")]
# Keys of both interfaces: key -> (action, what it does).  Which ones apply depends on the selected line (actions()).
KEYS = {"o": ("out", "show the output (.out) of a cluster job"),
        "e": ("err", "show the errors (.err) of a cluster job"),
        "k": ("terminate", "terminate a local job (SIGTERM)"),
        "K": ("kill", "kill a local job (SIGKILL)"),
        "c": ("cancel", "cancel a cluster job or a whole array (scancel)"),
        "a": ("rerun", "run a finished local job again"),
        "x": ("remove", "remove from the history (logs kept); on a group: clear its history"),
        "X": ("delete", "remove from the history and delete the logs; on a group: delete its history"),
        "C": ("clear all", "clear the whole history (logs kept)"),
        "D": ("delete all", "delete the whole history and the logs"),
        "r": ("refresh", "ask the cluster now (on a cluster's line; elsewhere: every cluster)"),
        "l": ("login", "log in to the cluster (password, 2FA…) in this terminal"),
        "L": ("logout", "close the connection to the cluster")}
LABELS = {"out": "Show the output (.out)", "err": "Show the errors (.err)", "terminate": "Terminate (SIGTERM)",
          "kill": "Kill (SIGKILL)", "cancel": "Cancel (scancel)", "rerun": "Run again…",
          "remove": "Remove from the history", "delete": "Remove and delete its logs…",
          "clear": "Clear the history of this group…", "wipe": "Delete the history of this group and its logs…",
          "clear all": "Clear the whole history…", "delete all": "Delete the whole history and the logs…",
          "refresh": "Refresh now", "login": "Log in…", "logout": "Disconnect"}


@dataclass(frozen=True)
class Line:
    """A line of a list.  `text`: the columns lined up; `styles`: ((start, end, name), …) with name "red", "grey",
    "orange", "bold" or "dim"; `key`: what stays selected from one refresh to the next; `payload`: the job (a row's
    dict), {"kind": "group", "group": name} for a group header, or None for a line that cannot be selected (column
    titles, "nothing running")."""
    text: str
    key: tuple
    payload: dict = None
    styles: tuple = ()


@dataclass(frozen=True)
class Question:
    """What to ask before an action: `choices` ((key, label), …), the first one being what Enter answers; `plan`
    goes back to do() with the answer."""
    title: str
    text: str
    choices: tuple = (("y", "Yes"), ("n", "No"))
    plan: object = None


def nearest(lines, key, index):
    """Where the selection goes when a list is rebuilt: the line with the same key, or (it is gone) the selectable
    line nearest to where it was."""
    for i, l in enumerate(lines):
        if l.key == key:
            return i
    selectable = [i for i, l in enumerate(lines) if l.payload]
    return min(selectable, key=lambda i: (abs(i - index), i)) if selectable else None


def yes(answer):
    return answer in ("y", "o", "r")


def fit(text, width):
    return text if len(text) <= width else text[:max(width - 1, 0)] + "…"


class Monitor(JobsMixin):
    """The jobs and what the terminal interface does with them: refresh() every S["local_every"] seconds (it also
    starts the background queries to the clusters), lines() to draw a list, log() for the chosen job."""

    def __init__(self):
        load_settings()
        self.clusters = load_clusters()
        self.cstate = {c["name"]: ClusterState() for c in self.clusters}
        self.prev_local, self.prev_cluster = None, {}
        self.usage = LocalUsage()
        self.folded = set()               # (tab, group) folded by the user: groups start unfolded
        self.unfolded = set()             # (tab, key) of the arrays unfolded by the user: arrays start folded
        self.sort = {tab: None for tab in TABS}       # (column, descending) chosen by the user, or None
        self.search, self.shown = "", HIST_SHOWN[0]   # the History filter
        self.notices = deque(maxlen=200)              # (time, text, "ok" | "error" | "info"), newest last
        self.repolls, self.repolls_lock = [], threading.Lock()   # [(cluster name, when to ask it again)]
        self.chosen = None                # the job whose log is shown
        self.groups = {tab: [] for tab in TABS}       # tab -> [(group, header, rows)]
        self.status = ""

    # ── refreshing ──
    def refresh(self):
        """Read the local jobs, start the queries to the clusters that are due and rebuild both lists."""
        now = time.time()
        with self.repolls_lock:
            due = {name for name, t in self.repolls if t <= now}
            self.repolls = [(name, t) for name, t in self.repolls if t > now]
        for c in self.clusters:
            if c["name"] in due:
                self.poll_cluster(c, force=True)
            self.poll_cluster(c)
        jobs = running_jobs()
        self.check_finished(jobs)
        local, gpus = self.usage.rows(jobs)
        counts = [cluster_counts(s) for s in self.cstate.values()]
        n_run, n_pd = sum(n for n, _ in counts), sum(n for _, n in counts)
        mem = meminfo()
        self.status = "   ·   ".join(x for x in (
            time.strftime("%H:%M:%S"), f"RAM {fmt_bytes(mem[0])} / {fmt_bytes(mem[1])}" if mem else "", gpus,
            f"local: {len(jobs)} running", f"clusters: {n_run} running, {n_pd} queued" if self.clusters else "")
            if x)
        run = [("Local", f"Local   ·   {len(jobs)} running", local)]
        match = history_filter(self.search, self.shown)
        hist_local = local_hist_rows(history(), match)
        hist = [("Local", f"Local   ·   {len(hist_local)}", hist_local)]
        for c in self.clusters:
            s = self.cstate[c["name"]]
            n_run, n_pd = cluster_counts(s)
            run.append((c["name"], cluster_head(c, s, f"{n_run} running, {n_pd} queued", CONNECT_HINT),
                        cluster_run_rows(c, s)))
            crow = cluster_hist_rows(c, s, match)
            n = sum(len(r[4]) if len(r) > 4 else 1 for r in crow)
            hist.append((c["name"], cluster_head(c, s, f"{n} (last {cset(c, 'hist_days')} days)", CONNECT_HINT),
                         crow))
        self.groups = {"run": run, "hist": hist}
        self.follow_chosen()

    def follow_chosen(self):
        """Keep the job whose log is shown up to date (a running cluster job that has just finished: its log is
        read once more)."""
        p = self.chosen
        new = self.find(p.get("key")) if p else None
        if new is None or new == p:
            return
        if p.get("running") and not new.get("running") and new["kind"] == "cluster":
            s = self.cstate.get(new["cluster"])
            if s:
                s.logs.pop((new["id"], "out"), None); s.logs.pop((new["id"], "err"), None)
        self.chosen = new

    def find(self, key):
        """The payload of the row with this key, in either list (or None)."""
        stack = [r for tab in TABS for _, _, rows in self.groups[tab] for r in rows]
        while stack:
            r = stack.pop()
            if r[0] == key:
                return r[2]
            if len(r) > 4 and r[4]:
                stack += r[4]
        return None

    # ── the lists ──
    def lines(self, tab, width):
        """The list of a tab ("run" or "hist") as lines at most `width` characters wide."""
        out = []
        for group, head, rows in self.groups[tab]:
            folded = (tab, group) in self.folded
            text = fit(("▸ " if folded else "▾ ") + head, width)
            out.append(Line(text, ("group", tab, group), {"kind": "group", "group": group}, ((0, len(text), "bold"),)))
            if not folded:
                out += self.group_lines(tab, group, rows, width)
        return out

    def group_lines(self, tab, group, rows, width):
        kind = "local" if group == "Local" else "cluster"
        heads = RUN_COLS if tab == "run" else HIST_COLS
        if not rows:
            text = "  (nothing running)" if tab == "run" else "  (no finished jobs)"
            return [Line(text, ("note", tab, group), None, ((0, len(text), "dim"),))]
        if self.sort[tab]:
            col, desc = self.sort[tab]
            rows = sort_rows(rows, col, heads[col], desc)
        shown = []                                           # (row, first cell with its indent and fold mark)
        for r in rows:
            tasks = r[4] if len(r) > 4 and r[4] else None
            unfolded = tasks is not None and (tab, r[0]) in self.unfolded
            shown.append((r, "  " + ("" if tasks is None else "▾ " if unfolded else "▸ ") + r[1][0]))
            if unfolded:
                shown += [(t, "      " + t[1][0]) for t in tasks]
        cols = [k for k in COLUMNS[(tab, kind)] if not (kind == "cluster" and k == 4 and not S["show_gpus"])]
        titles = {k: heads[k] + ("" if not self.sort[tab] or self.sort[tab][0] != k else
                                 " ▼" if self.sort[tab][1] else " ▲") for k in cols}

        def cell(r, first, k):
            return first if k == 0 else r[1][k]
        widths = {k: max([len(titles[k]) + (2 if k == 0 else 0)] + [len(cell(r, f, k)) for r, f in shown])
                  for k in cols}
        widths[0] = min(widths[0], JOB_WIDTH + 2)
        for k in DROP_FIRST[(tab, kind)]:
            if sum(widths.values()) + len(GAP) * (len(widths) - 1) <= width:
                break
            widths.pop(k, None)
        cols = [k for k in cols if k in widths]
        rest = sum(widths[k] for k in cols if k) + len(GAP) * (len(cols) - 1)
        widths[0] = max(min(widths[0], width - rest), MIN_JOB_WIDTH)

        def join(texts):
            return GAP.join(fit(t, widths[k]).ljust(widths[k]) for k, t in zip(cols, texts)).rstrip()
        text = join(["  " + titles[0]] + [titles[k] for k in cols[1:]])
        out = [Line(fit(text, width), ("titles", tab, group), None, ((0, min(len(text), width), "dim"),))]
        for r, first in shown:
            text = fit(join([cell(r, first, k) for k in cols]), width)
            styles = ()
            if r[3] and STATE_COL[tab] in cols:
                start = sum(widths[k] + len(GAP) for k in cols[:cols.index(STATE_COL[tab])])
                if start < len(text):
                    styles = ((start, min(start + widths[STATE_COL[tab]], len(text)), r[3]),)
            out.append(Line(text, r[0], r[2], styles))
        return out

    def toggle(self, tab, line):
        """Fold / unfold a group header or a job array.  -> whether the line was one."""
        p = line.payload or {}
        if p.get("kind") == "group":
            self.folded ^= {(tab, p["group"])}
            return True
        if p.get("kind") == "array":
            self.unfolded ^= {(tab, line.key)}
            return True
        return False

    def sort_by(self, tab, col):
        """Sort a list by a column: ascending, then descending, then back to the usual order (as the window)."""
        cur = self.sort[tab]
        self.sort[tab] = (col, False) if not cur or cur[0] != col else (col, True) if not cur[1] else None

    def next_shown(self):
        """The History drop-down: All -> Errors only -> OK only -> All."""
        self.shown = HIST_SHOWN[(HIST_SHOWN.index(self.shown) + 1) % len(HIST_SHOWN)]

    # ── the log of the chosen job ──
    def log(self, p, stream="out"):
        """-> (title lines, text) of the log of job p: the end of its file, the .out or the .err (stream) of a
        cluster job.  Cluster logs are read in the background: until they arrive, a line says so."""
        if p["kind"] == "local":
            return [f"{p['label']}  —  {p['log']}", p.get("cmd", "")], read_tail(p["log"])
        if p["kind"] == "array":
            return ([f"{p['label']}  —  {p['cluster']}  ·  array {p['id']}", p.get("cmd", "")],
                    f"Array {p['id']} ({len(p.get('ids', []))} tasks in this list).\n"
                    "Unfold it (Enter) and choose a task to see its log.")
        s = self.cstate.get(p["cluster"])
        paths = s.log_paths.get(p["id"]) if s else None
        same = bool(paths) and paths["out"] == paths["err"]
        stream = "out" if same else stream
        self.fetch_cluster_log(p["cluster"], p["id"], p.get("running", False), stream)
        got = s.logs.get((p["id"], stream)) if s else None
        where = f"{p['cluster']}  ·  job {p['id']}" + (f"  ·  {paths[stream]}" if paths else "")
        title = [f"{p['label']}  —  {where}", p.get("cmd", "")]
        if not p.get("running"):
            self.fetch_eff(p["cluster"], p["id"])
            if s and s.eff.get(p["id"]):
                title.append(s.eff[p["id"]])
        title.append("output and errors go to the same file" if same else
                     ("[.out]  .err" if stream == "out" else " .out  [.err]") + "    (o / e to switch)")
        return title, got[0] if got else "(reading the log from the cluster…)"

    # ── actions ──
    def actions(self, tab, p):
        """The actions that apply to the selected line: [(key, action)], in the order of a menu."""
        if not p:
            return []
        out = []
        if p["kind"] == "group":
            c = self.cluster(p["group"])
            if c:
                s = self.cstate.get(c["name"])
                out += [("r", "refresh"), ("L", "logout") if s and s.ok else ("l", "login")]
            if tab == "hist":
                out += [("x", "clear"), ("X", "wipe"), ("C", "clear all"), ("D", "delete all")]
            return out
        if p["kind"] == "cluster":
            out += [("o", "out"), ("e", "err")]
        if tab == "run":
            out += {"local": [("k", "terminate"), ("K", "kill")]}.get(p["kind"], [("c", "cancel")])
        else:
            out += ([("a", "rerun")] if p["kind"] == "local" else []) + [("x", "remove"), ("X", "delete")]
        if p["kind"] != "local":
            out += [("r", "refresh"), ("l", "login")]
        return out + ([("C", "clear all"), ("D", "delete all")] if tab == "hist" else [])

    def action_for_key(self, tab, p, key):
        """The action a key does on the selected line, or None."""
        return next((a for k, a in self.actions(tab, p) if k == key), None)

    def question(self, action, p):
        """What to ask before doing `action` on p, or None if it is done without asking."""
        if action in ("terminate", "kill"):
            verb = "Terminate" if action == "terminate" else "Kill"
            return Question(verb, f"{verb} «{p['label']}»?\n\n{p.get('cmd', '')}")
        if action == "cancel":
            what = f"the whole array {p['id']}" if p["kind"] == "array" else f"«{p['label']}» (job {p['id']})"
            return Question("Cancel", f"Cancel {what} on {p['cluster']}?")
        if action == "rerun":
            try:
                plan = self.relaunch_plan(p)
            except FileNotFoundError as e:
                return Question("Run again", str(e), (("n", "OK"),))
            choices = ((("o", "Run, overwriting that log"), ("r", "Run with a new temporary log")) if
                       plan["can_keep_log"] else (("r", "Run"),)) + (("n", "Cancel"),)
            return Question("Run again", plan["text"], choices, plan)
        if action == "delete":
            what = f"all {len(p['ids'])} tasks of the array" if p["kind"] == "array" else f"«{p['label']}»"
            where = "its temporary log" if p["kind"] == "local" else "the .out/.err on the cluster"
            return Question("Delete", f"Remove {what} from the history and delete {where}?  (Logs saved with -l "
                                      f"are never deleted.)")
        if action in ("clear", "wipe", "clear all", "delete all"):
            only = p.get("group") if action in ("clear", "wipe") else None
            plan = self.history_to_clear(action in ("wipe", "delete all"), only)
            return Question(plan["title"], plan["text"], plan=plan)
        return None

    def do(self, action, p, question=None, answer="y"):
        """Do `action` on p (after asking `question`, if there was one, and getting `answer`).  Not for "login",
        which the interface runs itself in the terminal (login_argv)."""
        if question is not None and not yes(answer):
            return
        if action in ("terminate", "kill"):
            self.stop(p, signal.SIGTERM if action == "terminate" else signal.SIGKILL)
        elif action == "cancel":
            self.cancel(p)
        elif action == "rerun":
            self.relaunch_now(question.plan, keep_log=answer == "o")
            self.notice(f"{p['label']}: started again as «{question.plan['label']}»", "info")
            self.refresh()
        elif action in ("remove", "delete"):
            self.remove_from_history(p, action == "delete")
        elif action in ("clear", "wipe", "clear all", "delete all"):
            self.clear_history_now(question.plan)
        elif action == "refresh":
            c = self.cluster(p.get("cluster") or p.get("group") or "")
            for c in [c] if c else self.clusters:
                self.poll_cluster(c, force=True)
        elif action == "logout":
            c = self.cluster(p.get("cluster") or p.get("group"))
            if c:
                self.disconnect_cluster(c)

    def login_argv(self, p):
        """-> (cluster, ssh command) to log in to the cluster of the selected line, or (None, None)."""
        c = self.cluster((p or {}).get("cluster") or (p or {}).get("group") or "")
        return (c, login_argv(c)) if c else (None, None)

    def logged_in(self, c):
        """After login_argv() has run: ask the cluster now."""
        self.poll_cluster(c, force=True)

    def stop(self, p, sig):
        if not alive(p["pid"]):
            self.notice(f"{p['label']} had already finished", "info")
        else:
            try:
                stop_job(p["pid"], sig)
                self.notice(f"{p['label']}: {'SIGTERM' if sig == signal.SIGTERM else 'SIGKILL'} sent", "info")
            except PermissionError:
                self.notice(f"{p['label']}: not allowed to send a signal to that process (or it is not a job "
                            f"started with track)", "error")
        self.refresh()

    def cancel(self, p):
        """scancel in the background; the job leaves Running at once and the cluster is asked again."""
        c = self.cluster(p["cluster"])
        if not c:
            return

        def run():
            ok, out, err = self.scancel_job(c, p)
            if ok and not out.strip():
                self.drop_cancelled(c, p)
                self.notice(f"{p['label']} ({c['name']} {p['id']}): cancelled", "info")
            else:
                self.notice(f"scancel: {out.strip() or err}", "error")
            now = time.time()
            with self.repolls_lock:                   # asked again at the next refresh, and a bit later
                self.repolls += [(c["name"], now), (c["name"], now + REPOLL_AFTER)]
        threading.Thread(target=run, daemon=True).start()

    # ── what happened (JobsMixin hooks) ──
    def notice(self, text, level="info"):
        self.notices.append((time.time(), text, level))

    def local_finished(self, j, r):
        ex = r.get("exit") if r else None
        self.notice(f"{j['label']}: {local_exit_text(ex) if ex is not None else 'finished'}",
                    "ok" if ex in (0, None) else "error")

    def cluster_started(self, c, started):
        if len(started) <= 3:
            for r in started:
                self.notice(f"{r['name']} ({c['name']} {r['id']}): started", "info")
        else:
            self.notice(f"{c['name']}: {len(started)} jobs started", "info")

    def cluster_finished(self, c, jid, r, h, txt):
        self.notice(f"{r['name']} ({c['name']} {jid}): {txt}", "ok" if txt in ("ok", "finished") else "error")

    def logs_deleted(self, c, text):
        self.notice(f"{c['name']}: {text}", "info")

    def close_log_tabs(self, pred):
        if self.chosen and pred(self.chosen):
            self.chosen = None
