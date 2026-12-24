"""Tracktor in a terminal: `tracktor --tui [textual | curses]`.  The jobs, their logs and the actions on them, as in
the window, with the keyboard (and the mouse); no display needed, so it also works over a plain `ssh`.  Never
imports Qt.  model.py has what is shown and done; textual_app.py draws it with Textual (an optional package) and
curses_app.py with the standard library only.

Textual comes from the python3 that runs Tracktor or, if that one cannot import it, from Tracktor's own Python
environment, which install.sh makes for it (~/.local/share/tracktor/venv): tracktor --tui then runs itself again with
that environment's python."""
import importlib.util, os, subprocess, sys

INTERFACES = ("textual", "curses")
USAGE = "usage: tracktor --tui [textual | curses]"
OWN_ENV = os.path.expanduser("~/.local/share/tracktor/venv")
AGAIN = "TRACKTOR_TUI_OWN_PYTHON"           # set when tracktor --tui runs itself again with OWN_ENV's python
NO_TEXTUAL = ("tracktor --tui textual needs the Python package Textual: ./install.sh installs it for Tracktor\n"
              "(or: your distribution's python3-textual, or  python3 -m pip install --user textual),\n"
              "or use  tracktor --tui curses,  which needs nothing else.")


def tui_main(argv):
    """tracktor --tui [textual | curses]  ->  exit code.  Without a choice: Textual if it can be had, else curses."""
    if len(argv) > 1 or (argv and argv[0] not in INTERFACES):
        print(USAGE, file=sys.stderr)
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("tracktor --tui needs a terminal (for a text summary: tracktor --list)", file=sys.stderr)
        return 1
    have_textual = importlib.util.find_spec("textual") is not None
    python = None if have_textual or os.environ.get(AGAIN) else own_python()
    which = argv[0] if argv else "textual" if have_textual or python else "curses"
    if which == "textual" and not have_textual:
        if python:
            run_again(python)                       # does not come back if it could run
        print(NO_TEXTUAL, file=sys.stderr)
        return 1
    if which == "textual":
        from .textual_app import run
    else:
        from .curses_app import run
    return run()


def own_python():
    """The python of Tracktor's own environment if it finds Textual, else None.  It is asked, not only its folders: after
    an update of the system's python3 (3.13 -> 3.14) they are still there, but the new python does not look in them."""
    python = os.path.join(OWN_ENV, "bin", "python")
    find = "import importlib.util, sys; sys.exit(importlib.util.find_spec('textual') is None)"
    try:
        return python if subprocess.run([python, "-c", find], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        timeout=20).returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def run_again(python):
    """Run tracktor --tui textual with `python` instead of this process (the same copy of Tracktor).  Returns only if
    it could not."""
    lib = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the folder of tracktor/
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, (lib, os.environ.get("PYTHONPATH")))))
    env[AGAIN] = "1"
    try:
        os.execve(python, [python, "-m", "tracktor", "--tui", "textual"], env)
    except OSError:
        pass
