"""Cluster usage: your jobs from sacct turned into CPU / GPU hours per day, week or month, and a few metrics (what
was used vs asked for, queue waits, failed jobs).  No Qt here."""
import statistics, time

from .config import date_str, month_str
from .slurm import cpu_secs, parse_size, slurm_secs

SINCE_ALWAYS = "2000-01-01"
FIELDS = "JobID,JobName,Partition,State,Submit,Start,End,ElapsedRaw,AllocTRES,TotalCPU,MaxRSS,Timelimit"


def usage_script(since=SINCE_ALWAYS):
    """sacct of all your jobs (and their steps, for the CPU time and memory really used) since a date."""
    return f"sacct -n -P -S {since} -E now -o {FIELDS} 2>&1"


def _ts(s):
    try:
        return time.mktime(time.strptime(s.strip(), "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def _tres(s):
    """AllocTRES 'billing=32,cpu=32,gres/gpu=1,mem=32G,node=1' -> {"cpu": 32, "gpu": 1, "billing": 32, "mem": MB}"""
    out = {}
    for kv in s.split(","):
        k, _, v = kv.partition("=")
        if k == "mem":
            b, _ = parse_size(v, "M")
            if b:
                out["mem"] = b / 2 ** 20
        elif k in ("cpu", "billing", "node") or k == "gres/gpu":
            try:
                out[k.replace("gres/", "")] = float(v)
            except ValueError:
                pass
    return out


def parse_usage(out):
    """sacct output -> [job]: id, name, part, state, submit / start / end (epoch; end None if still running),
    elapsed (s), cpus, gpus, billing, mem (MB asked for), limit (s), cpu_used (s, all steps), rss (MB, peak)."""
    jobs, order = {}, []
    for l in out.splitlines():
        f = l.split("|")
        if len(f) < 12:
            continue
        jid, name, part, state, sub, st, en, el, tr, tot, rss, lim = f[:12]
        base = jid.split(".")[0]
        if "." not in jid:
            t = _tres(tr)
            jobs[base] = dict(id=jid, name=name, part=part, state=state.split()[0] if state else "", submit=_ts(sub),
                              start=_ts(st), end=_ts(en), elapsed=int(el) if el.isdigit() else 0,
                              cpus=t.get("cpu", 0), gpus=t.get("gpu", 0), billing=t.get("billing", 0),
                              mem=t.get("mem"), limit=slurm_secs(lim) if lim and lim[0].isdigit() else None,
                              cpu_used=0.0, rss=None)
            order.append(base)
            continue
        j = jobs.get(base)
        if not j:
            continue
        c = cpu_secs(tot) if tot else None
        if c:
            j["cpu_used"] += c
        b, _ = parse_size(rss) if rss.strip() else (None, "")
        if b:
            j["rss"] = max(j["rss"] or 0, b / 2 ** 20)
    return [jobs[k] for k in order]


# ── buckets ──
def bucket_start(t, per):
    """Start (epoch, local time) of the day / week (Monday) / month that contains t."""
    lt = time.localtime(t)
    if per == "month":
        return time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1))
    d = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    if per == "week":
        d = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - lt.tm_wday, 0, 0, 0, 0, 0, -1))
    return d


def next_bucket(t, per):
    lt = time.localtime(t)
    if per == "month":
        return time.mktime((lt.tm_year + lt.tm_mon // 12, lt.tm_mon % 12 + 1, 1, 0, 0, 0, 0, 0, -1))
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + (7 if per == "week" else 1), 0, 0, 0, 0, 0, -1))


def bucket_label(t, per):
    return month_str(t) if per == "month" else date_str(t)


def run_span(j, now):
    """[start, end] of the time the job held its resources (running jobs: until now), or None."""
    if not j["start"] or not j["elapsed"]:
        return None
    return j["start"], (now if j["state"] == "RUNNING" else j["start"] + j["elapsed"])


