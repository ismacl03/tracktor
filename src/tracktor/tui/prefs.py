"""What the terminal interface keeps between runs, in ~/.config/tracktor/tui.json: its language, whether the welcome
box opens at start and the keys changed in Controls.  The window's settings stay in
settings.json (config.py): the window saves all of them at once, so it would drop keys it does not know."""
import json, os

from .. import config
from .keys import Keymap
from .lang import LANGUAGES, system_language


def prefs_file():
    return os.path.join(config.CONF_DIR, "tui.json")


def load_prefs():
    """-> {"language": "en" | "es", "welcome": bool, "keys": {command: key}} (what is missing or
    wrong: the default; the language by default is the system's)."""
    prefs = {"language": system_language(), "welcome": True, "keys": {}}
    try:
        with open(prefs_file()) as f:
            got = json.load(f)
    except (OSError, ValueError):
        return prefs
    if not isinstance(got, dict):
        return prefs
    if got.get("language") in LANGUAGES:
        prefs["language"] = got["language"]
    if isinstance(got.get("welcome"), bool):
        prefs["welcome"] = got["welcome"]
    if isinstance(got.get("keys"), dict):
        prefs["keys"] = Keymap(got["keys"]).custom
    return prefs


def save_prefs(prefs):
    os.makedirs(config.CONF_DIR, exist_ok=True)
    path = prefs_file()
    with open(path + ".tmp", "w") as f:
        json.dump(prefs, f, indent=1, ensure_ascii=False)
    os.replace(path + ".tmp", path)
