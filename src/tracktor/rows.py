"""What the Running and History lists show, without drawing it: one row per job, local or on a cluster (the tasks of
a Slurm array grouped under one row), the history filter and how each column sorts.  Never imports Qt: the window
and the terminal interface show the same rows.

A row is (key, cells, payload, colour[, children]): `key` identifies the job from one refresh to the next, `cells`
are the texts of the columns (RUN_COLS or HIST_COLS), `payload` is the job (a dict with "kind": "local", "cluster" or
"array") and `colour` is None or the name of the colour of its state column: "red" (failed), "grey" (queued),
"orange" (a duplicate local job)."""
import re, time

from .config import S, date_str
from .local import CLK, fmt_bytes, fmt_dt, gpu_info, local_exit_text, proc_table, tree_of
from .scripts import natural_key
from .slurm import SLURM_CODE, array_of, array_task_count, slurm_end_text, slurm_secs

RUN_COLS = ["Job", "Time", "RAM", "CPU", "GPU", "State", "Est. start", "Partition"]
HIST_COLS = ["Job", "Partition", "Ended", "Duration", "Result"]
HIST_SHOWN = ["All", "Errors only", "OK only"]      # the drop-down next to the history search

DUR = re.compile(r"(\d+)([dhms])")
SIZE = re.compile(r"([\d.]+) (MB|GB)$")


def sort_key(head, text):
    """Key to sort a cell of the Running / History tables by its column, or None to sort it by its text (no
    number in it: it goes last when other cells of the column have one)."""
    if head in ("Time", "Duration"):
        if ":" in text:
            return slurm_secs(text)
        parts = DUR.findall(text)
        return sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u] for n, u in parts) if parts else None
    if head in ("RAM", "GPU"):
        m = SIZE.match(text)
        return float(m[1]) * (1024 if m[2] == "GB" else 1) if m else None
    if head == "CPU":
        try:
            return float(text.split()[0])
        except (ValueError, IndexError):
            return None
    return None


def sort_rows(rows, col, head, descending=False):
    """Rows (and the tasks of each array) sorted by one column, as the window sorts them when its header is clicked:
    by the payload's "sort" value or sort_key(); cells without one after those that have it, naturally by their text
    ("run_10" after "run_9"); empty cells last in both directions."""
    def number(r):
        sk = (r[2] or {}).get("sort", {})
        return sk[col] if col in sk else sort_key(head, r[1][col])

    keyed = [(number(r), r) for r in rows]
    with_number = sorted((x for x in keyed if x[0] is not None), key=lambda x: x[0], reverse=descending)
    text = sorted((r for n, r in keyed if n is None and r[1][col]), key=lambda r: natural_key(r[1][col]),
                  reverse=descending)
    empty = [r for n, r in keyed if n is None and not r[1][col]]
    out = []
    for r in [r for _, r in with_number] + text + empty:
        if len(r) > 4 and r[4]:
            r = (*r[:4], sort_rows(r[4], col, head, descending))
        out.append(r)
    return out


def history_filter(text, shown="All"):
    """The history search box (a text in any of the columns) and its drop-down (one of HIST_SHOWN) ->
    match(*texts, error=False), True for the jobs to list."""
    q = text.strip().lower()

    def match(*texts, error=False):
        if (shown == "Errors only" and not error) or (shown == "OK only" and error):
            return False
        return not q or any(q in str(x).lower() for x in texts)
    return match


