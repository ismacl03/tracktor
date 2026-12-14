"""What is sent to Telegram when jobs finish: a summary, the end of the log, the whole log and the plots.

Works the same for cluster jobs (commands over SSH) and local ones (the same commands run here): `run` is a
function script -> (ok, output, error).  Plots are the files the job announces in its log with a line
"TRACKTOR_PLOT: <path>" or, if it announces none, the newest images it wrote in its folder while it ran."""
import base64, html, os, re, shlex, shutil, subprocess, tempfile, time

from .config import S
from .local import clean_log, fmt_dt
from . import telegram as tg

PLOT_MARK = "TRACKTOR_PLOT:"
PLOT_EXTS = (".png", ".jpg", ".jpeg", ".pdf", ".gif", ".webp")
LOG_MAX = 20 * 2 ** 20           # bytes of the log attached (its end, if longer)
SCAN_DEPTH = 3                   # how deep the job's folder is searched for new images
ICON = {"ok": "✅", "cancelled": "⛔", "timeout": "⏱", "out of memory": "💥", "node failure": "💥"}


def icon(txt):
    return ICON.get(txt, "❌" if txt.startswith("error") or txt in ("failed", "preempted") else "ℹ️")


def is_error(txt):
    return txt not in ("ok", "cancelled", "finished", "terminated", "interrupted")


def quiet_now():
    """Night (23:00–8:00): sent without sound, if chosen in Settings."""
    h = time.localtime().tm_hour
    return S["tg_quiet"] and (h >= 23 or h < 8)


def local_run(script, timeout=120):
    try:
        p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, "", str(e)
    return True, p.stdout, p.stderr


# ── what the job left ──
def gather_script(out, err, wd, start, end, n_lines):
    """Remote / local script: the end of the logs, the plots announced in them and the images new in the folder."""
    o, e, w = shlex.quote(out or ""), shlex.quote(err or ""), shlex.quote(wd or "")
    names = " -o ".join(f"-iname '*{x}'" for x in PLOT_EXTS)
    lo, hi = int(start or 0) - 5, int(end or time.time()) + 120
    return (f"o={o}; e={e}; w={w}; echo @@OUT; [ -f \"$o\" ] && tail -n {n_lines} \"$o\"; "
            f"echo @@ERR; [ \"$e\" != \"$o\" ] && [ -f \"$e\" ] && tail -n {n_lines} \"$e\"; "
            f"echo @@MARK; for f in \"$o\" \"$e\"; do [ -f \"$f\" ] && grep -a -o '{PLOT_MARK}.*' \"$f\" | tail -50; done; "
            f"echo @@NEW; [ -n \"$w\" ] && [ -d \"$w\" ] && timeout 20 find \"$w\" -maxdepth {SCAN_DEPTH} -not -path '*/.*' "
            f"-type f \\( {names} \\) -newermt @{lo} ! -newermt @{hi} -printf '%T@ %p\\n' 2>/dev/null | sort -n | tail -50; "
            f"true")


def parse_gather(text, wd, max_plots=None):
    """-> (end of .out, end of .err, [plot paths]) (the last max_plots, by default the number set in Settings)"""
    sec, cur = {"OUT": [], "ERR": [], "MARK": [], "NEW": []}, None
    for l in text.splitlines():
        if l.startswith("@@") and l[2:] in sec:
            cur = l[2:]; continue
        if cur:
            sec[cur].append(l)
    plots = []
    for l in sec["MARK"]:
        p = l.split(PLOT_MARK, 1)[1].strip().strip("'\"")
        if p:
            plots.append(p if p.startswith("/") or not wd else wd.rstrip("/") + "/" + p)
    if not plots:
        plots = [l.split(" ", 1)[1] for l in sec["NEW"] if " " in l]
    n = S["tg_max_plots"] if max_plots is None else max_plots
    plots = list(dict.fromkeys(plots))[-n:] if n else []
    return clean_log("\n".join(sec["OUT"])), clean_log("\n".join(sec["ERR"])), plots


def fetch(run, path, max_bytes, tail=False):
    """A file's bytes (its last max_bytes if tail, else None when bigger), or None."""
    f = shlex.quote(path)
    script = (f"[ -f {f} ] || exit 0; " + (f"tail -c {max_bytes} {f} | base64 -w0" if tail else
              f"[ $(stat -c %s {f}) -le {max_bytes} ] && base64 -w0 {f}") + "; true")
    ok, out, _ = run(script)
    if not ok or not out.strip():
        return None
    try:
        return base64.b64decode(out.strip())
    except ValueError:
        return None


