"""Paths, settings (⚙ dialog and per cluster), file types of the Scripts tab, clusters.json."""
import copy, json, os, re, time


APP = "Tracktor"
CONF_DIR = os.path.expanduser("~/.config/tracktor")
SETTINGS_FILE = os.path.join(CONF_DIR, "settings.json")
CLUSTERS_FILE = os.path.join(CONF_DIR, "clusters.json")
STATE_DIR = os.environ.get("TRACKTOR_DIR", os.path.expanduser("~/.local/state/tracktor"))
CTRL_DIR = os.path.expanduser("~/.cache/tracktor/ssh")
SSH = os.environ.get("TRACKTOR_SSH", "ssh")

DATE_FORMATS = ["dd/mm/yy", "dd/mm/yyyy", "dd-mm-yy", "dd.mm.yy", "yyyy-mm-dd", "mm/dd/yy"]

# Settings (⚙ button; saved in ~/.config/tracktor/settings.json).  key: (default, label, min, max, unit), or
# (default, label) for a checkbox, (default, label, [choices]) for a drop-down, or (default, label, "what to
# type") for a list of names in a text
DEFAULTS = {
    "date_fmt": ("dd/mm/yy", "Date format", DATE_FORMATS),
    "local_every": (2, "Local refresh interval", 1, 60, "s"),
    "tail_kb": (400, "Amount of log shown (end of file)", 50, 20000, "KB"),
    "log_font": (10, "Log font size", 6, 24, "pt"),
    "show_pending": (True, "Show queued cluster jobs (PENDING)"),
    "show_gpus": (True, "Show on which node and GPU(s) each cluster job runs (also in the queue of the status panel)"),
    "wrap_log": (False, "Wrap long log lines"),
    "log_split": (False, "Cluster jobs: show the output (.out) in the upper half of the viewer and the errors (.err) "
                         "in the lower half, instead of one at a time with two buttons"),
    "plots_first": ("", "Plots shown first", "names as in the log, separated by commas (F, loss, Energy); empty: "
                                             "automatic"),
    "plots_hide": ("", "Plots never shown", "names as in the log, separated by commas (lr, |g|)"),
    "plots_scale": ("automatic", "Vertical scale of the plots", ["automatic", "linear"]),
    "plots_open": (False, "Open the logs on their plots, if they have any"),
    "plots_cols": (1, "Plots in the window", 1, 4, "per row"),
    "notify_local": (True, "Notify when a local job finishes"),
    "notify_cluster": (True, "Notify when a cluster job finishes"),
    "notify_ok": (True, "Also notify jobs that finish fine (otherwise only errors)"),
    "notify_start": (True, "Notify when a cluster job starts (goes from PD to R)"),
    "tg_cluster": (True, "Cluster jobs that finish"),
    "tg_local": (True, "Local jobs that finish (started with track)"),
    "tg_ok": (True, "Also jobs that finish fine (otherwise only errors, timeouts, out of memory…)"),
    "tg_min_min": (5, "Only if they lasted at least (errors: always)", 0, 1440, "min"),
    "tg_tail": (30, "Lines of the log in the message", 0, 200, "lines"),
    "tg_log": (True, "Attach the whole log (and the .err of failed jobs)"),
    "tg_plots": (True, "Send the plots the job made (see «Which plots» above)"),
    "tg_max_plots": (5, "At most", 0, 30, "plots"),
    "tg_quiet": (True, "Without sound from 23:00 to 8:00"),
    "tg_commands": (True, "Answer the commands sent to the bot (/running, /log, /usage…; only from your chat)"),
    "update_check": (True, "Check once a day whether there is a newer Tracktor on GitHub (it only asks GitHub for the "
                           "latest version; updating is up to you)"),
    "tray": (True, "When the window is closed, keep running in the system tray (and keep notifying)"),
    "tray_notice": (True, "Every time the window is closed, show a reminder that Tracktor keeps running"),
    "close_on_exit": (False, "When quitting, also close the cluster connections (nothing is left in the background; "
                             "you will have to log in again)"),
}
S = {k: v[0] for k, v in DEFAULTS.items()}

