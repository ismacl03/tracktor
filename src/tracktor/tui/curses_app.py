"""Tracktor in the terminal with curses (`tracktor --tui curses`): the same as the Textual interface (what is shown
and done comes from model.Monitor, the keys are the same), drawn with the standard library only, for machines
without Textual.  Three panes, the jobs, the log and the charts of the selected one (selected with the keys or a
click), side by side or one at a time as the terminal allows (model.layout); the boxes and pages are in
curses_boxes.py."""
import curses, locale, subprocess, time

from . import tractor
from ..config import S, cset, fmt_hours
from ..local import log_line_level
from ..ssh import kill_active
from .curses_boxes import ControlsPage, Dialog, SettingsPage, curses_key
from .lang import LANGUAGES, language, tr
from .model import (PANES, TABS, Line, Question, Monitor, job_position, layout, nearest, next_job, normal_size,
                    panes_shown)
from .plot import border
from .settings import Row

TICK_MS = 250             # how often the keys are read; the lists are refreshed every S["local_every"] seconds
ESC_DELAY_MS = 25         # Esc alone, not the start of an arrow key: curses waits a whole second by default
TITLE_LINES = 5           # at most, above the log: the job, its command, its efficiency, .out / .err, find
ORDER = list(PANES)       # the panes in the order of Tab
APP_COMMANDS = {"pane", "history", "menu", "search", "filter", "sort", "find", "find_next", "find_prev", "log_up",
                "log_down", "log_start", "log_end", "wrap", "zoom", "chart", "full", "help", "quit"}
FULL_SCREEN_COMMANDS = {"full", "zoom", "chart", "pane", "help", "quit"}   # the keys that work in full screen


def run():
    locale.setlocale(locale.LC_ALL, "")               # wide characters (●, ▸, —, braille) written as such
    mon = Monitor()
    try:
        curses.wrapper(lambda scr: CursesApp(scr, mon).loop())
    finally:
        mon.quit()
        kill_active()
    return 0