# ── pictures ──
def as_photo(name, data, *, reencode=False):
    """-> (name, bytes) Telegram accepts as a photo (PDF: its first page; big images: smaller), or None."""
    if name.lower().endswith(".pdf"):
        if not shutil.which("pdftoppm"):
            return None
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "f.pdf")
            with open(src, "wb") as fh:
                fh.write(data)
            try:
                subprocess.run(["pdftoppm", "-png", "-r", "120", "-f", "1", "-l", "1", "-singlefile", src,
                                os.path.join(d, "p")], capture_output=True, timeout=60)
                with open(os.path.join(d, "p.png"), "rb") as fh:
                    data, name = fh.read(), name[:-4] + ".png"
            except (OSError, subprocess.TimeoutExpired):
                return None
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PyQt6.QtGui import QImage
    img = QImage.fromData(data)
    if img.isNull():
        return None
    if (len(data) <= tg.PHOTO_MAX and max(img.width(), img.height()) <= 2560
            and not reencode and not name.lower().endswith(".gif")):
        return name, data
    img = img.scaled(2560, 2560, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    buf = QByteArray(); b = QBuffer(buf); b.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(b, "JPG", 90)
    return os.path.splitext(name)[0] + ".jpg", bytes(buf)


# ── the message ──
def pre(title, text, room):
    """A titled <pre> block with the end of text that fits in room characters."""
    if not text.strip() or room < 80:
        return ""
    body = html.escape(text.rstrip())
    while len(body) > room - len(title) - 30 and "\n" in body:
        body = body.split("\n", 1)[1]
    body = body[-(room - len(title) - 30):]
    return f"\n\n<b>{title}</b>\n<pre>{body}</pre>"


def message(head, lines, out_tail, err_tail, failed):
    """head: first line (already HTML); lines: more plain-text lines."""
    top = head + "".join("\n" + html.escape(l) for l in lines if l)
    room = tg.TEXT_MAX - len(top) - 10
    err_part = pre("Errors (.err)", err_tail, room // 2 if out_tail.strip() else room) if failed and err_tail else ""
    out_part = pre("Output", out_tail, room - len(err_part))
    if not failed and err_tail.strip() and not out_tail.strip():
        out_part = pre("Output (.err)", err_tail, room)
    return top + out_part + err_part


def collect(job, run, n_lines, max_plots=None):
    """-> (end of .out, end of .err, [plot paths]) of a job (dict with out, err, wd, start, end)."""
    if not job.get("out"):
        return "", "", []
    ok, text, _ = run(gather_script(job["out"], job.get("err"), job.get("wd"), job.get("start"), job.get("end"),
                                    max(n_lines, 1)))
    return parse_gather(text, job.get("wd"), max_plots) if ok else ("", "", [])


def send_plots(sec, run, plots, silent=True):
    """-> how many were sent."""
    photos, docs = [], []
    for p in plots:
        data = fetch(run, p, tg.FILE_MAX)
        if not data:
            continue
        name = os.path.basename(p)
        ph = as_photo(name, data)
        if ph:
            photos.append((ph[0], ph[1], name))
        if name.lower().endswith(".pdf") or not ph:
            docs.append((name, data))
    if photos:
        tg.send_photos(sec, photos, silent=silent)
    for name, data in docs:
        tg.send_file(sec, name, data, silent=silent)
    return len(photos) + len(docs)


def send_logs(sec, run, job, with_err, silent=True):
    """The whole log (its last 20 MB) as a file; with_err: also the .err if it is another file."""
    n = 0
    for key in dict.fromkeys(x for x in (job.get("out"), job.get("err") if with_err else None) if x):
        data = fetch(run, key, LOG_MAX, tail=True)
        if data:
            name = re.sub(r"[^\w.+-]", "_", os.path.basename(key)) or "log.txt"
            if not os.path.splitext(name)[1]:
                name += ".txt"
            tg.send_file(sec, name, data, caption=f"{job['title']} · {job['where']}", silent=silent)
            n += 1
    return n


def send_report(job, run):
    """job: dict(title, where, state, failed, lines=[…], out, err, wd, start, end, buttons=[[(label, data)]])
    -> None, or the error text."""
    sec = tg.load_secret()
    if not tg.ready(sec):
        return None
    silent = quiet_now()
    try:
        out_tail, err_tail, plots = collect(job, run, S["tg_tail"])
        if not S["tg_tail"]:
            out_tail = err_tail = ""
        tg.send_text(sec, message(f"{icon(job['state'])} <b>{html.escape(job['title'])}</b>: {html.escape(job['state'])}",
                                  job.get("lines", []), out_tail, err_tail, job["failed"]), silent=silent,
                     buttons=job.get("buttons"))
        if S["tg_plots"] and plots:
            send_plots(sec, run, plots)
        if S["tg_log"]:
            send_logs(sec, run, job, job["failed"])
    except tg.TelegramError as e:
        return str(e)
    return None


def array_lines(tasks):
    """tasks: [(task id, end text)] -> 'tasks: 48 ok, 2 error 1 (17, 31)' style lines."""
    count = {}
    for _, t in tasks:
        count[t] = count.get(t, 0) + 1
    lines = [f"{len(tasks)} tasks: " + ", ".join(f"{n} {t}" for t, n in sorted(count.items(), key=lambda x: -x[1]))]
    bad = [jid.split("_", 1)[1] for jid, t in tasks if is_error(t)]
    if bad:
        lines.append("Failed: " + ", ".join(bad[:40]) + (" …" if len(bad) > 40 else ""))
    return lines


def duration_line(elapsed, limit=None):
    if elapsed is None:
        return ""
    return f"Time: {fmt_dt(elapsed)}" + (f" of {fmt_dt(limit)}" if limit else "")
