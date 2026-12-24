"""The jobs behind the window and the terminal interface, without drawing them: background queries to the clusters
(their jobs, logs and efficiency), which jobs start and finish, and the actions on them (scancel, taking them out of
the history, running a local job again).  Never imports Qt.

JobsMixin is used like the window's other mixins.  Its class must set self.clusters (load_clusters()), self.cstate
({cluster name: ClusterState()}), self.prev_local = None and self.prev_cluster = {}, and define refresh().  The
hooks at the end (local_finished, cluster_started, …) tell it what happened; by default they do nothing."""
import os, shlex, shutil, subprocess, threading, time

from .config import CLUSTER_EVERY_DEFAULT, S, cset, save_clusters, split_names, tail_bytes
from .local import clean_log, history, job_dirs, remove_history_entry, running_jobs, temp_logs
from .progress import LogProgress, RemoteProgress
from .slurm import (ClusterState, eff_script, own_log, parse_eff, parse_poll, poll_script, resolve_logs,
                    slurm_end_text)
from .ssh import disconnect, ssh_run
from .tui.lang import tr

NO_PROGRESS = ("No progress in its log (yet): lines with the step number and its values, like  "
               "step 250  loss=0.52 acc=0.81  or the progress bar of NetKet")


class JobsMixin:
    """Background queries to the clusters, jobs that start / finish, and the actions on jobs (no drawing)."""

    local_progress = None             # log path -> LogProgress

    def cluster(self, name):
        return next((c for c in self.clusters if c["name"] == name), None)

    # ── clusters: background queries ──
    def poll_cluster(self, c, force=False):
        s = self.cstate.setdefault(c["name"], ClusterState())
        if s.busy:
            if force:
                s.again = True          # a query is under way: run another one as soon as it ends
            return
        if not force and time.time() - s.t < c.get("every", CLUSTER_EVERY_DEFAULT):
            return
        s.busy, s.again = True, False
        since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(max(time.time() - cset(c, "hist_days") * 86400,
                                                                       c.get("cleared", 0))))

        def run():
            while True:
                try:
                    ok, out, err = ssh_run(c["host"], poll_script(since), pre=c.get("pre", ""))
                    if ok:
                        s.running, s.hist, s.starts = parse_poll(out)
                    s.ok, s.err = ok, ("" if ok else err)
                except Exception as e:
                    s.ok, s.err = False, str(e)
                s.t, s.first = time.time(), False
                if not s.again:
                    break
                s.again = False
            s.busy = False
        threading.Thread(target=run, daemon=True).start()

    def fetch_cluster_log(self, name, jid, running, stream):
        c, s = self.cluster(name), self.cstate.get(name)
        k = (jid, stream)
        if not c or not s or k in s.log_busy:
            return
        old = s.logs.get(k)
        if old and (not running or time.time() - old[1] < cset(c, "cluster_log_every")):
            return
        s.log_busy.add(k)

        def run():
            try:
                paths = s.log_paths.get(jid)
                if not paths:
                    try:
                        paths = resolve_logs(c["host"], c.get("pre", ""), [jid], live=running, check=True).get(jid)
                    except OSError as e:
                        s.logs[k] = (f"(no connection to {name}: {e})", time.time()); return
                    if not paths:
                        s.logs[k] = ("(log not found: Slurm no longer remembers this job)", time.time())
                        return
                    s.log_paths[jid] = paths
                f = shlex.quote(paths[stream])
                ok, out, err = ssh_run(c["host"], f"if [ -e {f} ]; then tail -c {tail_bytes()} {f} 2>&1; "
                                       f"else echo @@NOLOG; fi", timeout=60, pre=c.get("pre", ""))
                if not ok:
                    text = f"(no connection to {name}: {err})"
                elif out.strip() == "@@NOLOG":
                    s.log_paths.pop(jid, None)     # look for it again next time (it may not have been created yet)
                    text = (f"(this log does not exist on {name}: it was deleted or moved, or the job has not "
                            f"written it yet)\n\n{paths[stream]}")
                else:
                    text = clean_log(out)
                s.logs[k] = (text, time.time())
            finally:
                s.log_busy.discard(k)
        threading.Thread(target=run, daemon=True).start()

    def fetch_cluster_progress(self, name, jid, running):
        """What a cluster job printed at each step (progress.py), in the background: only the values not
        received yet, again every cluster_log_every seconds while it runs (or while the cluster does not answer).  Its
        logs must have been found first (fetch_cluster_log)."""
        c, s = self.cluster(name), self.cstate.get(name)
        paths = s.log_paths.get(jid) if s else None
        if not c or not paths or jid in s.progress_busy:
            return
        old = s.progress.get(jid)
        if old and old.t and (time.time() - old.t < cset(c, "cluster_log_every") or not (running or old.error)):
            return
        s.progress_busy.add(jid)

        def run():
            try:
                got = old or RemoteProgress([paths["out"], paths["err"]])
                ok, out, err = ssh_run(c["host"], got.script(), timeout=60, pre=c.get("pre", ""))
                new = got.feed(out) if ok else got.feed("")
                new.t, new.error = time.time(), "" if ok else f"(no connection to {name}: {err})"
                s.progress[jid] = new
            finally:
                s.progress_busy.discard(jid)
        threading.Thread(target=run, daemon=True).start()

    def job_progress(self, p):
        """-> (Progress or None, what to say instead) of job p, read from its log: a local log a bit more at each
        call, a cluster's in the background (only what is new)."""
        if p["kind"] == "array":
            return None, tr("An array: unfold it (Enter) and open one of its tasks.")
        if p["kind"] == "local":
            if self.local_progress is None:
                self.local_progress = {}
            reader = self.local_progress.get(p["log"])
            if reader is None:
                reader = self.local_progress[p["log"]] = LogProgress(p["log"])
            got = reader.read()
            got.first, got.hidden = split_names(S["plots_first"]), split_names(S["plots_hide"])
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
        got = remote.progress(split_names(S["plots_first"]), split_names(S["plots_hide"]))
        if got.epochs:
            return got, ""
        return None, remote.error or tr(NO_PROGRESS)

    def progress_again(self, p):
        """A cluster job has just finished: read what is new in its progress once more."""
        s = self.cstate.get(p["cluster"])
        got = s.progress.get(p["id"]) if s else None
        if got:
            got.t = 0.0

    def fetch_eff(self, name, jid):
        """Efficiency (like seff) of a finished job, in the background and only once."""
        c, s = self.cluster(name), self.cstate.get(name)
        if not c or not s or jid in s.eff or jid in s.eff_busy:
            return
        s.eff_busy.add(jid)

        def run():
            try:
                ok, out, err = ssh_run(c["host"], eff_script(jid), timeout=30, pre=c.get("pre", ""))
                if ok:
                    s.eff[jid] = parse_eff(out) or "Efficiency: Slurm has no data for this job"
            finally:
                s.eff_busy.discard(jid)
        threading.Thread(target=run, daemon=True).start()

    def delete_remote_logs(self, c, ids):
        """Delete those jobs' .out/.err on the cluster (in the background); logs_deleted() tells the result."""
        s = self.cstate.get(c["name"])
        ids = list(dict.fromkeys(ids))
        if not ids:
            return

        def run():
            paths, skipped, unknown = [], 0, 0
            for k in range(0, len(ids), 100):
                chunk = ids[k:k + 100]
                try:
                    info = resolve_logs(c["host"], c.get("pre", ""), chunk)
                except OSError:
                    info = {}
                for jid in chunk:
                    pp = info.get(jid) or (s.log_paths.get(jid) if s else None)
                    if not pp:
                        unknown += 1; continue
                    for path in dict.fromkeys([pp["out"], pp["err"]]):
                        if own_log(path, jid):
                            paths.append(path)
                        else:
                            skipped += 1
            n = 0
            for k in range(0, len(paths), 200):
                chunk = paths[k:k + 200]
                q = " ".join(shlex.quote(x) for x in chunk)
                ok, out, err = ssh_run(c["host"], f"for f in {q}; do [ -f \"$f\" ] && rm -f -- \"$f\" && echo @@DEL; done",
                                       timeout=120, pre=c.get("pre", ""))
                n += out.count("@@DEL") if ok else 0
            body = f"{n} .out/.err file(s) deleted"
            if skipped:
                body += f"; {skipped} kept because their name does not contain the job number (they might be shared)"
            if unknown:
                body += f"; for {unknown} job(s) Slurm no longer knows where the logs were"
            self.logs_deleted(c, body)
            if s:
                for jid in ids:
                    s.log_paths.pop(jid, None)
                    s.logs.pop((jid, "out"), None); s.logs.pop((jid, "err"), None)
        threading.Thread(target=run, daemon=True).start()

    def scancel_job(self, c, p):
        """scancel the job (or the whole array) p on cluster c.  Waits for the answer: run it in a thread.
        -> (ok, output, error); ok with no output means it was cancelled."""
        return ssh_run(c["host"], f"scancel {shlex.quote(p['id'])} 2>&1", timeout=30, pre=c.get("pre", ""))

    def drop_cancelled(self, c, p):
        """A cancelled job leaves "Running" right away; the next query confirms it."""
        s = self.cstate.get(c["name"])
        if s:
            s.running = [r for r in s.running if r["id"] != p["id"] and not r["id"].startswith(p["id"] + "_")]

    def disconnect_cluster(self, c):
        disconnect(c)
        st = self.cstate.get(c["name"])
        if st:
            st.ok, st.err = False, "connection closed"
        self.refresh()

    # ── jobs that start and finish ──
    def check_finished(self, jobs):
        """Compare with the previous call (jobs = running_jobs() now) and call the hooks: local jobs that are gone
        (their history line says how they ended), cluster jobs that went from PD to R, and cluster jobs that left the
        queue (their sacct line says how they ended; after 3 queries without one they just "finished")."""
        now = {(j["label"], j["pid"]): j for j in jobs}
        if self.prev_local is not None:
            gone = [j for k, j in self.prev_local.items() if k not in now]
            if gone:
                hist = history()
                for j in gone:
                    r = next((r for r in hist if r.get("label") == j["label"] and r.get("start") == j["start"]), None)
                    self.local_finished(j, r)
        self.prev_local = now
        for c in self.clusters:
            s = self.cstate.get(c["name"])
            if not s or not s.ok:
                continue
            prev = self.prev_cluster.get(c["name"])
            if prev is not None and prev[0] == s.t:
                continue          # no new query yet
            ids = {r["id"]: r for r in s.running}
            if prev is not None:     # PD -> R (or an array task that just started)
                started = [r for jid, r in ids.items() if r["state"] == "RUNNING"
                           and (jid not in prev[1] or prev[1][jid]["state"] == "PENDING")]
                if started:
                    self.cluster_started(c, started)
            waiting = prev[2] if prev else {}
            if prev is not None:
                for jid, r in prev[1].items():
                    if jid not in ids and r["state"] != "PENDING":
                        waiting[jid] = (r, 0)
            hist = {r["id"]: r for r in s.hist}
            for jid, (r, tries) in list(waiting.items()):
                h = hist.get(jid)
                if h or tries >= 3:
                    del waiting[jid]
                    txt = slurm_end_text(h["state"], h["exit"]) if h else "finished"
                    self.cluster_finished(c, jid, r, h, txt)
                else:
                    waiting[jid] = (r, tries + 1)
            self.cluster_checked(c, ids, waiting)
            self.prev_cluster[c["name"]] = (s.t, ids, waiting)

    # ── history ──
    def remove_from_history(self, p, delete=False):
        """✓: only out of the list.  🗑: also delete its logs (temporary local log / .out and .err on the cluster)."""
        if p["kind"] == "local":
            remove_history_entry(p, delete_log=delete)
        else:
            c, s = self.cluster(p["cluster"]), self.cstate.get(p["cluster"])
            if c:
                known = {r["id"] for r in s.hist} if s and s.ok else None
                ids = p.get("ids") or [p["id"]]
                c["hidden"] = [i for i in c.get("hidden", []) if known is None or i in known] + ids
                save_clusters(self.clusters)
                if delete:
                    self.delete_remote_logs(c, ids)
        if delete:
            self.close_log_tabs(lambda i: i.get("key") == p.get("key") or
                                (p.get("ids") and i.get("cluster") == p.get("cluster") and i.get("id") in p["ids"]))
        self.refresh()

    def history_to_clear(self, delete=False, only=None):
        """What «Clear history» (✓: finished jobs out of the list, logs kept) or «Delete history» (🗑: also
        their temporary local logs and their .out/.err on the clusters; -l logs are never deleted) would do, with the
        question to ask first.  only = "Local" or the name of one cluster (the ✓ / 🗑 of a group header); None =
        everything.  -> a plan for clear_history_now(), with its "title" and "text"."""
        local = only in (None, "Local")
        clusters = [c for c in self.clusters if only in (None, c["name"]) and c["name"] in self.cstate]
        visible = {c["name"]: [r["id"] for r in self.cstate[c["name"]].hist
                               if r["end"] > c.get("cleared", 0) and r["id"] not in c.get("hidden", ())]
                   for c in clusters}
        tmp = temp_logs() if (delete and local) else []
        where = "" if only is None else f" of {only}"
        if delete:
            title = "Delete history" + where
            msg = f"Remove all finished jobs{where} from the history AND delete their logs?\n\n"
            if local:
                msg += (f"Local: {len(tmp)} temporary log(s) will be deleted (jobs launched without -l).  Logs saved "
                        f"with -l and those of running jobs are not touched.\n" if tmp else
                        "Local: there are no temporary logs to delete.\n")
            if clusters:
                n = sum(len(v) for v in visible.values())
                msg += (f"\nClusters: the .out/.err of {n} finished job(s) will be deleted "
                        f"({', '.join(f'{k}: {len(v)}' for k, v in visible.items())}); only files whose name "
                        f"contains the job number.\n")
            msg += "\nThis cannot be undone."
        else:
            title = "Clear history" + where
            msg = (f"Remove all finished jobs{where} from the history?\n\nNothing is deleted: their logs stay where "
                   f"they are (use 🗑 / «Delete history» to also delete them).")
        return dict(delete=delete, local=local, clusters=clusters, visible=visible, tmp=tmp, title=title, text=msg)

    def clear_history_now(self, plan):
        """Do what history_to_clear() planned (once the user said yes)."""
        for p in plan["tmp"]:
            try:
                os.remove(p)
            except OSError:
                pass
        if plan["local"]:
            for d in job_dirs():
                p = os.path.join(d, "history.jsonl")
                if os.path.exists(p):
                    open(p, "w").close()
        now = time.time()
        for c in plan["clusters"]:
            if plan["delete"] and plan["visible"].get(c["name"]):
                self.delete_remote_logs(c, plan["visible"][c["name"]])
            c["cleared"] = now; c["hidden"] = []
        if plan["clusters"]:
            save_clusters(self.clusters)
        if plan["delete"]:      # close the tabs of the logs that no longer exist
            names = {c["name"] for c in plan["clusters"]}
            self.close_log_tabs(lambda i: (i["kind"] == "local" and i.get("log") in plan["tmp"]) or
                                (i["kind"] != "local" and i.get("cluster") in names and not i.get("running")))
        self.refresh()

    # ── run a local job again ──
    def relaunch_plan(self, r):
        """How a local job of the history would run again with `track`, in its folder and registered in the same
        list (with another label if one with its label is running), with the question to ask first ("text";
        "can_keep_log": its log was permanent, so it can be written again).  FileNotFoundError without `track`."""
        track = shutil.which("track") or os.path.expanduser("~/.local/bin/track")
        if not os.path.exists(track):
            raise FileNotFoundError("`track` not found (did you run install.sh?).")
        argv, cmd, d = r.get("argv", ""), r.get("cmd", ""), r["_dir"]
        cwd = r.get("cwd") or os.path.expanduser("~")
        log = r.get("log", "")
        temp = log.startswith(os.path.join(d, "logs") + os.sep)
        busy = {j["label"] for j in running_jobs()}
        base = label = r.get("label", "job"); k = 2
        while label in busy:
            label = f"{base}-{k}"; k += 1
        text = f"Run «{base}» again?\n\nCommand (exactly as it will be run):\n{argv or cmd}\n\nFolder:  {cwd}"
        if label != base:
            text += f"\nLabel:  {label}  (one with the same name is already running)"
        if not argv:
            text += ("\n\nThis is an old job: the command is run again as it was saved (check it if it had arguments "
                     "with spaces or quotes).")
        if not temp and log:
            text += f"\n\nIts log was permanent: {log}"
        return dict(track=track, command=argv or cmd, dir=d, cwd=cwd, log=log, label=label,
                    can_keep_log=bool(log and not temp), text=text)

    def relaunch_now(self, plan, keep_log=False):
        """Run it (see relaunch_plan) in the background, detached; keep_log: write its permanent log again instead
        of a new temporary one."""
        opts = f"-l {shlex.quote(plan['log'])} " if keep_log else ""
        line = f"exec {shlex.quote(plan['track'])} {opts}{shlex.quote(plan['label'])} {plan['command']}"
        subprocess.Popen(["bash", "-c", line], cwd=plan["cwd"] if os.path.isdir(plan["cwd"]) else None,
                         env=dict(os.environ, TRACKTOR_DIR=plan["dir"]), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ── hooks: what the interface does when … ──
    def local_finished(self, j, r):
        """… local job j has finished (r: its history line, or None)."""

    def cluster_started(self, c, started):
        """… jobs of cluster c have gone from PD to R (started: their squeue rows)."""

    def cluster_finished(self, c, jid, r, h, txt):
        """… job jid of cluster c has left the queue (r: its last squeue row; h: its sacct line or None; txt: how it
        ended, e.g. "ok", "error 1", "timeout", "finished")."""

    def cluster_checked(self, c, ids, waiting):
        """… a new answer of cluster c has been compared (ids: its jobs in the queue now; waiting: jobs that left the
        queue but sacct does not list yet)."""

    def logs_deleted(self, c, text):
        """… delete_remote_logs() has finished (text: how many files were deleted or kept)."""

    def close_log_tabs(self, pred):
        """… the logs of the jobs for which pred(payload) is true no longer exist: stop showing them."""