BAD = ("FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "BOOT_FAIL", "DEADLINE", "PREEMPTED")


def aggregate(jobs, since=None, per="day", now=None):
    """-> dict(rows=[{label, t, jobs, cpu_h, gpu_h, bill_h}] (every period from the first to now, empty ones too),
    parts / names = {key: {jobs, cpu_h, gpu_h, bill_h}}, summary = {...}).  Hours are counted only inside
    [since, now] and split among the periods by the time the job ran in each."""
    now = now or time.time()
    lo = since or 0
    rows = {}
    parts, names = {}, {}
    tot = dict(jobs=0, cpu_h=0.0, gpu_h=0.0, bill_h=0.0)
    bad = dict(cpu_h=0.0, gpu_h=0.0)
    states, waits, eff_cpu, eff_mem, eff_time = {}, [], [0.0, 0.0], [0.0, 0.0], []
    first = None

    def add(d, k, j, h):
        x = d.setdefault(k, dict(jobs=0, cpu_h=0.0, gpu_h=0.0, bill_h=0.0))
        x["cpu_h"] += h * j["cpus"]; x["gpu_h"] += h * j["gpus"]; x["bill_h"] += h * j["billing"]
        return x

    for j in jobs:
        sub = j["submit"] or j["start"]
        if sub and sub >= lo:                              # jobs submitted since then: outcome and queue wait
            states[j["state"] or "?"] = states.get(j["state"] or "?", 0) + 1
            if j["start"] and j["submit"] and j["elapsed"]:
                waits.append(j["start"] - j["submit"])
        span = run_span(j, now)
        if not span:
            continue
        a, b = max(span[0], lo), span[1]
        if b <= a:
            continue
        h = (b - a) / 3600
        first = a if first is None else min(first, a)
        tot["jobs"] += 1
        for d, k in ((parts, j["part"] or "?"), (names, j["name"] or "?")):
            add(d, k, j, h)["jobs"] += 1
        tot["cpu_h"] += h * j["cpus"]; tot["gpu_h"] += h * j["gpus"]; tot["bill_h"] += h * j["billing"]
        if j["state"] in BAD:
            bad["cpu_h"] += h * j["cpus"]; bad["gpu_h"] += h * j["gpus"]
        # split among the periods
        t = bucket_start(a, per); counted = False
        while t < b:
            nt = next_bucket(t, per)
            ov = min(b, nt) - max(a, t)
            if ov > 0:
                x = add(rows, t, j, ov / 3600)
                if not counted:
                    x["jobs"] += 1; counted = True
            t = nt
        # used vs asked for (finished jobs that ran)
        if j["state"] != "RUNNING" and j["elapsed"] > 60:
            if j["cpus"] and j["cpu_used"]:
                eff_cpu[0] += j["cpu_used"]; eff_cpu[1] += j["elapsed"] * j["cpus"]
            if j["mem"] and j["rss"]:
                eff_mem[0] += j["rss"]; eff_mem[1] += j["mem"]
            if j["limit"]:
                eff_time.append(j["elapsed"] / j["limit"])
    # every period from the first one to now (empty ones too, so the chart has no gaps)
    out = []
    if first is not None:
        t = bucket_start(first, per)
        while t <= now:
            x = rows.get(t, dict(jobs=0, cpu_h=0.0, gpu_h=0.0, bill_h=0.0))
            out.append(dict(x, t=t, label=bucket_label(t, per)))
            t = next_bucket(t, per)
    active = [r for r in out if r["cpu_h"] or r["gpu_h"]]
    week = now - 7 * 86400; month = now - 30 * 86400
    summary = dict(
        tot, first=first, states=states, bad=bad,
        last7=sum_since(jobs, max(lo, week), now), last30=sum_since(jobs, max(lo, month), now),
        wait_median=statistics.median(waits) if waits else None, wait_max=max(waits) if waits else None,
        cpu_eff=eff_cpu[0] / eff_cpu[1] if eff_cpu[1] else None,
        mem_eff=eff_mem[0] / eff_mem[1] if eff_mem[1] else None,
        time_eff=statistics.median(eff_time) if eff_time else None,
        busiest=max(active, key=lambda r: r["gpu_h"] or r["cpu_h"]) if active else None,
        n_periods=len(active),
        running=sum(1 for j in jobs if j["state"] == "RUNNING"),
        pending=sum(1 for j in jobs if j["state"] == "PENDING"),
    )
    return dict(rows=out, parts=parts, names=names, summary=summary)


def sum_since(jobs, lo, now):
    """CPU / GPU hours used between lo and now."""
    c = g = 0.0
    for j in jobs:
        span = run_span(j, now)
        if span and span[1] > lo:
            h = (span[1] - max(span[0], lo)) / 3600
            c += h * j["cpus"]; g += h * j["gpus"]
    return dict(cpu_h=c, gpu_h=g)


def fmt_h(h):
    """Hours: '0', '0.4', '12.3', '1,234'."""
    if not h:
        return "0"
    return f"{h:,.0f}" if h >= 100 else f"{h:.1f}"


def fmt_wait(s):
    if s is None:
        return "—"
    if s < 60:
        return f"{s:.0f} s"
    if s < 3600:
        return f"{s / 60:.0f} min"
    if s < 86400:
        return f"{s / 3600:.1f} h"
    return f"{s / 86400:.1f} days"



# ── cost: a fixed price per hour, or a base price that drops with the hours used (tiers) ──
BIFI_TIERS = [[10000, 0.0], [100000, 1.0], [1000000, 0.2], [10000000, 0.1], [None, 0.1]]   # doc-publica.bifi.es/tarifas
# tariffs offered by «Load tariff»: name -> (tooltip, settings)
TARIFFS = {
    "BIFI — Agustina (UNIZAR)": (
        "doc-publica.bifi.es/tarifas: base 0.014 €/core·h; first 10,000 h free, ×1 up to 100,000, ×0.2 up to "
        "1,000,000, then ×0.1.  GPU jobs reserve 16 cores per GPU, which are what is charged.",
        dict(mode="tiers", base=0.014, gpu_equiv=0, currency="€", tiers=BIFI_TIERS)),
}


def tier_cost(h, base, tiers):
    """Cost of h hours when the first ones cost base × the factor of their tier: tiers = [[up to, factor], …]
    (up to None = no limit), in increasing order."""
    cost, lo = 0.0, 0.0
    for upto, f in tiers:
        hi = float("inf") if upto is None else float(upto)
        if h > lo:
            cost += (min(h, hi) - lo) * base * float(f)
        lo = hi
        if h <= lo:
            break
    return cost


def current_tier(h, tiers):
    """-> (number 1…, factor, hours left in it or None) of the tier the h-th hour falls in."""
    lo = 0.0
    for n, (upto, f) in enumerate(tiers, 1):
        hi = float("inf") if upto is None else float(upto)
        if h < hi:
            return n, f, None if upto is None else hi - h
        lo = hi
    return len(tiers), tiers[-1][1] if tiers else 0, None


def pricing(u):
    """Usage settings -> (units(x), cost(units)) or None if no prices are set.  Fixed: units are already money
    (CPU·h × price + GPU·h × price).  Tiers: units are the CPU hours charged (GPU hours count as a number of CPU
    hours), and their cost follows the tiers."""
    if u.get("mode") == "tiers":
        base, eq, tiers = float(u.get("base") or 0), float(u.get("gpu_equiv") or 0), u.get("tiers") or []
        if not base or not tiers:
            return None
        return (lambda x: x["cpu_h"] + x["gpu_h"] * eq), (lambda h: tier_cost(h, base, tiers))
    pc, pg = float(u.get("price_cpu") or 0), float(u.get("price_gpu") or 0)
    if not (pc or pg):
        return None
    return (lambda x: x["cpu_h"] * pc + x["gpu_h"] * pg), (lambda v: v)
