"""Tracktor in a terminal: `tracktor --tui [textual | curses]`.  The jobs, their logs and the actions on them, as in
the window, with the keyboard (and the mouse); no display needed, so it also works over a plain `ssh`.  Never
imports Qt.  model.py has what is shown and done; textual_app.py draws it with Textual (an optional package) and
curses_app.py with the standard library only."""
import importlib.util, sys

INTERFACES = ("textual", "curses")
USAGE = "usage: tracktor --tui [textual | curses]"
NO_TEXTUAL = ("tracktor --tui textual needs the Python package Textual:\n"
              "  pip install --user textual      (or your distribution's python3-textual)\n"
              "or use  tracktor --tui curses,  which needs nothing else.")


def tui_main(argv):
    """tracktor --tui [textual | curses]  ->  exit code.  Without a choice: Textual if it is installed, else curses."""
    if len(argv) > 1 or (argv and argv[0] not in INTERFACES):
        print(USAGE, file=sys.stderr)
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("tracktor --tui needs a terminal (for a text summary: tracktor --list)", file=sys.stderr)
        return 1
    have_textual = importlib.util.find_spec("textual") is not None
    which = argv[0] if argv else "textual" if have_textual else "curses"
    if which == "textual" and not have_textual:
        print(NO_TEXTUAL, file=sys.stderr)
        return 1
    if which == "textual":
        from .textual_app import run
    else:
        from .curses_app import run
    return run()