class LocalUsage:
    """Running local jobs with the RAM, CPU and GPU each one uses (summed over its child processes).  The CPU is
    measured between two calls, so keep one LocalUsage and call rows() at every refresh."""

    def __init__(self):
        self.prev_ticks = {}                  # local job -> (CPU ticks, time) to compute CPU %

    def rows(self, jobs):
        """Local rows of "Running" -> (rows, GPU status text)."""
        table = proc_table(); kids = {}
        for pid, (pp, _, _) in table.items():
            kids.setdefault(pp, []).append(pid)
        gstat, gpid = gpu_info()
        now = time.time(); rows, seen = [], set()
        same = {}
        for j in jobs:
            same.setdefault((j["cmd"], j["cwd"]), []).append(j["label"])
        for j in jobs:
            key = ("local", j["label"], j["pid"]); seen.add(key)
            pids = tree_of(j["pid"], table, kids)
            rss = sum(table[p][1] for p in pids); ticks = sum(table[p][2] for p in pids)
            gpu = sum(gpid.get(p, 0) for p in pids)
            prev = self.prev_ticks.get(key)
            cpu = f"{max(0, ticks - prev[0]) / CLK / max(now - prev[1], 1e-3):.1f} cores" if prev else "…"
            self.prev_ticks[key] = (ticks, now)
            dups = [x for x in same[(j["cmd"], j["cwd"])] if x != j["label"]]
            tip = j["cmd"] + (f"\n\n⚠ DUPLICATE: the same command, in the same folder, is also running as: "
                              f"{', '.join(dups)}" if dups else "")
            rows.append((key, [f"● {j['label']}", fmt_dt(now - j["start"]), fmt_bytes(rss), cpu,
                               fmt_bytes(gpu) if gpu else "—", "⚠ duplicate" if dups else "running"],
                         dict(j, kind="local", key=key, tip=tip), "orange" if dups else None))
        for k in [k for k in self.prev_ticks if k not in seen]:
            del self.prev_ticks[k]
        return rows, gstat


def cluster_counts(s):
    """-> (jobs running, tasks queued) of a cluster (a queued array row counts as all its tasks)."""
    n_run = sum(1 for r in s.running if r["state"] != "PENDING")
    n_pd = sum(array_task_count(r["id"]) for r in s.running if r["state"] == "PENDING")
    return n_run, n_pd


def cluster_head(c, s, n, connect_hint, tr=None):
    """Header of a cluster's group: its name, then `n` (e.g. "2 running, 1 queued") and the time of the last answer,
    or why it is not connected (with `connect_hint`: how to log in from this interface).  tr(text, **values): the
    text in the interface's language (the terminal's can be Spanish; by default as written)."""
    tr = tr or (lambda text, **values: text.format(**values))
    if not s or s.first:
        return f"{c['name']}   ·   {tr('connecting…')}"
    if not s.ok:
        return f"{c['name']}   ·   {tr('not connected ({hint})', hint=connect_hint)}   ·   {s.err[:80]}"
    return f"{c['name']}   ·   {n}   ·   {time.strftime('%H:%M:%S', time.localtime(s.t))}"


def cluster_run_rows(c, s):
    """Rows of one cluster in "Running"; the tasks of a job array are grouped in one expandable row."""
    entries = [r for r in s.running if S["show_pending"] or r["state"] != "PENDING"]
    by_arr = {}
    for r in entries:
        if array_of(r["id"]):
            by_arr.setdefault(array_of(r["id"]), []).append(r)

    def task_row(r):
        key = (c["name"], r["id"])
        st = SLURM_CODE.get(r["state"], r["state"])
        if r["state"] == "PENDING" and r["reason"].strip("()") not in ("", "None"):
            st += f" ({r['reason'].strip('()')})"
        est = date_str(s.starts[r["id"]], True) if r["id"] in s.starts else ""
        return (key, [f"● {r['name']}  [{r['id']}]", r["used"] if r["state"] != "PENDING" else "", "", "",
                      r.get("gpu", ""), st, est,
                      r.get("part", "")],
                dict(kind="cluster", cluster=c["name"], id=r["id"], label=r["name"], running=True, key=key,
                     sort={6: s.starts.get(r["id"])},
                     cmd=f"{r['nodes']} node(s), time limit {r['limit']}" + (f", {r['reason']}" if r["state"] == "RUNNING" else "")),
                "grey" if r["state"] == "PENDING" else None)
    rows, done_groups = [], set()
    for r in entries:
        arr = array_of(r["id"])
        if not arr or len(by_arr[arr]) < 2:
            rows.append(task_row(r)); continue
        if arr in done_groups:
            continue
        done_groups.add(arr)
        tasks = by_arr[arr]
        n_run = sum(1 for t in tasks if t["state"] != "PENDING")
        n_pd = sum(array_task_count(t["id"]) for t in tasks if t["state"] == "PENDING")
        n_done = sum(1 for h in s.hist if array_of(h["id"]) == arr)
        total = n_run + n_pd + n_done
        used = max((t["used"] for t in tasks if t["state"] != "PENDING"), key=lambda u: slurm_secs(u) or 0, default="")
        key = (c["name"], "array", arr)
        ests = [s.starts[t["id"]] for t in tasks if t["id"] in s.starts]
        est = date_str(min(ests), True) if ests else ""
        rows.append((key, [f"● {tasks[0]['name']}  [{arr}]  · array", used, "", "", "",
                           f"{n_done}/{total} done · {n_run} R · {n_pd} PD", est,
                           ", ".join(dict.fromkeys(t.get("part", "") for t in tasks if t.get("part")))],
                     dict(kind="array", cluster=c["name"], id=arr, label=tasks[0]["name"], running=True, key=key,
                          sort={6: min(ests) if ests else None},
                          ids=[t["id"] for t in tasks],
                          cmd=f"Array {arr}: {total} tasks ({n_done} finished, {n_run} running, {n_pd} queued)"),
                     "grey" if not n_run else None, [task_row(t) for t in tasks]))
    return rows