# Settings of each cluster (saved in clusters.json).  key: (default, label, min, max, unit, tooltip)
CLUSTER_SETTINGS = {
    "every": (60, "Poll its jobs every", 10, 3600, "s",
              "How often squeue/sacct are queried over SSH for your jobs.  Very often loads the login node."),
    "cluster_log_every": (10, "Refresh the log of a running job every", 3, 600, "s",
                          "How often the log you are looking at is re-read while the job runs."),
    "hist_days": (7, "Days of history", 1, 90, "days", "How far back finished jobs are listed in History."),
    "persist_hours": (9, "Keep the connection open after «Connect…» for", 1, 24 * 30, "h",
                      "Only for clusters where you log in by hand (password / 2FA): how long the SSH connection "
                      "stays open without activity (in hours or days, up to 30 days)."),
    "info_every": (60, "Refresh its status panel every", 10, 3600, "s",
                   "How often the cluster status panel (right-click the cluster > Show cluster status) is "
                   "refreshed, only while it is open."),
}


# Sections of the settings (the dialog's left sidebar, the terminal's Settings): their settings in order; "@…" is a
# heading between them (desktop notifications, Telegram)
SECTIONS = [
    ("General", ["tray", "tray_notice", "update_check", "date_fmt", "log_font", "wrap_log", "tail_kb"]),
    ("Local", ["local_every"]),
    ("Clusters", ["show_pending", "show_gpus", "log_split", "close_on_exit"]),
    ("Plots", ["plots_first", "plots_hide", "plots_scale", "plots_open", "plots_cols"]),
    ("Notifications", ["@desktop", "notify_local", "notify_cluster", "notify_ok", "notify_start", "@telegram",
                       "tg_cluster", "tg_local", "tg_ok", "tg_min_min", "tg_tail", "tg_log", "tg_plots", "tg_max_plots",
                       "tg_quiet", "tg_commands"]),
]

# columns of the cluster status panel (each cluster can hide some: Settings > Clusters)
INFO_COLS = ["Partition", "Time limit", "Idle nodes", "Down", "Free CPUs", "Free GPUs", "Free mem", "All R/PD",
             "Mine R/PD"]
QUEUE_COLS = ["Job ID", "User", "Partition", "Name", "State", "Time", "Limit", "Nodes", "CPUs", "Mem", "GPUs",
              "Nodes / reason"]


def cset(c, k):
    """A setting of one cluster (old versions had some of them global: that value is used as the default)."""
    v = c.get(k) if c else None
    return int(v) if v is not None else int(S.get(k, CLUSTER_SETTINGS[k][0]))


def fmt_hours(h):
    """9 -> '9 h';  48 -> '2 days';  30 -> '1 day 6 h'."""
    d, h = divmod(int(h), 24)
    return " ".join(x for x in (f"{d} day{'s' * (d != 1)}" if d else "", f"{h} h" if h or not d else "") if x)


def split_names(text):
    """"F, loss,, F" -> ["F", "loss"]."""
    return list(dict.fromkeys(x.strip() for x in text.split(",") if x.strip()))


_settings_base = dict(S)      # the settings as this process last read or wrote them (see save_settings)


def load_settings():
    global _settings_base
    try:
        with open(SETTINGS_FILE) as f:
            S.update({k: v for k, v in json.load(f).items() if k in DEFAULTS and type(v) is type(DEFAULTS[k][0])})
    except (OSError, ValueError):
        pass
    for k, d in DEFAULTS.items():     # numeric values within their range, choices among the allowed ones
        if isinstance(d[0], str):
            if isinstance(d[2], list) and S[k] not in d[2]:
                S[k] = d[0]
        elif not isinstance(d[0], bool):
            S[k] = min(max(S[k], d[2]), d[3])
    _settings_base = dict(S)


