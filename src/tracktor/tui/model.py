"""What the terminal interface shows and does, without drawing anything: the Running and History lists as lines of
text (columns lined up, colours named), the log and the progress of the selected job, how the panes share the
terminal, the questions to ask before an action and the actions themselves.  The Textual and the
curses interfaces both draw a Monitor, so they show and do the same."""
import re, signal, threading, time
from collections import deque
from dataclasses import dataclass

from ..config import S, cset, load_clusters, load_settings
from ..jobs import JobsMixin
from ..local import alive, fmt_bytes, history, local_exit_text, meminfo, read_tail, running_jobs, stop_job
from ..progress import LogProgress
from ..rows import (HIST_COLS, HIST_SHOWN, RUN_COLS, LocalUsage, cluster_counts, cluster_head, cluster_hist_rows,
                    cluster_run_rows, history_filter, local_hist_rows, sort_rows)
from ..slurm import ClusterState
from ..ssh import close_all_masters, login_argv
from . import settings
from .keys import Keymap, key_label
from .lang import set_language, tr
from .plot import ZOOMS, box, progress_lines
from .prefs import load_prefs, save_prefs

TABS = {"run": "Running", "hist": "History"}
PANES = {"jobs": "Jobs", "log": "Log", "progress": "Progress"}
REPOLL_AFTER = 5          # s: a cluster is queried right after scancel and once more this much later
NORMAL = (80, 24)         # a terminal at least this big (characters, lines) draws its panes in boxes

# Columns of each list (indices of RUN_COLS / HIST_COLS) in the order the window shows them; when the terminal is
# too narrow, the columns of DROP_FIRST go, in that order.
COLUMNS = {("run", "local"): [0, 1, 2, 3, 4, 5], ("run", "cluster"): [0, 7, 1, 4, 5, 6],
           ("hist", "local"): [0, 2, 3, 4], ("hist", "cluster"): [0, 1, 2, 3, 4]}
DROP_FIRST = {("run", "local"): [4, 2, 3], ("run", "cluster"): [4, 6, 7], ("hist", "local"): [3],
              ("hist", "cluster"): [1, 3]}
STATE_COL = {"run": 5, "hist": 4}          # the column that takes the row's colour, as in the window
JOB_WIDTH, MIN_JOB_WIDTH = 48, 16          # characters of the Job column: at most / at least
GAP = "  "                                 # between columns

# The actions on a line, as their menu says them; the command (keys.COMMANDS) whose key does each one
LABELS = {"out": "Show the output (.out)", "err": "Show the errors (.err)", "terminate": "Terminate (SIGTERM)",
          "kill": "Kill (SIGKILL)", "cancel": "Cancel (scancel)", "rerun": "Run again…",
          "remove": "Remove from the history", "delete": "Remove and delete its logs…",
          "clear": "Clear the history of this group…", "wipe": "Delete the history of this group and its logs…",
          "clear all": "Clear the whole history…", "delete all": "Delete the whole history and the logs…",
          "refresh": "Refresh now", "login": "Log in…", "logout": "Disconnect"}
COMMAND_OF = {"clear": "remove", "wipe": "delete", "clear all": "clear_all", "delete all": "delete_all"}
NO_PROGRESS = ("No progress in its log (yet): lines with the step number and its values, like  "
               "step 250  loss=0.52 acc=0.81  or the progress bar of NetKet")


@dataclass(frozen=True)
class Line:
    """A line of a list.  `text`: the columns lined up; `styles`: ((start, end, name), …) with name "red", "grey",
    "orange", "bold", "dim", "head" (column titles) or "plot", "plot2", "plot3" (the charts' colours); `key`: what
    stays selected from one refresh to the next; `payload`: the job
    (a row's dict), {"kind": "group", "group": name} for a group header, or None for a line that cannot be selected
    (column titles, "nothing running")."""
    text: str
    key: tuple
    payload: dict = None
    styles: tuple = ()


