"""Settings in the terminal (Esc > Settings): the window's (config.DEFAULTS in the sections of its dialog, and those of
each cluster) and the terminal's own (language, welcome box), as rows to show and change one at
a time.  Each change is saved at once, on top of what the files hold now (a window may have saved its own since)."""
import copy, os
from dataclasses import dataclass

from .. import config
from ..config import CLUSTER_SETTINGS, DEFAULTS, INFO_COLS, QUEUE_COLS, S, SECTIONS, cset, fmt_hours, split_names
from .lang import LANGUAGES, tr
from .prefs import save_prefs

# Used only by the window (it reads them when it starts): marked so in the list
WINDOW_ONLY = {"tray", "tray_notice", "update_check", "log_font", "log_split", "notify_local", "notify_cluster",
               "notify_ok", "notify_start", "tg_cluster", "tg_local", "tg_ok", "tg_min_min", "tg_tail", "tg_log",
               "tg_plots", "tg_max_plots", "tg_quiet", "tg_commands", "info_every", "queue_hide", "parts_hide",
               "storage_dirs", "plots_open", "plots_cols"}
COLUMNS = {"queue_hide": ("Queue columns", QUEUE_COLS[1:]), "parts_hide": ("Partition columns", INFO_COLS[1:])}
FOLDERS = "Extra storage folders"
# The rows typed as a list, and what to type in them
LISTS = {"names": "", "folders": "folders separated by commas"}
ENABLED_BY = {"tray_notice": ("tray",), "notify_ok": ("notify_local", "notify_cluster"), "tg_max_plots": ("tg_plots",)}
TELEGRAM = ("Telegram: on your phone, with the log and the plots.  The bot is connected in the window (Settings > "
            "Notifications); here, what is sent:")
SAVED = ("Each change is saved at once ({settings}; each cluster's in {clusters}).  A window that is already open "
         "keeps its settings until it starts again.")


@dataclass(frozen=True)
class Row:
    """A line of Settings.  kind: "section", "cluster" (a heading), "note" (text only); "bool", "choice", "number" (a
    setting of DEFAULTS, or of CLUSTER_SETTINGS with `cluster`); "columns" / "folders" (of a cluster); "language",
    "welcome"; "names" (a text of DEFAULTS: names separated by commas); "defaults" (restore them all)."""
    kind: str
    key: str = ""
    cluster: str = ""
    text: str = ""

    def editable(self):
        return self.kind not in ("section", "cluster", "note")


def rows(clusters):
    """All the rows, in the order of the window's dialog, after the terminal's own."""
    out = [Row("section", text="This terminal"), Row("language"), Row("welcome"), Row("note", text=SAVED)]
    for title, keys in SECTIONS:
        out.append(Row("section", text=title))
        if title == "Clusters":
            for c in clusters:
                out.append(Row("cluster", text=c["name"]))
                out += [Row("number", k, c["name"]) for k in CLUSTER_SETTINGS]
                out += [Row("columns", k, c["name"]) for k in COLUMNS] + [Row("folders", "storage_dirs", c["name"])]
            if clusters:
                out.append(Row("cluster", text="All clusters"))
        for k in keys:
            if k == "@desktop":
                out.append(Row("note", text="On this computer (desktop notifications):"))
            elif k == "@telegram":
                out.append(Row("note", text=TELEGRAM))
            else:
                d = DEFAULTS[k]
                out.append(Row("bool" if isinstance(d[0], bool) else "number" if isinstance(d[0], int) else
                               "choice" if isinstance(d[2], list) else "names", k))
    return out + [Row("defaults")]


def cluster_of(clusters, name):
    return next((c for c in clusters if c["name"] == name), {})


def value(row, clusters, prefs):
    """The value of a row now."""
    if row.kind in ("language", "welcome"):
        return prefs[row.kind]
    if row.cluster:
        c = cluster_of(clusters, row.cluster)
        return cset(c, row.key) if row.kind == "number" else list(c.get(row.key, []))
    return split_names(S[row.key]) if row.kind == "names" else S[row.key]


def what_to_type(row):
    """The hint of a row typed as a list."""
    return DEFAULTS[row.key][2] if row.kind == "names" else LISTS[row.kind]


def spec(row):
    """(default, label, min, max, unit) of a number, or the choices of a choice."""
    return CLUSTER_SETTINGS[row.key] if row.cluster else DEFAULTS[row.key]


def enabled(row):
    """Whether a row can be changed now (as in the window: some depend on another one being on)."""
    deps = None if row.cluster else ENABLED_BY.get(row.key)
    return any(S[d] for d in deps) if deps else True


