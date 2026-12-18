"""Is there a newer Tracktor on GitHub, and update to it (git pull in the repository it was installed from, then
install.sh).  No Qt here."""
import json, os, re, subprocess, urllib.error, urllib.request

from . import __version__

INFO_FILE = os.path.expanduser("~/.local/share/tracktor/install.json")    # written by install.sh
CHECK_EVERY = 24 * 3600          # s between checks
DEFAULT_REPO = "ismacl03/tracktor"
BRANCH = "main"                  # what users run; developers on another branch are only told
API = "https://api.github.com/repos/{repo}/compare/{base}...{head}"


class UpdateError(Exception):
    pass


def install_info():
    """-> {repo (folder), commit, branch, remote, installed} of the installed copy, or {} (installed before this
    existed, or by hand)."""
    try:
        with open(INFO_FILE) as f:
            info = json.load(f)
        return info if isinstance(info, dict) else {}
    except (OSError, ValueError):
        return {}


def github_repo(info):
    """'owner/name' from the remote it was cloned from (git@github.com:o/n.git, https://github.com/o/n), else the
    project's own."""
    m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", info.get("remote", ""))
    return m.group(1) if m else DEFAULT_REPO


def check(info, timeout=15):
    """Ask GitHub what is new on BRANCH since the installed commit.  -> dict(new: [(short sha, first line)], files,
    latest (sha), url, diverged), or None when it cannot be told (no commit recorded, or one GitHub does not have:
    a local, unpushed one)."""
    if not info.get("commit"):
        return None
    repo = github_repo(info)
    req = urllib.request.Request(API.format(repo=repo, base=info["commit"], head=BRANCH),
                                 headers={"Accept": "application/vnd.github+json",
                                          "User-Agent": f"tracktor-update-check/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise UpdateError(f"GitHub answered HTTP {e.code}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise UpdateError(f"no connection to GitHub ({getattr(e, 'reason', e)})") from e
    new = [(c["sha"][:7], (c.get("commit", {}).get("message") or "").splitlines()[0] if c.get("commit") else "")
           for c in data.get("commits", [])] if data.get("ahead_by") else []
    return dict(new=new, files=[f.get("filename", "") for f in data.get("files", [])],
                latest=(data.get("commits") or [{}])[-1].get("sha", info["commit"]) if new else info["commit"],
                url=data.get("html_url") or f"https://github.com/{repo}", diverged=data.get("status") == "diverged")


def _git(info, *args, timeout=60):
    return subprocess.run(["git", "-C", info["repo"], *args], capture_output=True, text=True, timeout=timeout)


def updatable(info):
    """-> (True, "") if the update can be done here, else (False, why).  Only a clean clone on BRANCH is pulled, so
    a developer's working copy (another branch, changes not committed) is never touched."""
    repo = info.get("repo") or ""
    if not os.path.isdir(os.path.join(repo, ".git")) or not os.path.isfile(os.path.join(repo, "install.sh")):
        return False, "Tracktor was not installed from a git clone: download the new version and run install.sh."
    try:
        branch = _git(info, "rev-parse", "--abbrev-ref", "HEAD", timeout=10).stdout.strip()
        dirty = _git(info, "status", "--porcelain", "--untracked-files=no", timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"could not run git: {e}"
    if branch != BRANCH:
        return False, f"{repo} is on branch {branch}, not {BRANCH}: update it yourself (git pull, ./install.sh)."
    if dirty:
        return False, f"{repo} has changes not committed: update it yourself (git pull, ./install.sh)."
    return True, ""


def update(info):
    """git pull --ff-only, then install.sh.  -> (ok, output)."""
    out = []
    try:
        for cmd, kw in (((["git", "-C", info["repo"], "pull", "--ff-only", "origin", BRANCH]), {}),
                        ((["bash", os.path.join(info["repo"], "install.sh")]), {"cwd": info["repo"]})):
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL, **kw)
            out.append(f"$ {' '.join(cmd[-3:])}\n{r.stdout}{r.stderr}".strip())
            if r.returncode:
                return False, "\n\n".join(out)
    except (OSError, subprocess.TimeoutExpired) as e:
        out.append(str(e))
        return False, "\n\n".join(out)
    return True, "\n\n".join(out)
