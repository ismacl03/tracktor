"""Disk space on a cluster: your areas, found by themselves (home, the usual variables such as $SCRATCH or $WORK,
folders named after your user at the top of a disk or one level below it, and the folders you add in Settings), with
the quota where there is one (quota; Lustre's lfs quota per project or user; GPFS's mmlsquota) and, where there is
none, what you use (du, slow: read every few hours) and how full the disk is.  No Qt here."""
import shlex, time

STORAGE_EVERY = 1800        # s between reads (space changes slowly)
DU_EVERY = 6 * 3600         # s between du runs (they can take a minute)
WARN_PCT = 90               # warn when an area with a limit is this full
DISK_WARN_PCT = 95          # … or the disk of an area without one
# variables that point to your areas on common clusters ($STORE, $LUSTRE: CESGA; $PROJECT, $DATA…: elsewhere)
ENV_AREAS = [("HOME", "Home"), ("WORK", "Work"), ("WORKDIR", "Work"), ("SCRATCH", "Scratch"), ("SCRATCHDIR", "Scratch"),
             ("STORE", "Store"), ("LUSTRE", "Lustre"), ("PROJECT", "Project"), ("PROJECTS", "Project"),
             ("DATA", "Data"), ("FSTORE", "Store"), ("GROUP", "Group")]
SKIP_MOUNTS = ("/", "/boot", "/boot/efi", "/tmp", "/var", "/opt", "/usr")
LOCAL_FS = ("nfs", "nfs4", "lustre", "gpfs", "beegfs", "cephfs", "xfs", "ext4", "ext3", "zfs", "btrfs")


def storage_script(du=False, extra=()):
    """Bash that prints, for each of your areas, @@DIR label|path|source|type|size|used|avail|mount (kB; df of its
    disk), then its Lustre quota (@@LFS project / @@LFS user) and, with du, @@DU kB; then @@QUOTA (`quota -w`) and
    @@GPFS (`mmlsquota`, where there is GPFS).  extra: more folders (absolute, or ~/…)."""
    env = " ".join(f"{v}:{label}" for v, label in ENV_AREAS)
    extra = " ".join(shlex.quote(x.strip()) for x in extra if x.strip())
    skip = " ".join(SKIP_MOUNTS)
    fs = "|".join(LOCAL_FS)
    return rf"""u=${{USER:-$(id -un)}}; seen=" "
area() {{
  d=$(cd "$2" 2>/dev/null && pwd -P) || return 0
  case "$seen" in *" $d "*) return 0;; esac; seen="$seen$d "
  read -r src typ size used avail pct mnt <<< "$(LC_ALL=C df -PTk "$d" 2>/dev/null | tail -1)"
  [ -n "$mnt" ] || return 0
  echo "@@DIR $1|$d|$src|$typ|$size|$used|$avail|$mnt"
  if [ "$typ" = lustre ] && command -v lfs >/dev/null 2>&1; then
    p=$(lfs project -d "$d" 2>/dev/null | awk '{{print $1}}')
    case "$p" in ''|0|*[!0-9]*) ;; *) echo "@@LFS project"; timeout 20 lfs quota -p "$p" "$d" 2>/dev/null;; esac
    echo "@@LFS user"; timeout 20 lfs quota -u "$u" "$d" 2>/dev/null
  elif [ "{int(du)}" = 1 ]; then
    echo "@@DU $(timeout 60 du -skx "$d" 2>/dev/null | cut -f1)"
  fi
}}
for x in {extra}; do o=$x; case "$x" in "~"*) x="$HOME${{x#\~}}";; esac; area "$o" "$x"; done
for vl in {env}; do v=${{vl%%:*}}; [ -n "${{!v}}" ] && area "${{vl#*:}}" "${{!v}}"; done
gpfs=0
while read -r typ mnt; do
  case " {skip} " in *" $mnt "*) continue;; esac
  [ "$typ" = gpfs ] && gpfs=1
  case "$typ" in {fs})
    [ -d "$mnt/$u" ] && area "$mnt" "$mnt/$u"
    while IFS= read -r d; do area "$mnt" "$d"; done < <(timeout 10 bash -c \
      'shopt -s nullglob; for d in "$1"/*/"$2"; do [ -d "$d" ] && echo "$d"; done' _ "$mnt" "$u" 2>/dev/null | head -5);;
  esac
done < <(LC_ALL=C df -PTk 2>/dev/null | awk 'NR>1 {{print $2, $7}}')
echo "@@QUOTA"; LC_ALL=C timeout 30 quota -w 2>/dev/null
if [ $gpfs = 1 ] && command -v mmlsquota >/dev/null 2>&1; then echo "@@GPFS"; LC_ALL=C timeout 30 mmlsquota --block-size K 2>/dev/null; fi
echo "@@END"
"""


def _num(s):
    try:
        return float(s.rstrip("*"))
    except ValueError:
        return None


def _lfs(lines):
    """lfs quota output -> (used kB, quota kB, limit kB) or None.  The numbers may be on the line after the
    filesystem (it wraps when the path is long)."""
    words = " ".join(l for l in lines if l.strip() and not l.lstrip().startswith(("Disk quotas", "Filesystem",
                                                                                  "uid ", "gid ", "prj "))).split()
    nums = [_num(w) for w in words[1:4]]
    return tuple(nums) if len(nums) == 3 and None not in nums else None


