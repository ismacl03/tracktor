#!/bin/bash
# Install Tracktor for the current user (no root needed):
#   ~/.local/bin/{track,tracktor}, the icons, and a "Tracktor" launcher in the application menu (and on the desktop).
# Usage:  ./install.sh [extra folders to watch ...]
#   e.g.  ./install.sh ~/projects/foo/.jobs      (a project whose own track wrapper writes to .jobs)
# Run it again after `git pull` to update.
set -e
here="$(cd "$(dirname "$0")" && pwd)"

if ! python3 -c "import PyQt6.QtWidgets" 2>/dev/null; then
  echo "Tracktor needs PyQt6 for the system python3.  Install it with your package manager, e.g.:"
  echo "  Debian/Ubuntu:  sudo apt install python3-pyqt6"
  echo "  Fedora:         sudo dnf install python3-pyqt6"
  echo "  Arch:           sudo pacman -S python-pyqt6"
  echo "  (or:            python3 -m pip install --user PyQt6)"
  exit 1
fi

mkdir -p ~/.local/bin ~/.local/state/tracktor ~/.config/tracktor ~/.local/share/applications \
         ~/.local/share/tracktor/icons ~/.local/share/tracktor/lib ~/.local/share/icons/hicolor/scalable/apps
# track is only replaced when it changed (running jobs are executing it)
cmp -s "$here/track" ~/.local/bin/track || install -m 755 "$here/track" ~/.local/bin/
install -m 755 "$here/tracktor" ~/.local/bin/
# the program itself: the tracktor package (the launcher in ~/.local/bin finds it there)
rm -rf ~/.local/share/tracktor/lib/tracktor.new
cp -r "$here/src/tracktor" ~/.local/share/tracktor/lib/tracktor.new
find ~/.local/share/tracktor/lib/tracktor.new -name __pycache__ -prune -exec rm -rf {} +
rm -rf ~/.local/share/tracktor/lib/tracktor
mv ~/.local/share/tracktor/lib/tracktor.new ~/.local/share/tracktor/lib/tracktor
# where this copy comes from (commit, branch, repository), for the update check
python3 - "$here" > ~/.local/share/tracktor/install.json <<'PY'
import json, subprocess, sys, time
here = sys.argv[1]
def git(*args):
    try:
        return subprocess.run(["git", "-C", here, *args], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""
print(json.dumps(dict(repo=here, commit=git("rev-parse", "HEAD"), branch=git("rev-parse", "--abbrev-ref", "HEAD"),
                      remote=git("remote", "get-url", "origin"), installed=int(time.time()))))
PY
install -m 644 "$here"/icons/*.svg ~/.local/share/tracktor/icons/
install -m 644 "$here/icons/tracktor.svg" ~/.local/share/icons/hicolor/scalable/apps/tracktor.svg

# extra folders watched by Tracktor (one per line in ~/.config/tracktor/dirs)
touch ~/.config/tracktor/dirs
for extra in "$@"; do
  extra=$(realpath -m "$extra")
  grep -qxF "$extra" ~/.config/tracktor/dirs || echo "$extra" >> ~/.config/tracktor/dirs
done

cat > ~/.local/share/applications/tracktor.desktop <<DESK
[Desktop Entry]
Type=Application
Name=Tracktor
GenericName=Job monitor
Comment=Watch local jobs and Slurm cluster jobs
Exec=$HOME/.local/bin/tracktor
Icon=tracktor
Terminal=false
Categories=Utility;Monitor;
StartupWMClass=tracktor
DESK
desk=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
if [ -d "$desk" ]; then
  cp ~/.local/share/applications/tracktor.desktop "$desk/"; chmod +x "$desk/tracktor.desktop"
fi
command -v update-desktop-database >/dev/null && update-desktop-database ~/.local/share/applications 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q ~/.local/share/icons/hicolor 2>/dev/null || true

echo "Installed: track and tracktor in ~/.local/bin, and a 'Tracktor' launcher in the application menu${desk:+ and on $desk}."
echo "Watched folders: ~/.local/state/tracktor $(paste -sd' ' ~/.config/tracktor/dirs)"
command -v notify-send >/dev/null || echo "Tip: install notify-send (libnotify) for desktop notifications."
# Textual, for tracktor --tui (without it the terminal interface uses curses): if the system's python3 cannot import it,
# it goes into Tracktor's own Python environment, ~/.local/share/tracktor/venv, which tracktor --tui then uses (it
# also sees the system's packages).  With the system's python3, by uv if there is one, else by python3 -m venv and pip.
# Last, and with a time limit: with a slow network, Tracktor itself is already installed.
textual_env() {
  local limit=; command -v timeout >/dev/null && limit="timeout 120"      # (macOS has no timeout)
  local venv=~/.local/share/tracktor/venv textual="textual>=8,<9"
  python3 -c "import textual" 2>/dev/null && return 0
  [ -x "$venv/bin/python" ] && "$venv/bin/python" -c "import textual" 2>/dev/null && return 0
  echo "Installing Textual (for tracktor --tui) in $venv ..."
  if command -v uv >/dev/null; then
    uv venv -q --allow-existing --system-site-packages --python "$(command -v python3)" "$venv" &&
      $limit uv pip install -q --python "$venv/bin/python" "$textual"
  else
    python3 -m venv --system-site-packages "$venv" && $limit "$venv/bin/python" -m pip install -q "$textual"
  fi
}
textual_ok=1
textual_env || textual_ok=
[ -n "$textual_ok" ] || echo "Tip: Textual could not be installed (no network, or a slow one? no python3-venv?): tracktor --tui" \
  "works with curses; run ./install.sh again to retry, or install python3-textual."
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "NOTE: add ~/.local/bin to your PATH";; esac