@dataclass(frozen=True)
class Question:
    """What to ask before an action: `choices` ((key, label), …), the first one being what Enter answers, `cancel` the
    answer of Esc (by default the last one); `plan` goes back to do() with the answer."""
    title: str
    text: str
    choices: tuple = (("y", "Yes"), ("n", "No"))
    plan: object = None
    cancel: str = None

    def escape_answer(self):
        return self.cancel if self.cancel is not None else self.choices[-1][0]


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


def wrap(text, width):
    """A text cut into lines of at most `width` characters (at spaces when it can), keeping its own line breaks."""
    out = []
    for para in text.split("\n"):
        line = ""
        for word in re.split(r"(?<= )", para):
            while len(word) > width:
                if line:
                    out.append(line.rstrip()); line = ""
                out.append(word[:width]); word = word[width:]
            if len(line) + len(word.rstrip()) > width:
                out.append(line.rstrip()); line = ""
            line += word
        out.append(line.rstrip())
    return out


def layout(width, height):
    """How the panes share a terminal width × height: "three" (the list over the log, the progress at the right),
    "side" (the list | the log or the progress), "stacked" (the list over the log or the progress) or "single" (one
    pane at a time)."""
    if width >= 140 and height >= 30:
        return "three"
    if width >= 100 and width >= 4 * height:
        return "side"
    if height >= 22:
        return "stacked"
    return "side" if width >= 100 else "single"


def normal_size(width, height):
    """Whether a terminal is big enough for the panes and the charts in boxes with their titles in the border (as
    system monitors draw them); a smaller one (a phone) keeps every line for the jobs."""
    return width >= NORMAL[0] and height >= NORMAL[1]


def panes_shown(mode, focus, second="log"):
    """The panes on the screen: all three; the list and `second` (the log or the progress, whichever was gone to
    last: going back to the list keeps it, so that moving or clicking in the list shows each job's log or charts);
    or only the one with the focus."""
    if mode == "three":
        return ["jobs", "log", "progress"]
    if mode == "single":
        return [focus]
    return ["jobs", focus if focus != "jobs" else second]


def next_job(lines, index, step):
    """The line of the job before (step -1) or after (+1) line `index`, skipping groups and arrays; None at an end."""
    i = (index if index is not None else -1 if step > 0 else len(lines)) + step
    while 0 <= i < len(lines):
        if (lines[i].payload or {}).get("kind") in ("local", "cluster"):
            return i
        i += step
    return None


def job_position(lines, key):
    """Where the job with this key is among the jobs of a list: "3/12" (or "")."""
    keys = [l.key for l in lines if (l.payload or {}).get("kind") in ("local", "cluster")]
    return f"{keys.index(key) + 1}/{len(keys)}" if key in keys else ""


