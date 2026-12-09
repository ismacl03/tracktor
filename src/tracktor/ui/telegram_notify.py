"""Main window: report finished jobs to Telegram (one at a time, in a background thread)."""
import queue, threading

from ..config import S
from ..local import local_exit_text
from ..report import array_lines, duration_line, is_error, local_run, send_report
from ..slurm import eff_script, parse_eff, resolve_logs, slurm_secs
from ..ssh import ssh_run
from .. import telegram as tg
from .common import notify


class TelegramMixin:
    """Queue of reports to send; check_finished() calls tg_cluster_jobs / tg_local_job."""

    def tg_init(self):
        self.tg_queue, self.tg_errors = queue.Queue(), []
        self.tg_arrays = {}        # (cluster, array id) -> {task id: (squeue row, sacct row, end text)}
        threading.Thread(target=self.tg_worker, daemon=True).start()

    def tg_worker(self):
        while True:
            job, run = self.tg_queue.get()
            try:
                if job.get("lookup"):
                    job.pop("lookup")()
                err = send_report(job, run)
            except Exception as e:          # never let one bad report stop the queue
                err = f"{type(e).__name__}: {e}"
            if err:
                self.tg_errors.append(f"{job['title']}: {err}")

    def tg_show_errors(self):
        """Called from the window's timer: errors of the worker as desktop notifications."""
        while self.tg_errors:
            notify("Telegram: not sent", self.tg_errors.pop(0), error=True)

    @staticmethod
    def tg_wanted(txt, elapsed):
        if is_error(txt):
            return True
        return S["tg_ok"] and (elapsed or 0) >= S["tg_min_min"] * 60

    # ── cluster jobs ──
    def tg_cluster_job(self, c, jid, r, h, txt):
        """A cluster job left the queue (r: its last squeue row; h: its sacct row or None)."""
        if not (S["tg_cluster"] and tg.ready()):
            return
        arr = jid.split("_", 1)[0] if "_" in jid else None
        if arr:
            self.tg_arrays.setdefault((c["name"], arr), {})[jid] = (r, h, txt)
            return
        if self.tg_wanted(txt, h and h.get("elapsed")):
            job = self.cluster_report(c, jid, r, h, txt, [])
            job["buttons"] = self.tg_report_buttons(dict(kind="cluster", c=c, id=jid, name=r["name"], running=False,
                                                         row=h or {}))
            self.tg_queue.put((job, self.cluster_runner(c)))

    def tg_arrays_done(self, c, running_ids, waiting):
        """Arrays with no task left in the queue (nor waiting for sacct): one report for all their tasks."""
        for (name, arr), tasks in list(self.tg_arrays.items()):
            if name != c["name"] or any(i.startswith(arr + "_") for i in list(running_ids) + list(waiting)):
                continue
            del self.tg_arrays[(name, arr)]
            items = sorted(tasks.items(), key=lambda kv: (kv[1][1] or {}).get("end") or 0)
            bad = [kv for kv in items if is_error(kv[1][2])]
            jid, (r, h, txt) = bad[0] if bad else items[-1]
            longest = max(((x[1] or {}).get("elapsed") or 0) for _, x in items)
            worst = bad[0][1][2] if bad else txt
            if not self.tg_wanted(worst, longest):
                continue
            lines = array_lines([(k, v[2]) for k, v in items])
            lines.append(f"Log and plots below: task {jid.split('_', 1)[1]}")
            job = self.cluster_report(c, jid, r, h, worst, lines, title=f"{r['name']} (array {arr})")
            job["buttons"] = self.tg_report_buttons(dict(kind="cluster", c=c, id=jid, name=r["name"], running=False,
                                                         row=h or {}))
            self.tg_queue.put((job, self.cluster_runner(c)))

    @staticmethod
    def cluster_runner(c):
        return lambda script: ssh_run(c["host"], script, timeout=120, pre=c.get("pre", ""))

    def cluster_report(self, c, jid, r, h, txt, extra, title=None):
        """The report of one cluster job; its log paths and efficiency are looked up when it is sent."""
        s = self.cstate.get(c["name"])
        cached = dict(s.log_paths.get(jid) or {}) if s else {}
        head = [f"{c['name']} · job {jid}" + (f" · {r.get('part')}" if r.get("part") else "")]
        job = dict(title=title or r["name"], where=c["name"], state=txt, failed=is_error(txt),
                   start=h and h.get("start"), end=h and h.get("end"))
        limit = slurm_secs(r.get("limit", "")) if (r.get("limit") or "")[:1].isdigit() else None
        dur = duration_line(h and h.get("elapsed"), limit)
        pre = c.get("pre", "")

        def lookup(job=job):
            paths = cached
            if not paths.get("out"):
                try:
                    paths = resolve_logs(c["host"], pre, [jid], check=True).get(jid) or {}
                except OSError:
                    paths = {}
            ok, out, _ = ssh_run(c["host"], eff_script(jid), timeout=30, pre=pre)
            eff = parse_eff(out).replace("Efficiency: ", "") if ok else ""
            job.update(out=paths.get("out"), err=paths.get("err"), wd=paths.get("wd"),
                       lines=head + extra + [x for x in (dur, eff and "Used: " + eff) if x])
        job["lookup"] = lookup
        job["lines"] = head + extra + [dur]
        return job

    # ── local jobs ──
    def tg_local_job(self, r):
        """r: the history entry of a local job that just finished."""
        if not (S["tg_local"] and tg.ready()) or not r:
            return
        ex = r.get("exit")
        txt = local_exit_text(ex) if ex is not None else "finished"
        el = (r.get("end") or 0) - (r.get("start") or 0)
        if not self.tg_wanted(txt, el):
            return
        cmd = r.get("cmd", "")
        job = dict(title=r.get("label", "?"), where="Local", state=txt, failed=is_error(txt), out=r.get("log"),
                   err=None, wd=r.get("cwd"), start=r.get("start"), end=r.get("end"),
                   lines=["Local" + (f" · {cmd[:200]}" if cmd else ""), duration_line(el)])
        job["buttons"] = self.tg_report_buttons(dict(kind="local", id=r.get("label", ""), name=r.get("label", ""),
                                                     running=False, row=r))
        self.tg_queue.put((job, local_run))