def _strf(fmt):
    return fmt.replace("yyyy", "%Y").replace("yy", "%y").replace("dd", "%d").replace("mm", "%m")


def date_str(t, with_time=False):
    """Epoch -> date in the format chosen in Settings (dd/mm/yy by default), with the time if asked."""
    return time.strftime(_strf(S["date_fmt"]) + (" %H:%M" if with_time else ""), time.localtime(t))


def month_str(t):
    """Epoch -> its month in the chosen format without the day (mm/yy, yyyy-mm…)."""
    parts = re.split(r"([/.-])", S["date_fmt"])
    i = parts.index("dd")
    if i + 1 < len(parts):
        del parts[i:i + 2]            # the day and the separator after it
    else:
        del parts[i - 1:i + 1]        # the separator before it and the day
    return time.strftime(_strf("".join(parts)), time.localtime(t))


def qt_date_fmt():
    """The chosen format for Qt's date widgets."""
    return S["date_fmt"].replace("mm", "MM")


def save_settings():
    """Save what this process changed since it last read or wrote the file, on top of what the file has now: the window
    and the terminal can be open at once, and neither must undo what the other saved."""
    global _settings_base
    changed = {k: v for k, v in S.items() if _settings_base.get(k) != v}
    load_settings()
    S.update(changed)
    _settings_base = dict(S)
    os.makedirs(CONF_DIR, exist_ok=True)
    with open(SETTINGS_FILE + ".tmp", "w") as f:
        json.dump(S, f, indent=1)
    os.replace(SETTINGS_FILE + ".tmp", SETTINGS_FILE)


def tail_bytes():
    return S["tail_kb"] * 1000


# ───────────────────────────── clusters (Slurm over SSH) ─────────────────────────────
class ClusterList(list):
    """The clusters as load_clusters() read them; `base` is a copy of how they were when this list was last read or
    saved, so that save_clusters() can tell what has been changed in it."""

    def __init__(self, clusters=()):
        super().__init__(clusters)
        self.base = copy.deepcopy(list(self))


def _read_clusters():
    """-> the clusters in the file, or None if there is no file or it cannot be read."""
    try:
        with open(CLUSTERS_FILE) as f:
            return [c for c in json.load(f) if c.get("name") and c.get("host")]
    except (OSError, ValueError):
        return None


def load_clusters():
    return ClusterList(_read_clusters() or [])


def _merge_cluster(old, new, now):
    """Put in `now` (a cluster in the file) what changed from `old` to `new`."""
    for k in old.keys() | new.keys():
        if old.get(k) == new.get(k) and (k in old) == (k in new):
            continue
        if k not in new:
            now.pop(k, None)
        elif k == "hidden":       # jobs taken out of the history: those hidden meanwhile by the other one stay hidden
            before, after = old.get(k, []), new[k]
            kept = [i for i in now.get(k, []) if i not in before or i in after]
            now[k] = kept + [i for i in after if i not in before and i not in kept]
        else:
            now[k] = copy.deepcopy(new[k])


def merge_clusters(base, mine, now):
    """What the file must have: `now` (what it has) with the changes made from `base` to `mine`.  Clusters added,
    removed or edited meanwhile by another Tracktor are left as they are."""
    before, after = {c["name"]: c for c in base}, {c["name"]: c for c in mine}
    renamed = {}
    if len(base) == len(mine):
        renamed = {b["name"]: m["name"] for b, m in zip(base, mine)
                   if b["name"] not in after and m["name"] not in before}
    out = []
    for c in now:
        name = renamed.get(c["name"], c["name"])
        if c["name"] in before:
            if name not in after:
                continue                              # removed here
            _merge_cluster(before[c["name"]], after[name], c)
        elif c["name"] in after:                      # added in both: this one, saved last
            c = after[name]
        out.append(c)
    there = {c["name"] for c in out}
    return out + [c for c in mine if c["name"] not in there and c["name"] not in before
                  and c["name"] not in renamed.values()]


