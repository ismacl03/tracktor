"""Tracktor in a terminal: `tracktor --tui [textual]`.  The jobs, their logs and the actions on them, as in the
window, with the keyboard (and the mouse); no display needed, so it also works over a plain `ssh`.  Never imports
Qt.  model.py has what is shown and done; textual_app.py draws it with Textual (an optional package)."""
import importlib.util, sys

INTERFACES = ("textual",)
USAGE = "usage: tracktor --tui [textual]"
NO_TEXTUAL = ("tracktor --tui textual needs the Python package Textual:\n"
              "  pip install --user textual      (or your distribution's python3-textual)")


def tui_main(argv):
    """tracktor --tui [textual]  ->  exit code."""
    if len(argv) > 1 or (argv and argv[0] not in INTERFACES):
        print(USAGE, file=sys.stderr)
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("tracktor --tui needs a terminal (for a text summary: tracktor --list)", file=sys.stderr)
        return 1
    if importlib.util.find_spec("textual") is None:
        print(NO_TEXTUAL, file=sys.stderr)
        return 1
    from .textual_app import run
    return run()