def cluster_hist_rows(c, s, match):
    """Rows of one cluster in "History" (those match() accepts, see history_filter); job arrays are grouped in one
    expandable row."""
    items = []
    for r in sorted(s.hist, key=lambda r: r["end"], reverse=True):
        if r["end"] <= c.get("cleared", 0) or r["id"] in c.get("hidden", ()):
            continue
        txt = slurm_end_text(r["state"], r["exit"])
        if not match(r["name"], r["id"], txt, r["state"], error=txt != "ok"):
            continue
        items.append((r, txt))

    def task_row(r, txt):
        key = (c["name"], r["id"])
        return (key, [f"{r['name']}  [{r['id']}]", r.get("part", ""), date_str(r["end"], True),
                      fmt_dt(r["elapsed"]) if r["elapsed"] is not None else "?", txt],
                dict(kind="cluster", cluster=c["name"], id=r["id"], label=r["name"], running=False, key=key,
                     sort={2: r["end"]},
                     cmd=f"Slurm state: {r['state']}, ExitCode {r['exit']}"),
                "red" if txt != "ok" else None)
    by_arr = {}
    for r, txt in items:
        if array_of(r["id"]):
            by_arr.setdefault(array_of(r["id"]), []).append((r, txt))
    rows, done_groups = [], set()
    for r, txt in items:
        arr = array_of(r["id"])
        if not arr or len(by_arr[arr]) < 2:
            rows.append(task_row(r, txt)); continue
        if arr in done_groups:
            continue
        done_groups.add(arr)
        tasks = sorted(by_arr[arr], key=lambda x: int(x[0]["id"].split("_")[1]) if x[0]["id"].split("_")[1].isdigit() else 0)
        n_err = sum(1 for _, t in tasks if t != "ok")
        end = max(x["end"] for x, _ in tasks)
        dur = max((x["elapsed"] or 0) for x, _ in tasks)
        key = (c["name"], "array", arr)
        rows.append((key, [f"{tasks[0][0]['name']}  [{arr}]  · array of {len(tasks)}",
                           ", ".join(dict.fromkeys(x.get("part", "") for x, _ in tasks if x.get("part"))),
                           date_str(end, True), fmt_dt(dur),
                           "ok" if not n_err else f"{n_err} failed"],
                     dict(kind="array", cluster=c["name"], id=arr, label=tasks[0][0]["name"], running=False, key=key,
                          sort={2: end},
                          ids=[x["id"] for x, _ in tasks],
                          cmd=f"Array {arr}: {len(tasks)} tasks, {n_err} failed (duration = that of the longest task)"),
                     "red" if n_err else None, [task_row(x, t) for x, t in tasks]))
    return rows


def local_hist_rows(hist, match):
    """Rows of the local jobs in "History" (those match() accepts, see history_filter), most recent first."""
    rows = []
    for r in hist:
        ex = r.get("exit", "?")
        if not match(r.get("label", ""), r.get("cmd", ""), local_exit_text(ex), error=ex != 0):
            continue
        key = ("local", r.get("label"), r.get("end"))
        rows.append((key, [r.get("label", "?"), "", date_str(r.get("end", 0), True),
                           fmt_dt(r.get("end", 0) - r.get("start", 0)), local_exit_text(ex)],
                     dict(r, kind="local", key=key, sort={2: r.get("end", 0)}), "red" if ex != 0 else None))
    return rows