def save_clusters(clusters):
    """Save the clusters.  Of a list read with load_clusters(), only what was changed in it is written, on top of
    what the file has now (the window and the terminal can be open at once)."""
    os.makedirs(CONF_DIR, exist_ok=True)
    now = _read_clusters() if isinstance(clusters, ClusterList) else None
    out = clusters if now is None else merge_clusters(clusters.base, clusters, now)
    tmp = CLUSTERS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    os.replace(tmp, CLUSTERS_FILE)
    if isinstance(clusters, ClusterList):
        clusters.base = copy.deepcopy(list(clusters))


def change_clusters(clusters, change):
    """Do change(cluster) to every cluster, here and in the file (whatever each of them has now)."""
    fresh = load_clusters()
    for c in [*clusters, *getattr(clusters, "base", ()), *fresh]:
        change(c)
    save_clusters(fresh)


CLUSTER_EVERY_DEFAULT = 60           # s between queries to a cluster (can be changed per cluster)
CLUSTER_INFO_EVERY_DEFAULT = 60      # s between refreshes of the cluster status panel (per cluster)


# ───────────────────────────── batch scripts on the clusters (status panel > "Scripts") ─────────────────────────────
# File types listed, by category (editable in "Folders and file types…"; saved in ~/.config/tracktor/file_types.json).
# run: "sbatch" (submit it), "bash" (run it on the login node), "" (only open / edit).  Any listed file with #SBATCH
# lines goes to the "sbatch" category whatever its extension.
FILE_TYPES_FILE = os.path.join(CONF_DIR, "file_types.json")
FILE_TYPES_DEFAULT = [
    {"name": "Slurm", "exts": ".slurm .sbatch .job", "run": "sbatch"},
    {"name": "Bash", "exts": ".sh .bash", "run": "bash"},
    {"name": "Config", "exts": ".yaml .yml .toml .json .ini .cfg .conf", "run": ""},
]
RUN_ACTIONS = {"sbatch": "Submit (sbatch)", "bash": "Run (bash, login node)", "": "Only open / edit"}
BASH_TIMEOUT = 600          # s a bash script run from Tracktor may last
FILE_TYPES = [dict(t) for t in FILE_TYPES_DEFAULT]


def load_file_types():
    try:
        with open(FILE_TYPES_FILE) as f:
            got = [dict(name=str(t["name"]), exts=str(t["exts"]), run=t.get("run", "") if t.get("run") in RUN_ACTIONS
                        else "") for t in json.load(f) if t.get("name") and t.get("exts")]
        FILE_TYPES[:] = got or FILE_TYPES[:]
    except (OSError, ValueError, TypeError, KeyError):
        pass


def save_file_types(types):
    FILE_TYPES[:] = types
    os.makedirs(CONF_DIR, exist_ok=True)
    with open(FILE_TYPES_FILE + ".tmp", "w") as f:
        json.dump(types, f, indent=1, ensure_ascii=False)
    os.replace(FILE_TYPES_FILE + ".tmp", FILE_TYPES_FILE)


def type_exts(t):
    """".yaml yml *.toml" -> [".yaml", ".yml", ".toml"] (only safe characters)."""
    out = []
    for e in t["exts"].replace(",", " ").split():
        e = "." + e.lstrip("*").lstrip(".")
        if re.fullmatch(r"\.[A-Za-z0-9_+-]+", e):
            out.append(e)
    return out


def classify(rel, has_sbatch):
    """-> the category (dict of FILE_TYPES) of a file, or None."""
    if has_sbatch:
        t = next((t for t in FILE_TYPES if t["run"] == "sbatch"), None)
        if t:
            return t
    low = rel.lower()
    return next((t for t in FILE_TYPES if any(low.endswith(e.lower()) for e in type_exts(t))), None)
SCRIPT_DEPTH = 3            # how deep the chosen folders are searched (the folders of your jobs: only that folder)
SCRIPT_EDIT_MAX = 64000     # bigger scripts open read-only (a save travels inside one SSH command line)