def shown(row, clusters, prefs):
    """A row as text -> (text, styles)."""
    if row.kind in ("section", "cluster", "note"):
        home = os.path.expanduser("~")
        text = (row.text if row.kind == "cluster" and row.text != "All clusters" else
                tr(SAVED, settings=config.SETTINGS_FILE.replace(home, "~"),
                   clusters=config.CLUSTERS_FILE.replace(home, "~")) if row.text == SAVED else tr(row.text))
        return text, ((0, len(text), {"section": "bold", "cluster": "bold", "note": "dim"}[row.kind]),)
    if row.kind == "defaults":
        text = tr("Restore the defaults…")
        return text, ()
    v = value(row, clusters, prefs)
    if row.kind == "language":
        text = f"{tr('Language')}: {LANGUAGES[v]}"
    elif row.kind == "welcome":
        text = f"[{'x' if v else ' '}] {tr('Show the welcome box at start')}"
    elif row.kind == "names":
        text = f"{tr(DEFAULTS[row.key][1])}: " + (", ".join(v) if v else "—")
    elif row.kind == "bool":
        text = f"[{'x' if v else ' '}] {tr(DEFAULTS[row.key][1])}"
    elif row.kind == "choice":
        text = f"{tr(DEFAULTS[row.key][1])}: {tr(v)}"
    elif row.kind == "number":
        unit = spec(row)[4]
        text = f"{tr(spec(row)[1])}: " + (fmt_hours(v) if unit == "h" else f"{v} {tr(unit)}")
    elif row.kind == "columns":
        label, _ = COLUMNS[row.key]
        text = f"{tr(label)}: " + (tr("hidden: {names}", names=", ".join(v)) if v else tr("all shown"))
    else:
        text = f"{tr(FOLDERS)}: " + (", ".join(v) if v else tr("none"))
    styles = []
    if row.key in WINDOW_ONLY:
        tag = "   " + tr("(window)")
        styles.append((len(text), len(text) + len(tag), "dim"))
        text += tag
    if not enabled(row):
        styles = [(0, len(text), "dim")]
    return text, tuple(styles)


def step(row, direction, clusters, prefs):
    """The value one step further (direction +1 / -1): a switch flips, a choice moves to the next one, a number goes
    up or down (more at a time in wide ranges).  None for rows that are edited otherwise."""
    v = value(row, clusters, prefs)
    if row.kind in ("bool", "welcome"):
        return not v
    if row.kind == "language":
        codes = list(LANGUAGES)
        return codes[(codes.index(v) + direction) % len(codes)]
    if row.kind == "choice":
        choices = DEFAULTS[row.key][2]
        return choices[(choices.index(v) + direction) % len(choices)]
    if row.kind == "number":
        lo, hi = spec(row)[2:4]
        size = 1 if hi - lo <= 100 else 10 if hi - lo <= 2000 else 100
        return min(max(v + direction * size, lo), hi)
    return None


def parse(row, text):
    """A value typed for a number (in its range) or for a list (separated by commas).  ValueError with what is
    wrong."""
    if row.kind in LISTS:
        return split_names(text)
    lo, hi = spec(row)[2:4]
    try:
        v = int(text.strip())
    except ValueError:
        raise ValueError(tr("a whole number from {lo} to {hi}", lo=lo, hi=hi)) from None
    if not lo <= v <= hi:
        raise ValueError(tr("a whole number from {lo} to {hi}", lo=lo, hi=hi))
    return v


def save(row, v, clusters, prefs):
    """Keep a new value: in the interface's memory and in its file, written on top of what the file has now."""
    if row.kind in ("language", "welcome"):
        prefs[row.kind] = v
        save_prefs(prefs)
        return
    if row.cluster:
        def change(c):
            if c["name"] == row.cluster:
                c[row.key] = copy.copy(v)
        config.change_clusters(clusters, change)
        return
    config.load_settings()
    S[row.key] = ", ".join(v) if row.kind == "names" else v
    config.save_settings()


def restore_defaults(clusters):
    """As the window's «Restore Defaults»: every setting, and each cluster's (its status panel columns all shown)."""
    config.load_settings()
    S.update({k: d[0] for k, d in DEFAULTS.items()})
    config.save_settings()
    defaults = dict({k: d[0] for k, d in CLUSTER_SETTINGS.items()}, queue_hide=[], parts_hide=[])
    config.change_clusters(clusters, lambda c: c.update(copy.deepcopy(defaults)))
