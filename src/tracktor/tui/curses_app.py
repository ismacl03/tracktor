"""Tracktor in the terminal with curses (`tracktor --tui curses`): the same as the Textual interface (what is shown
and done comes from model.Monitor, the keys are the same), drawn with the standard library only, for machines
without Textual.  Running / History on top, the log of the chosen job below."""
import curses, locale, subprocess, textwrap, time

from ..config import S, cset, fmt_hours
from ..local import log_line_level
from ..rows import HIST_COLS, RUN_COLS
from ..ssh import kill_active
from .model import KEYS, LABELS, NAVIGATION, TABS, Monitor, nearest

TICK_MS = 250             # how often the keys are read; the lists are refreshed every S["local_every"] seconds
ESC_DELAY_MS = 25         # Esc alone, not the start of an arrow key: curses waits a whole second by default
ESC, CTRL_F, ENTER = "\x1b", "\x06", ("\n", "\r", curses.KEY_ENTER)
BACKSPACE = ("\x7f", "\b", curses.KEY_BACKSPACE)
TITLE_LINES = 5           # at most, above the log: the job, its command, its efficiency, .out / .err, find
HINTS = ("Tab Running/History · Enter unfold/actions · m actions · / search · s sort · [ ] { } log · "
         "^F find · ? keys · q quit")
NO_JOB = "Choose a job to see its log   (↑ ↓ · Enter: unfold or its actions · ?: all the keys)"


def run():
    locale.setlocale(locale.LC_ALL, "")               # wide characters (●, ▸, —) written as such
    try:
        curses.wrapper(lambda scr: CursesApp(scr, Monitor()).loop())
    finally:
        kill_active()
    return 0