class Monitor(JobsMixin):
    """The jobs and what the terminal interface does with them: refresh() every S["local_every"] seconds (it also
    starts the background queries to the clusters), lines() to draw a list, log() for the chosen job (the one
    selected), progress_view() for its charts."""

    def __init__(self):
        load_settings()
        self.prefs = load_prefs()
        set_language(self.prefs["language"])
        self.keymap = Keymap(self.prefs["keys"])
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
        self.chosen = None                # the selected job: its log and its progress are shown
        self.zoom, self.chart = 0, 0      # the part of the epochs shown (plot.ZOOMS); which charts, when not all fit
        self.charts_shown = 0             # how many charts the progress pane holds now
        self.full = False                 # drawing the progress in full screen (where Tab shows another chart)
        self.local_progress = {}          # log path -> LogProgress
        self.groups = {tab: [] for tab in TABS}       # tab -> [(group, header, rows)]
        self.status = ""

    def key(self, command):
        """The key of a command, as shown."""
        return key_label(self.keymap.key(command))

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
            tr("local: {n} running", n=len(jobs)),
            tr("clusters: {run} running, {queued} queued", run=n_run, queued=n_pd) if self.clusters else "") if x)
        run = [("Local", f"{tr('Local')}   ·   {tr('{n} running', n=len(jobs))}", local)]
        match = history_filter(self.search, self.shown)
        hist_local = local_hist_rows(history(), match)
        hist = [("Local", f"{tr('Local')}   ·   {len(hist_local)}", hist_local)]
        hint = tr("press {key} to log in", key=self.key("login"))
        for c in self.clusters:
            s = self.cstate[c["name"]]
            n_run, n_pd = cluster_counts(s)
            run.append((c["name"], cluster_head(c, s, tr("{run} running, {queued} queued", run=n_run, queued=n_pd),
                                                hint, tr), cluster_run_rows(c, s)))
            crow = cluster_hist_rows(c, s, match)
            n = sum(len(r[4]) if len(r) > 4 else 1 for r in crow)
            hist.append((c["name"], cluster_head(c, s, tr("{n} (last {days} days)", n=n, days=cset(c, "hist_days")),
                                                 hint, tr), crow))
        self.groups = {"run": run, "hist": hist}
        self.follow_chosen()

    def follow_chosen(self):
        """Keep the jobs whose log and progress are shown up to date (a running cluster job that has just finished:
        its log and its progress are read once more)."""
        p = self.chosen
        new = self.find(p.get("key")) if p else None
        if new is None or new == p:
            return
        if p.get("running") and not new.get("running") and new["kind"] == "cluster":
            s = self.cstate.get(new["cluster"])
            if s:
                s.logs.pop((new["id"], "out"), None); s.logs.pop((new["id"], "err"), None)
                got = s.progress.get(new["id"])
                if got:
                    got.t = 0.0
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
            text = "  " + (tr("(nothing running)") if tab == "run" else tr("(no finished jobs)"))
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
        titles = {k: tr(heads[k]) + ("" if not self.sort[tab] or self.sort[tab][0] != k else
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
        out = [Line(fit(text, width), ("titles", tab, group), None, ((0, min(len(text), width), "head"),))]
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

    def sort_choices(self, tab):
        """[(answer, label)] of the Sort menu of a tab."""
        heads = RUN_COLS if tab == "run" else HIST_COLS
        return [(str(i), tr(h)) for i, h in enumerate(heads)] + [("usual", tr("The usual order"))]

    def sorted_by(self, tab, answer):
        """The answer of the Sort menu."""
        if answer == "usual":
            self.sort[tab] = None
        elif answer is not None:
            self.sort_by(tab, int(answer))

    def next_shown(self):
        """The History drop-down: All -> Errors only -> OK only -> All."""
        self.shown = HIST_SHOWN[(HIST_SHOWN.index(self.shown) + 1) % len(HIST_SHOWN)]

    def tab_title(self, tab):
        """A tab's name, History with its filter."""
        filters = ([tr(self.shown)] if self.shown != HIST_SHOWN[0] else []) + (
            [f"«{self.search}»"] if self.search else [])
        return tr(TABS[tab]) + (f"  ({', '.join(filters)})" if tab == "hist" and filters else "")

    # ── the log of the chosen job ──
    def where(self, p):
        """Which job p is: its label and where it runs."""
        if p["kind"] == "local":
            return f"{p['label']}  —  {p['log']}"
        what = tr("array {id}", id=p["id"]) if p["kind"] == "array" else tr("job {id}", id=p["id"])
        return f"{p['label']}  —  {p['cluster']}  ·  {what}"

    def log(self, p, stream="out"):
        """-> (title lines, text) of the log of job p: the end of its file, the .out or the .err (stream) of a
        cluster job.  Cluster logs are read in the background: until they arrive, a line says so."""
        if p["kind"] == "local":
            return [self.where(p), p.get("cmd", "")], read_tail(p["log"])
        if p["kind"] == "array":
            return ([self.where(p), p.get("cmd", "")],
                    tr("Array {id} ({n} tasks in this list).\nUnfold it (Enter) and choose a task to see its log.",
                       id=p["id"], n=len(p.get("ids", []))))
        s = self.cstate.get(p["cluster"])
        paths = s.log_paths.get(p["id"]) if s else None
        same = bool(paths) and paths["out"] == paths["err"]
        stream = "out" if same else stream
        self.fetch_cluster_log(p["cluster"], p["id"], p.get("running", False), stream)
        got = s.logs.get((p["id"], stream)) if s else None
        title = [self.where(p) + (f"  ·  {paths[stream]}" if paths else ""), p.get("cmd", "")]
        if not p.get("running"):
            self.fetch_eff(p["cluster"], p["id"])
            if s and s.eff.get(p["id"]):
                title.append(s.eff[p["id"]])
        switch = tr("({out} / {err} to switch)", out=self.key("out"), err=self.key("err"))
        title.append(tr("output and errors go to the same file") if same else
                     ("[.out]  .err" if stream == "out" else " .out  [.err]") + "    " + switch)
        return title, got[0] if got else tr("(reading the log from the cluster…)")

    # ── the progress of the selected job ──
    def progress(self, p):
        """-> (Progress or None, what to say instead) of job p, read from its log: a local log a bit more at each
        call, a cluster's in the background (only what is new)."""
        if p["kind"] == "array":
            return None, tr("An array: unfold it (Enter) and open one of its tasks.")
        if p["kind"] == "local":
            reader = self.local_progress.get(p["log"])
            if reader is None:
                reader = self.local_progress[p["log"]] = LogProgress(p["log"])
            got = reader.read()
            got.first = tuple(self.prefs["charts"])
            if reader.error:
                return None, tr("(cannot read the log: {error})", error=reader.error)
            if got.epochs:
                return got, ""
            return None, tr(NO_PROGRESS) if reader.done() else tr("(reading the log…)")
        s = self.cstate.get(p["cluster"])
        if s is None:
            return None, ""
        if not s.log_paths.get(p["id"]):
            self.fetch_cluster_log(p["cluster"], p["id"], p.get("running", False), "out")   # finds its logs
            if not s.log_paths.get(p["id"]):                  # not yet (or they are not there: it says why)
                got = s.logs.get((p["id"], "out"))
                return None, got[0] if got else tr("(reading the log from the cluster…)")
        self.fetch_cluster_progress(p["cluster"], p["id"], p.get("running", False))
        remote = s.progress.get(p["id"])
        if remote is None or (not remote.t and not remote.progress().epochs):
            return None, tr("(reading the log from the cluster…)")
        got = remote.progress(self.prefs["charts"])
        if got.epochs:
            return got, ""
        return None, remote.error or tr(NO_PROGRESS)

    def progress_view(self, width, height, boxed=False, full=False, position=""):
        """The progress pane width × height: the charts of the selected job, in boxes if `boxed` (or why there are
        none), as Lines.  full: the pane takes the whole screen, its last line says which keys work there.  position:
        where the job is in its list ("3/12"), after its name."""
        if full:
            hint = tr("↑ ↓ ← →: another job · {pane}: another chart · {zoom}: zoom · Esc: back", pane=self.key("pane"),
                      zoom=self.key("zoom"))
            self.full = True
            try:
                lines = self.progress_view(width, height - 1, boxed, position=position)
            finally:
                self.full = False
            return lines + [Line(fit(hint, width), ("progress", "hint"), None, ((0, min(len(hint), width), "dim"),))]
        p = self.chosen
        if not p:
            text = tr("Choose a job to see its progress here: the values it prints at each step (loss, energy…).")
            return [Line(t, ("progress", i), None, ((0, len(t), "dim"),)) for i, t in enumerate(wrap(text, width))]
        title = self.where(p) + (f"  ·  {position}" if position else "")
        got, message = self.progress(p)
        if got is None:
            if boxed and width >= 20 and height >= 4:
                lines = box(width, height, [(t, ()) for t in wrap(message, width - 4)], title)
            else:
                lines = [(fit(title, width), ((0, min(len(title), width), "bold"),))] + [
                    (t, ()) for t in wrap(message, width)]
        else:
            lines, self.charts_shown = progress_lines(got, width, height, self.zoom, self.chart, self.key("zoom"),
                                                      title, boxed, self.key("pane" if self.full else "chart"))
        return [Line(t, ("progress", i), None, styles) for i, (t, styles) in enumerate(lines)]

    def hints(self, pane, full=False):
        """The keys at the bottom of the screen for the pane with the focus: [(key, what, action)], action being a
        command of keys.COMMANDS, or "escape", "open", "left", "right" (a click on it does the same; in the charts
        "left" / "right" are the previous / next job)."""
        k = self.key
        if full:
            return [("Esc", tr("back"), "escape"), ("◀", "", "left"), ("▶", tr("another job"), "right"),
                    (k("pane"), tr("another chart"), "chart"), (k("zoom"), tr("zoom"), "zoom")]
        out = [("Esc", tr("menu"), "escape"), (k("pane"), tr("pane"), "pane")]
        if pane == "jobs":
            out += [("Enter", tr("charts"), "open"), (k("menu"), tr("actions"), "menu"), ("◀", "", "left"),
                    ("▶", tr("log"), "right"), (k("history"), tr("History"), "history")]
        elif pane == "log":
            out += [("◀", "", "left"), ("▶", tr("sideways"), "right"), (k("wrap"), tr("wrap"), "wrap"),
                    (k("find"), tr("find"), "find")]
        else:
            out += [("◀", "", "left"), ("▶", tr("another job"), "right"), (k("full"), tr("full screen"), "full"),
                    (k("chart"), tr("another chart"), "chart"), (k("zoom"), tr("zoom"), "zoom")]
        return out + [(k("help"), tr("keys"), "help")]

    def next_zoom(self):
        self.zoom = (self.zoom + 1) % len(ZOOMS)

    def next_chart(self, step):
        self.chart += step                # progress_lines() goes round: how many there are depends on the job

    # ── actions ──
    def actions(self, tab, p):
        """The actions that apply to the selected line: [(command, action)], in the order of a menu (the command is
        the one whose key does the action: keys.COMMANDS)."""
        if not p:
            return []
        out = []
        if p["kind"] == "group":
            c = self.cluster(p["group"])
            if c:
                s = self.cstate.get(c["name"])
                out += ["refresh", "logout" if s and s.ok else "login"]
            if tab == "hist":
                out += ["clear", "wipe", "clear all", "delete all"]
            return [(COMMAND_OF.get(a, a), a) for a in out]
        if p["kind"] == "cluster":
            out += ["out", "err"]
        if tab == "run":
            out += ["terminate", "kill"] if p["kind"] == "local" else ["cancel"]
        else:
            out += (["rerun"] if p["kind"] == "local" else []) + ["remove", "delete"]
        if p["kind"] != "local":
            out += ["refresh", "login"]
        out += ["clear all", "delete all"] if tab == "hist" else []
        return [(COMMAND_OF.get(a, a), a) for a in out]

    def action_for(self, tab, p, command):
        """The action a command does on the selected line, or None."""
        return next((a for c, a in self.actions(tab, p) if c == command), None)

    def menu(self, tab, p):
        """The actions menu of a line: [(key, label)] and the action of each key."""
        actions = self.actions(tab, p)
        keys = {self.keymap.key(c): a for c, a in actions}
        return [(self.keymap.key(c), tr(LABELS[a])) for c, a in actions], keys

    def question(self, action, p):
        """What to ask before doing `action` on p, or None if it is done without asking."""
        yes_no = (("y", tr("Yes")), ("n", tr("No")))
        if action in ("terminate", "kill"):
            verb = tr("Terminate") if action == "terminate" else tr("Kill")
            text = (tr("Terminate «{label}»?") if action == "terminate" else tr("Kill «{label}»?")).format(
                label=p["label"])
            return Question(verb, f"{text}\n\n{p.get('cmd', '')}", yes_no)
        if action == "cancel":
            what = (tr("the whole array {id}", id=p["id"]) if p["kind"] == "array" else
                    tr("«{label}» (job {id})", label=p["label"], id=p["id"]))
            return Question(tr("Cancel"), tr("Cancel {what} on {cluster}?", what=what, cluster=p["cluster"]), yes_no)
        if action == "rerun":
            try:
                plan = self.relaunch_plan(p)
            except FileNotFoundError as e:
                return Question(tr("Run again"), tr(str(e)), (("n", "OK"),))
            choices = ((("o", tr("Run, overwriting that log")), ("r", tr("Run with a new temporary log"))) if
                       plan["can_keep_log"] else (("r", tr("Run")),)) + (("n", tr("Cancel")),)
            return Question(tr("Run again"), self.relaunch_text(p, plan), choices, plan)
        if action == "delete":
            what = (tr("all {n} tasks of the array", n=len(p["ids"])) if p["kind"] == "array" else
                    f"«{p['label']}»")
            where = tr("its temporary log") if p["kind"] == "local" else tr("the .out/.err on the cluster")
            return Question(tr("Delete"), tr("Remove {what} from the history and delete {where}?  (Logs saved with -l "
                                             "are never deleted.)", what=what, where=where), yes_no)
        if action in ("clear", "wipe", "clear all", "delete all"):
            only = p.get("group") if action in ("clear", "wipe") else None
            plan = self.history_to_clear(action in ("wipe", "delete all"), only)
            return Question(*self.clear_text(plan, only), yes_no, plan)
        return None

    def clear_text(self, plan, only):
        """(title, text) of the question before clearing / deleting the history (jobs.history_to_clear's plan)."""
        where = "" if only is None else " " + tr("of {group}", group=tr(only) if only == "Local" else only)
        if not plan["delete"]:
            return (tr("Clear history") + where,
                    tr("Remove all finished jobs{where} from the history?\n\nNothing is deleted: their logs stay where "
                       "they are (use «Delete history» to also delete them).", where=where))
        text = tr("Remove all finished jobs{where} from the history AND delete their logs?", where=where) + "\n\n"
        if plan["local"]:
            text += (tr("Local: {n} temporary log(s) will be deleted (jobs launched without -l).  Logs saved with -l "
                        "and those of running jobs are not touched.", n=len(plan["tmp"])) if plan["tmp"] else
                     tr("Local: there are no temporary logs to delete.")) + "\n"
        if plan["clusters"]:
            n = sum(len(v) for v in plan["visible"].values())
            each = ", ".join(f"{k}: {len(v)}" for k, v in plan["visible"].items())
            text += "\n" + tr("Clusters: the .out/.err of {n} finished job(s) will be deleted ({each}); only files "
                              "whose name contains the job number.", n=n, each=each) + "\n"
        return tr("Delete history") + where, text + "\n" + tr("This cannot be undone.")

    def relaunch_text(self, p, plan):
        """The question before running a local job again (jobs.relaunch_plan's plan)."""
        text = tr("Run «{label}» again?", label=p.get("label", "job")) + "\n\n" + tr(
            "Command (exactly as it will be run):") + f"\n{plan['command']}\n\n" + tr("Folder:") + f"  {plan['cwd']}"
        if plan["label"] != p.get("label", "job"):
            text += "\n" + tr("Label:  {label}  (one with the same name is already running)", label=plan["label"])
        if not p.get("argv"):
            text += "\n\n" + tr("This is an old job: the command is run again as it was saved (check it if it had "
                                "arguments with spaces or quotes).")
        if plan["can_keep_log"]:
            text += "\n\n" + tr("Its log was permanent: {log}", log=plan["log"])
        return text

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
            self.notice(tr("{label}: started again as «{new}»", label=p["label"], new=question.plan["label"]), "info")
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
            self.notice(tr("{label} had already finished", label=p["label"]), "info")
        else:
            try:
                stop_job(p["pid"], sig)
                self.notice(tr("{label}: {signal} sent", label=p["label"],
                               signal="SIGTERM" if sig == signal.SIGTERM else "SIGKILL"), "info")
            except PermissionError:
                self.notice(tr("{label}: not allowed to send a signal to that process (or it is not a job started "
                               "with track)", label=p["label"]), "error")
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
                self.notice(tr("{label} ({cluster} {id}): cancelled", label=p["label"], cluster=c["name"],
                               id=p["id"]), "info")
            else:
                self.notice(f"scancel: {out.strip() or err}", "error")
            now = time.time()
            with self.repolls_lock:                   # asked again at the next refresh, and a bit later
                self.repolls += [(c["name"], now), (c["name"], now + REPOLL_AFTER)]
        threading.Thread(target=run, daemon=True).start()

    # ── settings, keys, the welcome box ──
    def setting_changed(self, row):
        """After Settings changed a row: what depends on it, now."""
        if row.kind == "language":
            set_language(self.prefs["language"])
        if row.key == "tail_kb" or row.kind == "defaults":
            for s in self.cstate.values():
                s.logs.clear()
        if row.key == "hist_days" or row.kind == "defaults":
            for c in self.clusters:
                if row.kind == "defaults" or c["name"] == row.cluster:
                    self.poll_cluster(c, force=True)
        self.refresh()

    def change_setting(self, row, value):
        settings.save(row, value, self.clusters, self.prefs)
        self.setting_changed(row)

    def restore_defaults(self):
        settings.restore_defaults(self.clusters)
        self.setting_changed(settings.Row("defaults"))

    def save_keys(self):
        """Keep the keys changed in Controls."""
        self.prefs["keys"] = dict(self.keymap.custom)
        save_prefs(self.prefs)

    def welcome(self):
        """The welcome box: (title, text): what Tracktor is and the keys to start with."""
        k = self.key
        keys = [("↑ ↓", tr("move through the jobs (the log of each one is shown)")),
                ("Enter", tr("its charts (loss, energy… per step); again: full screen, where the arrows go "
                             "from job to job")),
                (k("pane"), tr("next pane (jobs → log → progress)")),
                ("← →", tr("the log sideways ({key}: Running ⇄ History)", key=k("history"))),
                (k("menu"), tr("what to do with the selected job (cancel, kill, run again…)")),
                ("Esc", tr("the menu (settings, controls, language, quit)")),
                (k("help"), tr("all the keys"))]
        text = "\n".join([tr("Your jobs, local and on the clusters: their logs, their progress and what to do with "
                             "them."), ""] + [f"• {key}: {what}" for key, what in keys] +
                          ["", tr("The mouse works too, and on a phone (Termux) a tap selects a job (its log and "
                                  "its charts) and a swipe scrolls.")])
        return tr("Welcome to Tracktor"), text

    def welcome_shown(self, again):
        """After the welcome box: whether to show it at the next start."""
        if self.prefs["welcome"] != again:
            self.prefs["welcome"] = again
            save_prefs(self.prefs)

    def quit(self):
        """On quitting, with «close the cluster connections» on: close them (as the window does)."""
        if S["close_on_exit"]:
            close_all_masters()

    # ── what happened (JobsMixin hooks) ──
    def notice(self, text, level="info"):
        self.notices.append((time.time(), text, level))

    def local_finished(self, j, r):
        ex = r.get("exit") if r else None
        how = tr("finished") if ex is None else tr("error {code}", code=ex) if local_exit_text(ex).startswith(
            "error") else tr(local_exit_text(ex))
        self.notice(f"{j['label']}: {how}", "ok" if ex in (0, None) else "error")

    def cluster_started(self, c, started):
        if len(started) <= 3:
            for r in started:
                self.notice(tr("{name} ({cluster} {id}): started", name=r["name"], cluster=c["name"], id=r["id"]),
                            "info")
        else:
            self.notice(tr("{cluster}: {n} jobs started", cluster=c["name"], n=len(started)), "info")

    def cluster_finished(self, c, jid, r, h, txt):
        how = tr("error {code}", code=txt[6:]) if txt.startswith("error ") else tr(txt)
        self.notice(f"{r['name']} ({c['name']} {jid}): {how}", "ok" if txt in ("ok", "finished") else "error")

    def logs_deleted(self, c, text):
        self.notice(f"{c['name']}: {text}", "info")

    def close_log_tabs(self, pred):
        if self.chosen and pred(self.chosen):
            self.chosen = None