def parse_storage(out):
    """storage_script's output -> [area]: label, path, mount, fs (type), source, disk_kb, disk_used_kb, disk_free_kb,
    used_kb (None if unknown), quota_kb, limit_kb (0 if none), how ('quota', 'lfs project', 'lfs user', 'du' or
    '')."""
    areas, cur, block, quota, gpfs = [], None, None, {}, {}
    for l in out.splitlines():
        if l.startswith("@@DIR "):
            f = l[6:].split("|")
            if len(f) < 8:
                cur = None; continue
            cur = dict(label=f[0], path=f[1], source=f[2], fs=f[3], disk_kb=_num(f[4]) or 0,
                       disk_used_kb=_num(f[5]) or 0, disk_free_kb=_num(f[6]) or 0, mount=f[7],
                       used_kb=None, quota_kb=0, limit_kb=0, how="")
            areas.append(cur); block = None
        elif l.startswith("@@LFS "):
            block = (l[6:].strip(), [])
            if cur is not None:
                cur.setdefault("_lfs", []).append(block)
        elif l.startswith("@@DU "):
            if cur is not None and _num(l[5:].strip() or "x") is not None:
                cur.update(used_kb=_num(l[5:].strip()), how="du")
            block = None
        elif l.startswith("@@QUOTA"):
            block, cur = ("quota", []), None
        elif l.startswith("@@GPFS"):
            block, cur = ("gpfs", []), None
        elif l.startswith("@@END"):
            break
        elif block is not None:
            block[1].append(l)
            if block[0] == "quota":
                t = l.split()
                if len(t) >= 4 and t[0] not in ("Filesystem", "Disk") and None not in [_num(x) for x in t[1:4]]:
                    quota[t[0]] = [_num(x) for x in t[1:4]]
            elif block[0] == "gpfs":
                _gpfs_line(l, gpfs)
    for a in areas:
        lfs = {how: _lfs(lines) for how, lines in a.pop("_lfs", [])}
        for how in ("project", "user"):                 # a quota set for your project wins over the user's
            q = lfs.get(how)
            if q and (q[1] or q[2]):
                a.update(used_kb=q[0], quota_kb=q[1], limit_kb=q[2], how=f"lfs {how}")
                break
        else:
            q = lfs.get("user") or lfs.get("project")
            if q:
                a.update(used_kb=q[0], how="lfs user")
        q = quota.get(a["source"]) or quota.get(a["mount"])
        if q and (q[1] or q[2]):
            a.update(used_kb=q[0], quota_kb=q[1], limit_kb=q[2], how="quota")
        q = gpfs.get(a["source"].rsplit("/", 1)[-1]) if a["fs"] == "gpfs" else None
        if q and a["how"] != "quota":
            a.update(used_kb=q[1], quota_kb=q[2], limit_kb=q[3], how=f"mmlsquota {q[0].lower()}")
    return areas


def _gpfs_line(l, out):
    """One line of mmlsquota --block-size K ('fs [fileset] USR|GRP|FILESET used quota limit in_doubt grace | files…')
    -> out[fs] = (type, used, quota, limit): the user's quota with a limit, else the fileset's, else the group's."""
    t = l.split("|")[0].split()
    k = next((i for i, w in enumerate(t) if w in ("USR", "GRP", "FILESET")), None)
    if k is None or len(t) < k + 4 or None in [_num(x) for x in t[k + 1:k + 4]]:
        return
    used, quota, limit = (_num(x) for x in t[k + 1:k + 4])
    rank = {"USR": 0, "FILESET": 1, "GRP": 2}
    old = out.get(t[0])
    if (quota or limit) and (old is None or not (old[2] or old[3]) or rank[t[k]] < rank[old[0]]):
        out[t[0]] = (t[k], used, quota, limit)
    elif old is None:
        out[t[0]] = (t[k], used, quota, limit)


def limit_of(a):
    """The limit that counts (kB): the quota (soft limit) if set, else the hard limit, else 0."""
    return a["quota_kb"] or a["limit_kb"]


def fullness(a):
    """-> (percent, of what): of your limit, or of the disk when there is none."""
    lim = limit_of(a)
    if lim and a["used_kb"] is not None:
        return 100 * a["used_kb"] / lim, "limit"
    return (100 * a["disk_used_kb"] / a["disk_kb"] if a["disk_kb"] else 0.0), "disk"


def warnings(areas):
    """[(key, text)] of the areas that are nearly full: with a limit, ≥ WARN_PCT of it; without, the disk ≥
    DISK_WARN_PCT."""
    out = []
    for a in areas:
        pct, of = fullness(a)
        if (of == "limit" and pct >= WARN_PCT) or (of == "disk" and pct >= DISK_WARN_PCT):
            what = (f"{fmt_kb(a['used_kb'])} of {fmt_kb(limit_of(a))}" if of == "limit"
                    else f"the disk is {pct:.0f} % full, {fmt_kb(a['disk_free_kb'])} free")
            out.append((a["path"], f"{a['label']} ({a['path']}): {pct:.0f} % — {what}"))
    return out


def fmt_kb(kb):
    """kB -> '512 kB', '17.1 GB', '1.2 TB'."""
    if kb is None:
        return "—"
    for unit, size in (("PB", 1024 ** 4), ("TB", 1024 ** 3), ("GB", 1024 ** 2), ("MB", 1024)):
        if kb >= size:
            v = kb / size
            return f"{v:.1f} {unit}" if v < 100 else f"{v:.0f} {unit}"
    return f"{kb:.0f} kB"


def keep_du(areas, old, now=None):
    """Areas without a du this time (du is only run every DU_EVERY) keep the last one read.  old: {path: (kB, t)}
    -> the updated dict."""
    now = now or time.time()
    old = dict(old)
    for a in areas:
        if a["how"] == "du":
            old[a["path"]] = (a["used_kb"], now)
        elif a["used_kb"] is None and a["path"] in old:
            a.update(used_kb=old[a["path"]][0], how="du")
    return old