class CursesApp:
    """The whole screen; loop() reads the keys until quit."""

    def __init__(self, scr, monitor):
        self.scr, self.mon = scr, monitor
        self.tab = "run"
        self.focus_pane, self.mode = "jobs", "stacked"
        self.second = "log"                           # the log or the progress, beside the list (model.panes_shown)
        self.list_width = 80                          # of the list last drawn
        self.keys = {tab: None for tab in TABS}       # the selected line of each tab, by its key …
        self.where = {tab: 0 for tab in TABS}         # … and its place, in case it is gone
        self.top = {tab: 0 for tab in TABS}           # first line of the list on the screen
        self.lines = []
        self.stream = "out"
        self.log_top, self.log_left, self.follow = 0, 0, True   # the log follows its end until scrolled up
        self.wrap = S["wrap_log"]
        self.find, self.matches, self.match_index = "", [], -1     # text to find in the log, lines with it
        self.log_end = 0                              # first line of the log when it shows its end
        self.typing = None                            # "search" / "find": the bottom line takes the keys
        self.modal = None                             # a Dialog drawn over everything, which takes the keys
        self.page = None                              # Settings or Controls, instead of the main screen
        self.done, self.next_refresh = False, 0.0
        self.attrs = {}
        self.areas = {}                               # pane -> (y, x, height, width) on the screen
        self.list_rows = self.log_rows = (0, 0)       # first row and number of rows of the list / the log
        self.bar = []                                 # (x from, x to, pane) of the pane bar, for the mouse
        self.spots = []                               # (x from, x to, action) of the keys at the bottom, for the mouse
        self.boxed = False                            # a terminal of a normal size: panes in boxes (model.normal_size)
        self.fullscreen = False                       # the progress takes the whole screen
        self.frame = 0                                # of the tractor, where the log goes while there is no job
        self.tractor_area = None                      # (y, x, height, width) of it, when it is on the screen

    # ── the loop ──
    def loop(self):
        self.setup()
        if self.mon.prefs["welcome"]:
            title, text = self.mon.welcome()
            self.modal = Dialog.ask(Question(title, text, (("y", tr("Start")), ("n", tr("Do not show this again"))),
                                             cancel="y"), lambda answer: self.mon.welcome_shown(answer != "n"))
        changed = True
        while not self.done:
            if time.time() >= self.next_refresh:
                self.mon.refresh()
                self.next_refresh, changed = time.time() + S["local_every"], True
            if changed:                               # only then: drawing reads the log again
                self.draw()
            moving = self.tractor_area and not self.modal
            self.scr.timeout(int(1000 * tractor.FRAME_S) if moving else TICK_MS)
            try:
                key = self.scr.get_wch()
            except curses.error:                      # no key in that time
                changed = False
                if moving:
                    self.frame += 1
                    self.draw_tractor()
                    self.scr.refresh()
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
        a = dict(bold=curses.A_BOLD, dim=curses.A_DIM, reverse=curses.A_REVERSE, red=curses.A_BOLD,
                 grey=curses.A_DIM, orange=curses.A_BOLD, green=0, find=curses.A_REVERSE, plot=0, plot2=0, plot3=0,
                 head=curses.A_BOLD, tractor=curses.A_BOLD, smoke=0, dust=curses.A_DIM)
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors(); bg = -1
            except curses.error:
                bg = curses.COLOR_BLACK
            grey = 8 if curses.COLORS >= 16 else curses.COLOR_WHITE
            yellow, cream, brown = (220, 230, 101) if curses.COLORS >= 256 else (curses.COLOR_YELLOW,
                                                                                curses.COLOR_WHITE, grey)
            for i, (name, fg, back) in enumerate((("red", curses.COLOR_RED, bg), ("grey", grey, bg),
                                                  ("orange", curses.COLOR_YELLOW, bg),
                                                  ("green", curses.COLOR_GREEN, bg),
                                                  ("find", curses.COLOR_BLACK, curses.COLOR_YELLOW),
                                                  ("plot", curses.COLOR_CYAN, bg), ("plot2", curses.COLOR_MAGENTA, bg),
                                                  ("plot3", curses.COLOR_YELLOW, bg), ("head", curses.COLOR_CYAN, bg),
                                                  ("tractor", yellow, bg), ("smoke", cream, bg),
                                                  ("dust", brown, bg)),
                                                 1):
                curses.init_pair(i, fg, back)
                a[name] = curses.color_pair(i) | (curses.A_DIM if name == "grey" and grey == curses.COLOR_WHITE else
                                                  curses.A_BOLD if name == "head" else 0)
        self.attrs = a

    # ── drawing ──
    def draw(self):
        h, w = self.scr.getmaxyx()
        self.tractor_area = None
        if self.page:
            self.page.draw(self, h, w)
            if self.modal:
                self.modal.draw(self, h, w)
            self.scr.refresh()
            return
        self.scr.erase()
        if h < 8 or w < 30:
            self.put(0, 0, tr("Tracktor: the terminal is too small"), w)
            self.scr.refresh()
            return
        if self.fullscreen:
            position = job_position(self.lines, (self.mon.chosen or {}).get("key"))
            for row, line in enumerate(self.mon.progress_view(w, h, True, True, position)[:h]):
                self.draw_line(row, 0, w, line)
            if self.modal:
                self.modal.draw(self, h, w)
            self.scr.refresh()
            return
        self.put(0, 0, (" Tracktor   ·   " + self.mon.status).ljust(w), w, self.attrs["reverse"])
        self.draw_notice(1, w)
        self.mode, self.boxed = layout(w, h), normal_size(w, h)
        top = 2 if self.mode == "three" and self.boxed else 3          # every pane is there, in its box: no bar
        if top == 3:
            self.draw_bar(2, w)
        self.areas = self.arrange(top, h - 1 - top, w)
        for pane, (y, x, ph, pw) in self.areas.items():
            if self.boxed and pane != "progress":                       # the progress draws its own boxes
                title = tr("Jobs") if pane == "jobs" else tr("Log") + (
                    f" · {self.mon.chosen['label']}" if self.mon.chosen else "")
                self.draw_box(y, x, ph, pw, title, pane == self.focus_pane)
                y, x, ph, pw = y + 1, x + 1, ph - 2, pw - 2
            getattr(self, f"draw_{pane}")(y, x, ph, pw)
        if not self.boxed:
            for pane, (y, x, ph, pw) in self.areas.items():         # a line between panes side by side
                if x > 0:
                    for row in range(y, y + ph):
                        self.put(row, x - 1, "│", x, self.attrs["dim"])
        if self.typing:
            what = tr("Search the history") if self.typing == "search" else tr("Find in the log")
            text = self.mon.search if self.typing == "search" else self.find
            self.put(h - 1, 0, f"{what}: {text}▏   ({tr('Enter: keep · Esc: clear')})", w, self.attrs["bold"])
        else:
            self.draw_hints(h - 1, w)
        if self.modal:
            self.modal.draw(self, h, w)
        self.scr.refresh()

    def arrange(self, y, h, w):
        """pane -> (y, x, height, width) for the panes shown (model.layout, model.panes_shown); boxes touch, plain
        panes side by side leave a column for a line between them."""
        shown = panes_shown(self.mode, self.focus_pane, self.second)
        gap = 0 if self.boxed else 1
        if self.mode == "three":
            left = w * 3 // 5
            top = h // 2
            return {"jobs": (y, 0, top, left), "log": (y + top, 0, h - top, left),
                    "progress": (y, left + gap, h, w - left - gap)}
        if self.mode == "single":
            return {shown[0]: (y, 0, h, w)}
        if self.mode == "side":
            half = w // 2
            return {"jobs": (y, 0, h, half), shown[1]: (y, half + gap, h, w - half - gap)}
        top = max(h * 9 // 20, 3)
        return {"jobs": (y, 0, top, w), shown[1]: (y + top, 0, h - top, w)}

    def put(self, y, x, text, end, attr=0):
        """Write text at (y, x), cut at column `end` (the right edge of its pane or of the screen)."""
        if end - x <= 0 or x < 0:
            return
        try:
            self.scr.addnstr(y, x, text, end - x, attr)
        except curses.error:                          # the bottom right cell: written, but curses complains
            pass

    def draw_box(self, y, x, h, w, title, focused):
        """A pane's box, its title in the top border; the one with the focus stands out."""
        look = "head" if focused else "dim"
        for row, (text, styles) in ((y, border(w, "┌┐", title, "", "head" if focused else "bold")),
                                    (y + h - 1, border(w, "└┘"))):
            self.draw_line(row, x, w, Line(text, None, None, tuple((a, b, look if name == "dim" else name)
                                                                   for a, b, name in styles)))
        for row in range(y + 1, y + h - 1):
            self.put(row, x, "│", x + 1, self.attrs[look])
            self.put(row, x + w - 1, "│", x + w, self.attrs[look])

    def draw_hints(self, y, w):
        """The keys of the pane with the focus, at the bottom (a click or a tap on one does the same)."""
        x, self.spots = 1, []
        for i, (key, what, action) in enumerate(self.mon.hints(self.focus_pane, self.fullscreen)):
            sep = " · " if i and key != "▶" else " " if i else ""
            self.put(y, x, sep, w, self.attrs["dim"])
            x += len(sep)
            label = key + (f" {what}" if what else "")
            self.put(y, x, key, w, self.attrs["bold"])
            self.put(y, x + len(key), label[len(key):], w, self.attrs["dim"])
            self.spots.append((x, x + len(label), action))
            x += len(label)

    def draw_notice(self, y, w):
        if not self.mon.notices:
            self.put(y, 0, " " + tr("Jobs that start or finish are announced here"), w, self.attrs["dim"])
            return
        t, text, level = self.mon.notices[-1]
        stamp = time.strftime(" %H:%M  ", time.localtime(t))
        self.put(y, 0, stamp, w, self.attrs["dim"])
        self.put(y, len(stamp), text, w, {"ok": self.attrs["green"], "error": self.attrs["red"]}.get(level, 0))

    def draw_bar(self, y, w):
        """The panes, the one with the focus highlighted (a click on one goes there)."""
        shown, x, self.bar = panes_shown(self.mode, self.focus_pane), 1, []
        for pane, name in PANES.items():
            label = f" {tr(name)} "
            attr = (self.attrs["reverse"] | self.attrs["bold"] if pane == self.focus_pane else
                    self.attrs["bold"] if pane in shown else self.attrs["dim"])
            self.put(y, x, label, w, attr)
            self.bar.append((x, x + len(label), pane))
            x += len(label) + 1
        self.put(y, x + 2, tr("{key}: next pane", key=self.mon.key("pane")), w, self.attrs["dim"])

    def draw_jobs(self, y0, x0, h, w):
        x = x0 + 1
        for tab in TABS:
            label = f" {self.mon.tab_title(tab)} "
            self.put(y0, x, label, x0 + w, self.attrs["reverse"] | self.attrs["bold"] if tab == self.tab else 0)
            x += len(label) + 2
        self.list_rows = (y0 + 1, max(h - 1, 1))
        self.draw_list(y0 + 1, max(h - 1, 1), x0, w)

    def draw_list(self, y0, n, x0, w):
        self.list_width = max(w - 1, 20)
        self.lines = self.mon.lines(self.tab, self.list_width)
        index = nearest(self.lines, self.keys[self.tab], self.where[self.tab])
        if index is not None and self.lines[index].key != self.keys[self.tab]:
            self.select(index)                        # the selected line is gone: the nearest one
        top = self.top[self.tab]
        if index is not None:
            top = min(max(top, index - n + 1), index)
        top = max(min(top, len(self.lines) - n), 0)
        self.top[self.tab] = top
        focused = self.focus_pane == "jobs"
        for row, line in enumerate(self.lines[top:top + n]):
            selected = top + row == index
            extra = (self.attrs["reverse"] if focused else self.attrs["bold"] | curses.A_UNDERLINE) if selected else 0
            self.draw_line(y0 + row, x0, w, line, extra)

    def draw_line(self, y, x0, w, line, extra=0):
        self.put(y, x0, line.text.ljust(w) if extra else line.text, x0 + w, extra)
        for start, end, name in line.styles:
            self.put(y, x0 + start, line.text[start:end], x0 + w, self.attrs[name] | extra)

    def draw_log(self, y0, x0, h, w):
        p = self.mon.chosen
        if not p:
            self.put(y0, x0 + 1, tr("Choose a job to see its log   (↑ ↓ · Enter: open it · Esc: menu · {help}: all "
                                    "the keys)", help=self.mon.key("help")), x0 + w)
            self.log_rows = (y0, 0)
            self.tractor_area = (y0 + 1, x0, h - 1, w)
            self.draw_tractor()
            return
        self.frame = 0
        title, text = self.mon.log(p, self.stream)
        lines = text.split("\n")
        if lines and not lines[-1]:
            lines.pop()
        width = max(w - 2, 10)
        if self.wrap:
            lines = [l[i:i + width] for l in lines for i in range(0, max(len(l), 1), width)]
        matches = [i for i, l in enumerate(lines) if self.find and self.find.lower() in l.lower()]
        if self.find:
            where = f"{self.match_index + 1}/{len(matches)}" if matches and self.match_index >= 0 else (
                tr("{n} lines", n=len(matches)) if matches else tr("not found"))
            title = title + [tr("find «{what}»: {where}   (Enter / {next}: next · {prev}: previous · Esc: close)",
                                what=self.find, where=where, next=self.mon.key("find_next"),
                                prev=self.mon.key("find_prev"))]
        title = title[:min(TITLE_LINES, max(h - 2, 1))]
        for i, t in enumerate(title):
            attr = self.attrs["bold"] if i == 0 else self.attrs["find"] if self.find and i == len(title) - 1 else (
                self.attrs["dim"] if i > 1 else 0)
            self.put(y0 + i, x0 + 1, t, x0 + w, attr)
        y0, n = y0 + len(title), max(h - len(title), 0)
        self.log_rows, self.log_end = (y0, n), max(len(lines) - n, 0)
        if self.follow:
            self.log_top = self.log_end
        self.log_top = max(min(self.log_top, self.log_end), 0)
        if not self.wrap:                             # not past the end of the longest line
            self.log_left = min(self.log_left, max(max((len(l) for l in lines), default=0) - width, 0))
        left = 0 if self.wrap else self.log_left
        for row, line in enumerate(lines[self.log_top:self.log_top + n]):
            level = log_line_level(line)
            shown = line[left:]
            self.put(y0 + row, x0 + 1, shown, x0 + w, self.attrs["red"] if level == "error" else
                     self.attrs["orange"] if level == "warning" else 0)
            if self.find:
                low, q = shown.lower(), self.find.lower()
                at = low.find(q)
                while at >= 0:
                    self.put(y0 + row, x0 + 1 + at, shown[at:at + len(q)], x0 + w, self.attrs["find"])
                    at = low.find(q, at + len(q))
        self.matches = matches

    def draw_tractor(self):
        y0, x0, h, w = self.tractor_area
        for row, (text, styles) in enumerate(tractor.frame(self.frame, w, h)):
            self.draw_line(y0 + row, x0, w, Line(text.ljust(w), None, None, styles))

    def draw_progress(self, y0, x0, h, w):
        pad = 0 if self.boxed else 1                  # boxes go to the edges of the pane
        for row, line in enumerate(self.mon.progress_view(max(w - 2 * pad, 10), h, self.boxed)[:h]):
            self.draw_line(y0 + row, x0 + pad, w - pad, line)

    # ── keys ──
    def on_key(self, raw):
        key = curses_key(raw)
        if key == "resize":
            return
        if self.modal:
            self.modal.key(self, key, raw)
            return
        if self.page:
            self.page.key(self, key, raw)
            return
        if self.typing:
            self.type_key(key, raw)
            return
        if self.fullscreen:
            self.full_key(key)
            return
        if key == "mouse":
            self.mouse()
        elif key in ("up", "down", "pageup", "pagedown", "home", "end"):
            self.move_key(key)
        elif key in ("left", "right"):
            self.sideways(-1 if key == "left" else 1)
        elif key == "enter":
            if self.focus_pane == "jobs":
                self.open_line()
            elif self.focus_pane == "progress":
                self.command_full()
        elif key == "escape":
            self.main_menu()
        elif key is not None and self.mon.keymap.command(key):
            self.command(self.mon.keymap.command(key))
        else:
            curses.beep()

    def move_key(self, key):
        """↑ ↓ PgUp PgDn Home End: in the list move the selection, in the log scroll it."""
        if self.focus_pane == "jobs":
            page, everything = self.list_rows[1], len(self.lines)
            self.move({"up": -1, "down": 1, "pageup": -page, "pagedown": page, "home": -everything,
                       "end": everything}[key])
        elif self.focus_pane == "log":
            if key in ("home", "end"):
                self.log_top, self.follow = 0, key == "end"
            else:
                self.log_top += {"up": -1, "down": 1, "pageup": -self.log_rows[1], "pagedown": self.log_rows[1]}[key]
                self.follow = self.log_top >= self.log_end
                self.follow = self.follow and key in ("down", "pagedown")
        elif key in ("up", "down"):                    # the charts: the job before or after
            self.step_job(-1 if key == "up" else 1)

    def full_key(self, key):
        """A key with the progress in full screen: the arrows go to the job before or after, Tab (or g) to another
        chart, z zooms, Esc / Enter / F go back."""
        command = self.mon.keymap.command(key) if key else None
        if key in ("escape", "enter") or command == "full":
            self.fullscreen = False
        elif key in ("up", "down", "left", "right"):
            self.step_job(-1 if key in ("up", "left") else 1)
        elif key == "mouse":
            self.mouse()
        elif command in FULL_SCREEN_COMMANDS:
            self.command(command)
        else:
            curses.beep()

    def sideways(self, direction):
        """← → (or a tap on ◀ ▶): the log sideways, from the list too (on a phone it is read under the list); in the
        charts, the job before or after."""
        if self.focus_pane == "progress" or self.fullscreen:
            self.step_job(direction)
        elif self.wrap:
            curses.beep()
        else:
            self.log_left = max(self.log_left + direction * max(self.areas.get("log", (0, 0, 0, 30))[3] // 3, 4), 0)

    def command(self, command):
        """A key of keys.COMMANDS: what the interface does itself, or an action on the selected line."""
        if command in APP_COMMANDS:
            getattr(self, f"command_{command}")()
            return
        line = self.current()
        p = line.payload if line else None
        if command in ("out", "err") and (p or {}).get("kind") != "cluster" and \
                (self.mon.chosen or {}).get("kind") == "cluster":
            p = self.mon.chosen                       # .out / .err of the log shown, wherever the cursor is
        action = self.mon.action_for(self.tab, p, command)
        if action is None:
            curses.beep()
        else:
            self.do(action, p)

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
            self.stream, self.log_top, self.log_left, self.follow, self.match_index = "out", 0, 0, True, -1
        self.mon.chosen = payload

    def open_line(self):
        """Enter: unfold a group or an array; on a job, its charts where the log was (the list keeps the keys, so that
        moving in it shows each job's charts), or in full screen if they were already there."""
        line = self.current()
        if not line or self.mon.toggle(self.tab, line):
            return
        if self.mode == "single":
            self.focus_pane = self.second = "progress"
        elif self.mode == "three" or self.second == "progress":
            self.fullscreen = True
        else:
            self.second = "progress"

    def step_job(self, step):
        """The job before (-1) or after (+1) the selected one, in the list: its log and its charts."""
        self.lines = self.mon.lines(self.tab, self.list_width)
        target = next_job(self.lines, self.current_index(), step)
        if target is None:
            curses.beep()
        else:
            self.select(target)

    def other_tab(self):
        self.tab = "hist" if self.tab == "run" else "run"

    def mouse(self):
        try:
            _, x, y, _, state = curses.getmouse()
        except curses.error:
            return
        wheel = (-3 if state & curses.BUTTON4_PRESSED else 3 if state & getattr(curses, "BUTTON5_PRESSED", 0)
                 else 0)
        if y == self.scr.getmaxyx()[0] - 1 and not wheel:
            for start, end, action in self.spots:
                if start <= x < end:
                    self.hint(action)
            return
        if self.fullscreen:
            return
        if y == 2 and not wheel and not (self.mode == "three" and self.boxed):
            for start, end, pane in self.bar:
                if start <= x < end:
                    self.go(pane)
            return
        for pane, (py, px, ph, pw) in self.areas.items():
            if py <= y < py + ph and px <= x < px + pw:
                break
        else:
            return
        if pane == "jobs":
            first, n = self.list_rows
            if y == first - 1 and not wheel:                          # the line of Running / History
                self.other_tab()
            elif wheel:
                self.move(wheel)
            elif first <= y < first + n:
                index = self.top[self.tab] + y - first
                if index < len(self.lines) and self.lines[index].payload:
                    self.select(index)
                    self.mon.toggle(self.tab, self.lines[index])     # a click on a group / an array (un)folds it
        elif pane == "log" and wheel:
            self.scroll_log(-1 if wheel < 0 else 1)
        if not wheel:
            self.go(pane)

    def scroll_log(self, direction):
        self.log_top += direction * max(self.log_rows[1] // 2, 1)
        self.follow = direction > 0 and self.log_top >= self.log_end      # back at the end: follow it again

    # ── what the commands do ──
    def hint(self, action):
        """A tap on a key at the bottom."""
        if action in ("left", "right"):
            self.sideways(-1 if action == "left" else 1)
        elif action == "escape":
            if self.fullscreen:
                self.fullscreen = False
            else:
                self.main_menu()
        elif action == "open":
            self.open_line()
        else:
            self.command(action)

    def go(self, pane):
        """Give the focus to a pane; the log or the progress stays beside the list after going back to it."""
        self.focus_pane = pane
        if pane != "jobs":
            self.second = pane

    def command_pane(self):
        if self.fullscreen:                           # in full screen: another chart
            self.command_chart()
        else:
            self.go(ORDER[(ORDER.index(self.focus_pane) + 1) % len(ORDER)])

    def command_chart(self):
        self.mon.next_chart(1)

    def command_history(self):
        self.other_tab()

    def command_full(self):
        self.fullscreen = not self.fullscreen

    def command_menu(self):
        line = self.current()
        p = line.payload if line else None
        items, actions = self.mon.menu(self.tab, p)
        if not items:
            curses.beep()
            return
        what = p.get("label") or p.get("group", "")
        self.modal = Dialog(what, "", items, lambda key: key and self.do(actions[key], p), menu=True)

    def command_search(self):
        self.tab, self.typing, self.focus_pane = "hist", "search", "jobs"

    def command_filter(self):
        self.mon.next_shown()
        self.mon.refresh()

    def command_sort(self):
        self.modal = Dialog(tr("Sort by (again: reverse)"), "", self.mon.sort_choices(self.tab),
                            lambda answer: self.mon.sorted_by(self.tab, answer), menu=True, keys=False)

    def command_find(self):
        self.typing, self.match_index = "find", -1
        if self.mode != "three":
            self.go("log")

    def command_find_next(self):
        self.find_step(1)

    def command_find_prev(self):
        self.find_step(-1)

    def command_log_up(self):
        self.scroll_log(-1)

    def command_log_down(self):
        self.scroll_log(1)

    def command_log_start(self):
        self.log_top, self.follow = 0, False

    def command_log_end(self):
        self.follow = True

    def command_wrap(self):
        self.wrap = not self.wrap
        self.mon.notice(tr("Long log lines: wrapped") if self.wrap else tr("Long log lines: whole (← → in the log)"))

    def command_zoom(self):
        self.mon.next_zoom()

    def command_help(self):
        self.page = ControlsPage(self)

    def command_quit(self):
        self.done = True

    def main_menu(self):
        """Esc: Settings, Controls, Language, Quit."""
        def picked(answer):
            if answer == "settings":
                self.page = SettingsPage(self)
            elif answer == "controls":
                self.page = ControlsPage(self)
            elif answer == "language":
                self.modal = Dialog(tr("Language"), "", list(LANGUAGES.items()), self.language, menu=True,
                                    keys=False)
            elif answer == "quit":
                self.done = True
        self.modal = Dialog("Tracktor", "", [("settings", tr("Settings")), ("controls", tr("Controls (keys)")),
                                             ("language", f"{tr('Language')}: {LANGUAGES[language()]}"),
                                             ("quit", tr("Quit"))], picked, menu=True, keys=False)

    def language(self, code):
        if code:
            self.mon.change_setting(Row("language"), code)

    def settings_changed(self, row):
        """What the main screen does differently after a change in Settings."""
        if row.key == "wrap_log" or row.kind == "defaults":
            self.wrap = S["wrap_log"]
        self.next_refresh = 0.0

    # ── actions on a line ──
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
            self.modal = Dialog.ask(question, lambda answer: self.mon.do(action, p, question, answer))

    def login(self, p):
        c, argv = self.mon.login_argv(p)
        if c is None:
            return
        curses.def_prog_mode()
        curses.endwin()
        try:
            print(tr("Logging in to {name} ({host})…", name=c["name"], host=c["host"]) + "\n", flush=True)
            ok = subprocess.run(argv).returncode == 0
            print("\n" + (tr("Connected: the connection stays open for {time}.",
                             time=fmt_hours(cset(c, "persist_hours"))) if ok else tr("Could not connect.")))
            input(tr("Press Enter to go back to Tracktor."))
        finally:
            curses.reset_prog_mode()
            self.scr.refresh()
        self.mon.logged_in(c)

    def type_key(self, key, raw):
        """A key while typing in the bottom line (the history search or the text to find in the log)."""
        text = self.mon.search if self.typing == "search" else self.find
        if key == "escape":
            text, typing = "", None
        elif key == "enter":
            typing = None if self.typing == "search" else "find"
            if self.typing == "find":
                self.find_step(1)
        elif key == "backspace":
            text, typing = text[:-1], self.typing
        elif isinstance(raw, str) and len(raw) == 1 and raw.isprintable():
            text, typing = text + raw, self.typing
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

