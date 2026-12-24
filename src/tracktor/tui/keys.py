"""The keys of the terminal interface, the same with Textual and curses: the commands and their keys (the defaults, or
those chosen in Controls), and the keys that always do the same (moving, Enter, Esc).  A key is written as Textual
names it, short: a character ("q", "?", "K", "["), or "tab", "ctrl+f", "f5", "delete", "insert"."""
import re

# command: (default key, what it does), in the order Controls lists them
COMMANDS = {
    "pane": ("tab", "next pane: jobs → log → progress"),
    "history": ("h", "Running ⇄ History"),
    "menu": ("m", "the actions of the selected line"),
    "search": ("/", "search the history"),
    "filter": ("f", "history: all / errors only / OK only"),
    "sort": ("s", "sort the list by a column"),
    "find": ("ctrl+f", "find in the log"),
    "find_next": ("n", "find: next"),
    "find_prev": ("N", "find: previous"),
    "log_up": ("[", "scroll the log up"),
    "log_down": ("]", "scroll the log down"),
    "log_start": ("{", "the start of the log"),
    "log_end": ("}", "the end of the log (it follows the end again)"),
    "wrap": ("w", "wrap long log lines"),
    "zoom": ("z", "progress: all the epochs / the last half / the last tenth"),
    "chart": ("g", "progress: another chart (when only one fits)"),
    "full": ("F", "progress in full screen: the arrows go from job to job (Esc: back)"),
    "help": ("?", "the keys (Controls)"),
    "quit": ("q", "quit"),
    "out": ("o", "show the output (.out) of a cluster job"),
    "err": ("e", "show the errors (.err) of a cluster job"),
    "terminate": ("k", "terminate a local job (SIGTERM)"),
    "kill": ("K", "kill a local job (SIGKILL)"),
    "cancel": ("c", "cancel a cluster job or a whole array (scancel)"),
    "rerun": ("a", "run a finished local job again"),
    "remove": ("x", "remove from the history (logs kept); on a group: clear its history"),
    "delete": ("X", "remove from the history and delete the logs; on a group: delete its history"),
    "clear_all": ("C", "clear the whole history (logs kept)"),
    "delete_all": ("D", "delete the whole history and the logs"),
    "refresh": ("r", "ask the cluster now (on a cluster's line; elsewhere: every cluster)"),
    "login": ("l", "log in to the cluster (password, 2FA…) in this terminal"),
    "logout": ("L", "close the connection to the cluster"),
}
# The keys that cannot be changed, and what they do (for Controls and the help)
FIXED = [("↑ ↓ PgUp PgDn", "move (Home / End: to the ends) · the log: scroll it · the charts: another job"),
         ("← →", "the log sideways (also from the list) · the charts: another job"),
         ("Enter", "a job: its charts; again: full screen · unfold a group or an array"),
         ("Esc", "close what is open · the menu: settings, controls, language, quit")]
# Keys that cannot be given to a command: the fixed ones, those the terminal itself takes (Ctrl+S / Ctrl+Q stop and
# restart the output, Ctrl+C / Ctrl+Z interrupt or suspend; Ctrl+I, Ctrl+M, Ctrl+H are Tab, Enter and Backspace) and
# the comma (Textual's separator between keys).
RESERVED = {"up", "down", "left", "right", "pageup", "pagedown", "home", "end", "enter", "escape", "backspace",
            "shift+tab", "ctrl+c", "ctrl+z", "ctrl+s", "ctrl+q", "ctrl+i", "ctrl+m", "ctrl+h", "ctrl+j", ","}
NAMED = re.compile(r"tab|delete|insert|f(?:[1-9]|1[0-2])|ctrl\+[a-z]")
LABELS = {"tab": "Tab", "delete": "Del", "insert": "Ins", " ": "Space"}


def allowed(key):
    """Whether a command can have this key."""
    if not isinstance(key, str) or key in RESERVED:
        return False
    return (len(key) == 1 and key.isprintable()) or bool(NAMED.fullmatch(key))


def key_label(key):
    """How a key is shown: "Tab", "Ctrl+F", "F5", "Space", "?"…"""
    if key in LABELS:
        return LABELS[key]
    if key.startswith("ctrl+"):
        return "Ctrl+" + key[5:].upper()
    return key.upper() if len(key) > 1 else key


class Keymap:
    """The key of each command: its default, or the one chosen in Controls (`custom`: {command: key})."""

    def __init__(self, custom=None):
        self.custom = {c: k for c, k in (custom or {}).items() if c in COMMANDS and allowed(k)}
        if len(set(self.keys().values())) < len(COMMANDS):        # two commands on one key: back to the defaults
            self.custom = {}

    def key(self, command):
        return self.custom.get(command, COMMANDS[command][0])

    def keys(self):
        return {c: self.key(c) for c in COMMANDS}

    def command(self, key):
        """The command of a key, or None."""
        return next((c for c in COMMANDS if self.key(c) == key), None)

    def rebind(self, command, key):
        """Give `key` to `command`; the command that had it takes command's old key, so that no key does two things.
        -> that other command, or None.  ValueError for a key that cannot be given (see allowed())."""
        if not allowed(key):
            raise ValueError(key)
        old, other = self.key(command), self.command(key)
        if other == command:
            return None
        self._set(command, key)
        if other:
            self._set(other, old)
        return other

    def _set(self, command, key):
        if key == COMMANDS[command][0]:
            self.custom.pop(command, None)
        else:
            self.custom[command] = key

    def reset(self):
        self.custom = {}