class CursesApp:
    """The whole screen; loop() reads the keys until q."""

    def __init__(self, scr, monitor):
        self.scr, self.mon = scr, monitor
        self.tab = "run"
        self.keys = {tab: None for tab in TABS}       # the selected line of each tab, by its key …
        self.where = {tab: 0 for tab in TABS}         # … and its place, in case it is gone
        self.top = {tab: 0 for tab in TABS}           # first line of the list on the screen
        self.lines = []
        self.stream = "out"
        self.log_top, self.follow = 0, True           # the log follows its end until scrolled up
        self.find, self.matches, self.match_index = "", [], -1     # text to find in the log, lines with it
        self.log_end = 0                              # first line of the log when it shows its end
        self.typing = None                            # "search" / "find": the bottom line takes the keys
        self.modal = None                             # a Dialog drawn over everything, which takes the keys
        self.done, self.next_refresh = False, 0.0
        self.attrs = {}
        self.list_rows = self.log_rows = (0, 0)       # first row and number of rows of the list / the log

    # ── the loop ──
    def loop(self):
        self.setup()
        changed = True
        while not self.done:
            if time.time() >= self.next_refresh:
                self.mon.refresh()
                self.next_refresh, changed = time.time() + S["local_every"], True
            if changed:                               # only then: drawing reads the log again
                self.draw()
            try:
                key = self.scr.get_wch()
            except curses.error:                      # no key in TICK_MS
                changed = False
                continue
            self.on_key(key)
            changed = True

    def setup(self):
        try:
            curses.curs_set(0)
            curses.set_escdelay(ESC_DELAY_MS)
            curses.mousemask(curses.ALL_MOUSE_EVENTS)
        except curses.error:
            pass
        self.scr.keypad(True)
        self.scr.timeout(TICK_MS)
        a = dict(bold=curses.A_BOLD, dim=curses.A_DIM, reverse=curses.A_REVERSE, red=curses.A_BOLD,
                 grey=curses.A_DIM, orange=curses.A_BOLD, green=0, find=curses.A_REVERSE)
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors(); bg = -1
            except curses.error:
                bg = curses.COLOR_BLACK
            grey = 8 if curses.COLORS >= 16 else curses.COLOR_WHITE
            for i, (name, fg, back) in enumerate((("red", curses.COLOR_RED, bg), ("grey", grey, bg),
                                                  ("orange", curses.COLOR_YELLOW, bg),
                                                  ("green", curses.COLOR_GREEN, bg),
                                                  ("find", curses.COLOR_BLACK, curses.COLOR_YELLOW)), 1):
                curses.init_pair(i, fg, back)
                a[name] = curses.color_pair(i) | (curses.A_DIM if name == "grey" and grey == curses.COLOR_WHITE else 0)
        self.attrs = a

    # ── drawing ──
    def draw(self):
        h, w = self.scr.getmaxyx()
        self.scr.erase()
        if h < 12 or w < 40:
            self.put(0, 0, "Tracktor: the terminal is too small", w)
            self.scr.refresh()
            return
        self.put(0, 0, (" Tracktor   ·   " + self.mon.status).ljust(w), w, self.attrs["reverse"])
        self.draw_notice(1, w)
        self.draw_tabs(2, w)
        n_list = max((h - 4) * 9 // 20, 3)
        self.list_rows = (3, n_list)
        self.draw_list(3, n_list, w)
        self.draw_log(3 + n_list, h - 4 - n_list, w)
        if self.typing:
            what = "Search the history" if self.typing == "search" else "Find in the log"
            text = self.mon.search if self.typing == "search" else self.find
            self.put(h - 1, 0, f"{what}: {text}▏   (Enter: keep · Esc: clear)", w, self.attrs["bold"])
        else:
            self.put(h - 1, 0, HINTS, w, self.attrs["dim"])
        if self.modal:
            self.modal.draw(self, h, w)
        self.scr.refresh()

    def put(self, y, x, text, w, attr=0):
        """Write text at (y, x), cut at the right edge of a screen w columns wide."""
        if w - x <= 0:
            return
        try:
            self.scr.addnstr(y, x, text, w - x, attr)
        except curses.error:                          # the bottom right cell: written, but curses complains
            pass

    def draw_notice(self, y, w):
        if not self.mon.notices:
            self.put(y, 0, " Jobs that start or finish are announced here", w, self.attrs["dim"])
            return
        t, text, level = self.mon.notices[-1]
        stamp = time.strftime(" %H:%M  ", time.localtime(t))
        self.put(y, 0, stamp, w, self.attrs["dim"])
        self.put(y, len(stamp), text, w, {"ok": self.attrs["green"], "error": self.attrs["red"]}.get(level, 0))

    def draw_tabs(self, y, w):
        x = 1
        for tab, name in TABS.items():
            if tab == "hist":
                filters = ([self.mon.shown] if self.mon.shown != "All" else []) + (
                    [f"«{self.mon.search}»"] if self.mon.search else [])
                name += f"  ({', '.join(filters)})" if filters else ""
            label = f" {name} "
            self.put(y, x, label, w, self.attrs["reverse"] | self.attrs["bold"] if tab == self.tab else 0)
            x += len(label) + 2

    def draw_list(self, y0, n, w):
        self.lines = self.mon.lines(self.tab, w - 1)
        index = nearest(self.lines, self.keys[self.tab], self.where[self.tab])
        if index is not None and self.lines[index].key != self.keys[self.tab]:
            self.select(index)                        # the selected line is gone: the nearest one
        top = self.top[self.tab]
        if index is not None:
            top = min(max(top, index - n + 1), index)
        top = max(min(top, len(self.lines) - n), 0)
        self.top[self.tab] = top
        for row, line in enumerate(self.lines[top:top + n]):
            selected = top + row == index
            self.draw_line(y0 + row, line, w, self.attrs["reverse"] if selected else 0)

    def draw_line(self, y, line, w, extra=0):
        self.put(y, 0, line.text.ljust(w) if extra else line.text, w, extra)
        for start, end, name in line.styles:
            self.put(y, start, line.text[start:end], w, self.attrs[name] | extra)

    def draw_log(self, y0, n, w):
        p = self.mon.chosen
        if not p:
            self.put(y0, 1, NO_JOB, w)
            self.log_rows = (y0, 0)
            return
        title, text = self.mon.log(p, self.stream)
        lines = text.split("\n")
        if lines and not lines[-1]:
            lines.pop()
        matches = [i for i, l in enumerate(lines) if self.find and self.find.lower() in l.lower()]
        if self.find:
            where = f"{self.match_index + 1}/{len(matches)}" if matches and self.match_index >= 0 else (
                f"{len(matches)} lines" if matches else "not found")
            title = title + [f"find «{self.find}»: {where}   (Enter / n: next · N: previous · Esc: close)"]
        title = title[:TITLE_LINES]
        for i, t in enumerate(title):
            attr = self.attrs["bold"] if i == 0 else self.attrs["find"] if t.startswith("find «") else (
                self.attrs["dim"] if i > 1 else 0)
            self.put(y0 + i, 1, t, w, attr)
        y0, n = y0 + len(title), n - len(title)
        self.log_rows, self.log_end = (y0, n), max(len(lines) - n, 0)
        if self.follow:
            self.log_top = self.log_end
        self.log_top = max(min(self.log_top, self.log_end), 0)
        for row, line in enumerate(lines[self.log_top:self.log_top + n]):
            level = log_line_level(line)
            self.put(y0 + row, 1, line, w, self.attrs["red"] if level == "error" else
                     self.attrs["orange"] if level == "warning" else 0)
            if self.find:
                low, q = line.lower(), self.find.lower()
                at = low.find(q)
                while at >= 0:
                    self.put(y0 + row, 1 + at, line[at:at + len(q)], w, self.attrs["find"])
                    at = low.find(q, at + len(q))
        self.matches = matches

    # ── keys ──
    def on_key(self, key):
        if key == curses.KEY_RESIZE:
            return
        if self.modal:
            self.modal.key(self, key)
            return
        if self.typing:
            self.type_key(key)
            return
        page, everything = self.list_rows[1], len(self.lines)
        moves = {curses.KEY_UP: -1, curses.KEY_DOWN: 1, curses.KEY_PPAGE: -page, curses.KEY_NPAGE: page,
                 curses.KEY_HOME: -everything, curses.KEY_END: everything}
        if key in moves:
            self.move(moves[key])
        elif key == "\t":
            self.other_tab()
        elif key in ENTER:
            self.open_line()
        elif key == curses.KEY_MOUSE:
            self.mouse()
        elif key in ("[", "]"):
            self.scroll_log(-1 if key == "[" else 1)
        elif key in ("{", "}"):
            self.log_top, self.follow = 0, key == "}"
        elif key in ("n", "N"):
            self.find_step(1 if key == "n" else -1)
        elif key in COMMANDS:
            getattr(self, COMMANDS[key])()
        elif key in KEYS:
            self.action_key(key)
        else:
            curses.beep()

    def move(self, step):
        """Move the selection `step` lines (skipping those that cannot be selected), not past either end."""
        selectable = [i for i, l in enumerate(self.lines) if l.payload]
        if not selectable:
            return
        i = self.current_index()
        i = selectable[0] if i is None else i
        target = min(max(i + step, selectable[0]), selectable[-1])
        ahead = [j for j in selectable if (j >= target if step > 0 else j <= target)]
        self.select(ahead[0] if step > 0 else ahead[-1])

    def current_index(self):
        i = nearest(self.lines, self.keys[self.tab], self.where[self.tab])
        return i if i is not None and i < len(self.lines) else None

    def current(self):
        i = self.current_index()
        return self.lines[i] if i is not None else None

    def select(self, index):
        line = self.lines[index]
        self.where[self.tab], self.keys[self.tab] = index, line.key
        if line.payload and line.payload["kind"] != "group":
            self.choose(line.payload)

    def choose(self, payload):
        if payload.get("key") != (self.mon.chosen or {}).get("key"):
            self.stream, self.log_top, self.follow, self.match_index = "out", 0, True, -1
        self.mon.chosen = payload

    def open_line(self):
        line = self.current()
        if line and not self.mon.toggle(self.tab, line):
            self.menu()

    def other_tab(self):
        self.tab = "hist" if self.tab == "run" else "run"

    def mouse(self):
        try:
            _, x, y, _, state = curses.getmouse()
        except curses.error:
            return
        first, n = self.list_rows
        wheel = (-3 if state & curses.BUTTON4_PRESSED else 3 if state & getattr(curses, "BUTTON5_PRESSED", 0)
                 else 0)
        if first <= y < first + n:
            if wheel:
                self.move(wheel)
                return
            index = self.top[self.tab] + y - first
            if index < len(self.lines) and self.lines[index].payload:
                self.select(index)
                self.mon.toggle(self.tab, self.lines[index])     # a click on a group / an array (un)folds it
        elif wheel and self.log_rows[0] <= y < sum(self.log_rows):
            self.scroll_log(-1 if wheel < 0 else 1)

    def scroll_log(self, direction):
        self.log_top += direction * max(self.log_rows[1] // 2, 1)
        self.follow = direction > 0 and self.log_top >= self.log_end      # back at the end: follow it again

    # ── what the keys do ──
    def action_key(self, key):
        line = self.current()
        p = line.payload if line else None
        if key in "oe" and (p or {}).get("kind") != "cluster" and (self.mon.chosen or {}).get("kind") == "cluster":
            p = self.mon.chosen                       # .out / .err of the log shown, wherever the cursor is
        action = self.mon.action_for_key(self.tab, p, key)
        if action is None:
            curses.beep()
        else:
            self.do(action, p)

    def do(self, action, p):
        if action in ("out", "err"):
            self.choose(p)
            self.stream, self.follow = action, True
            return
        if action == "login":
            self.login(p)
            return
        question = self.mon.question(action, p)
        if question is None:
            self.mon.do(action, p)
        else:
            self.modal = Dialog(question.title, question.text, question.choices,
                                lambda answer: self.mon.do(action, p, question, answer))

    def login(self, p):
        c, argv = self.mon.login_argv(p)
        if c is None:
            return
        curses.def_prog_mode()
        curses.endwin()
        try:
            print(f"Logging in to {c['name']} ({c['host']})…\n", flush=True)
            ok = subprocess.run(argv).returncode == 0
            print(f"\nConnected: the connection stays open for {fmt_hours(cset(c, 'persist_hours'))}." if ok
                  else "\nCould not connect.")
            input("Press Enter to go back to Tracktor.")
        finally:
            curses.reset_prog_mode()
            self.scr.refresh()
        self.mon.logged_in(c)

    def menu(self):
        line = self.current()
        actions = self.mon.actions(self.tab, line.payload if line else None)
        if not actions:
            curses.beep()
            return
        what = line.payload.get("label") or line.payload.get("group", "")
        self.modal = Dialog(what, "", [(k, LABELS[a]) for k, a in actions],
                            lambda key: key and self.do(dict(actions)[key], line.payload), menu=True)

    def sort(self):
        heads = RUN_COLS if self.tab == "run" else HIST_COLS

        def picked(col):
            if col == "usual":
                self.mon.sort[self.tab] = None
            elif col is not None:
                self.mon.sort_by(self.tab, int(col))
        self.modal = Dialog("Sort by (again: reverse)", "", [(str(i), h) for i, h in enumerate(heads)]
                            + [("usual", "The usual order")], picked, menu=True, keys=False)

    def filter(self):
        self.mon.next_shown()
        self.mon.refresh()

    def search(self):
        self.tab, self.typing = "hist", "search"

    def find_in_log(self):
        self.typing, self.match_index = "find", -1

    def help(self):
        lines = [f"{k:>14}   {what}" for k, what in NAVIGATION + [(k, what) for k, (_, what) in KEYS.items()]]
        self.modal = Dialog("Keys", "\n".join(lines), [("q", "Close")], lambda answer: None)

    def quit(self):
        self.done = True

    def type_key(self, key):
        """A key while typing in the bottom line (the history search or the text to find in the log)."""
        text = self.mon.search if self.typing == "search" else self.find
        if key == ESC:
            text, typing = "", None
        elif key in ENTER:
            typing = None if self.typing == "search" else "find"
            if self.typing == "find":
                self.find_step(1)
        elif key in BACKSPACE:
            text, typing = text[:-1], self.typing
        elif isinstance(key, str) and key.isprintable():
            text, typing = text + key, self.typing
        else:
            return
        if self.typing == "search":
            self.mon.search = text
            self.mon.refresh()
        else:
            if text != self.find:
                self.match_index = -1
            self.find = text
        self.typing = typing

    def find_step(self, step):
        if not self.matches:
            if self.find:
                curses.beep()
            return
        self.match_index = (self.match_index + step) % len(self.matches)
        self.log_top, self.follow = max(self.matches[self.match_index] - 2, 0), False


COMMANDS = {"m": "menu", "s": "sort", "f": "filter", "/": "search", CTRL_F: "find_in_log", "?": "help", "q": "quit"}


class Dialog:
    """A box over the screen: a question with its answers ([y] Yes  [n] No), a menu (one answer per line) or a text
    (the help).  The answer's key, or Enter on the highlighted one, answers; Esc answers the last one, or nothing in a
    menu.  done(answer) is called once it is closed."""

    def __init__(self, title, text, choices, done, menu=False, keys=True):
        self.title, self.text, self.choices, self.done = title, text, list(choices), done
        self.menu, self.keys, self.index, self.scroll = menu, keys, 0, 0

    def draw(self, app, h, w):
        width = min(w - 4, 100)
        body = [l for para in self.text.split("\n") for l in (textwrap.wrap(para, width - 4) or [""])
                if self.text]
        if self.menu:
            body += [(f"{k}   " if self.keys else "") + label for k, label in self.choices]
        room = h - 6
        if self.menu:                                 # keep the highlighted answer on the screen
            at = len(body) - len(self.choices) + self.index
            self.scroll = min(max(self.scroll, at - room + 1), at)
        self.scroll = max(min(self.scroll, len(body) - room), 0)
        shown = body[self.scroll:self.scroll + room]
        height = len(shown) + (4 if self.menu else 6)
        y, x = max((h - height) // 2, 0), (w - width) // 2
        for row in range(height):
            app.put(y + row, x, " " * width, w, app.attrs["reverse"] if row in (0, height - 1) else 0)
        app.put(y, x + 2, f" {self.title} ", w, app.attrs["reverse"] | app.attrs["bold"])
        for i, line in enumerate(shown):
            choice = self.scroll + i - (len(body) - len(self.choices))
            selected = self.menu and choice == self.index
            app.put(y + 2 + i, x + 2, line.ljust(width - 4) if selected else line, w,
                    app.attrs["reverse"] if selected else 0)
        if not self.menu:
            xx = x + 2
            for i, (k, label) in enumerate(self.choices):
                button = f"[{k}] {label}"
                app.put(y + height - 3, xx, button, w, app.attrs["reverse"] if i == self.index else app.attrs["bold"])
                xx += len(button) + 4

    def key(self, app, key):
        n = len(self.choices)
        if key == ESC:
            self.close(app, None if self.menu else self.choices[-1][0])
        elif key in ENTER:
            self.close(app, self.choices[self.index][0])
        elif key in ((curses.KEY_UP, curses.KEY_DOWN) if self.menu else (curses.KEY_LEFT, curses.KEY_RIGHT, "\t")):
            self.index = (self.index + (-1 if key in (curses.KEY_UP, curses.KEY_LEFT) else 1)) % n
        elif key in (curses.KEY_UP, curses.KEY_DOWN, curses.KEY_PPAGE, curses.KEY_NPAGE):
            self.scroll += -3 if key in (curses.KEY_UP, curses.KEY_PPAGE) else 3      # a long text
        elif self.keys and key in {k for k, _ in self.choices}:
            self.close(app, key)
        elif not self.menu and n == 1:
            self.close(app, self.choices[0][0])                                     # the help: any key closes it

    def close(self, app, answer):
        app.modal = None
        self.done(answer)
