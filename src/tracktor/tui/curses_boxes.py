"""The boxes and pages of the curses interface over the main screen: a question or a menu (Dialog), the columns of a
cluster's status panel (Checklist), Settings and Controls (whole pages).  What they show and change comes from the
model (settings.py, keys.py); they only draw it and read the keys, by the names curses_key() gives them."""
import curses

from . import settings
from .keys import COMMANDS, FIXED, allowed, key_label
from .lang import tr
from .model import Question, wrap

CURSES_NAMES = {curses.KEY_UP: "up", curses.KEY_DOWN: "down", curses.KEY_LEFT: "left", curses.KEY_RIGHT: "right",
                curses.KEY_PPAGE: "pageup", curses.KEY_NPAGE: "pagedown", curses.KEY_HOME: "home",
                curses.KEY_END: "end", curses.KEY_ENTER: "enter", curses.KEY_BACKSPACE: "backspace",
                curses.KEY_DC: "delete", curses.KEY_IC: "insert", curses.KEY_BTAB: "shift+tab",
                curses.KEY_RESIZE: "resize", curses.KEY_MOUSE: "mouse"}
CHAR_NAMES = {"\t": "tab", "\n": "enter", "\r": "enter", "\x1b": "escape", "\x7f": "backspace", "\b": "backspace"}


def curses_key(key):
    """A key from get_wch() by the name keys.py uses: "a", "?", "tab", "ctrl+f", "f5", "up"… (None: not known)."""
    if isinstance(key, str):
        if key in CHAR_NAMES:
            return CHAR_NAMES[key]
        if len(key) == 1 and ord(key) < 32:
            return "ctrl+" + chr(ord(key) + 96)
        return key
    if curses.KEY_F0 < key <= curses.KEY_F0 + 12:
        return f"f{key - curses.KEY_F0}"
    return CURSES_NAMES.get(key)


class Dialog:
    """A box over the screen: a question with its answers ([y] Yes  [n] No), a menu (one answer per line) or a text
    (the help).  The answer's key, or Enter on the highlighted one, answers; Esc answers `cancel` (a question: by
    default its last answer; a menu: nothing).  done(answer) is called once it is closed."""

    def __init__(self, title, text, choices, done, menu=False, keys=True, cancel=None):
        self.title, self.text, self.choices, self.done = title, text, list(choices), done
        self.menu, self.keys, self.index, self.scroll = menu, keys, 0, 0
        self.cancel = cancel if cancel is not None or menu else self.choices[-1][0]

    @classmethod
    def ask(cls, question, done):
        return cls(question.title, question.text, question.choices, done, cancel=question.escape_answer())

    def draw(self, app, h, w):
        width = min(w - 2, 100)
        body = [l for l in wrap(self.text, width - 4)] if self.text else []
        if self.menu:
            body += [(f"{key_label(k):<6} " if self.keys else "") + label for k, label in self.choices]
        room = max(h - 6, 1)
        if self.menu:                                 # keep the highlighted answer on the screen
            at = len(body) - len(self.choices) + self.index
            self.scroll = min(max(self.scroll, at - room + 1), at)
        self.scroll = max(min(self.scroll, len(body) - room), 0)
        shown = body[self.scroll:self.scroll + room]
        height = len(shown) + (4 if self.menu else 6)
        y, x = max((h - height) // 2, 0), max((w - width) // 2, 0)
        for row in range(height):
            app.put(y + row, x, " " * width, x + width, app.attrs["reverse"] if row in (0, height - 1) else 0)
        app.put(y, x + 2, f" {self.title} ", x + width, app.attrs["reverse"] | app.attrs["bold"])
        for i, line in enumerate(shown):
            choice = self.scroll + i - (len(body) - len(self.choices))
            selected = self.menu and choice == self.index
            app.put(y + 2 + i, x + 2, line.ljust(width - 4) if selected else line, x + width - 2,
                    app.attrs["reverse"] if selected else 0)
        if not self.menu:
            xx = x + 2
            for i, (k, label) in enumerate(self.choices):
                button = f"[{k}] {label}"
                app.put(y + height - 3, xx, button, x + width, app.attrs["reverse"] if i == self.index else
                        app.attrs["bold"])
                xx += len(button) + 3

    def key(self, app, key, raw=None):
        n = len(self.choices)
        if key == "escape":
            self.close(app, self.cancel)
        elif key == "enter":
            self.close(app, self.choices[self.index][0])
        elif key in (("up", "down") if self.menu else ("left", "right", "tab")):
            self.index = (self.index + (-1 if key in ("up", "left") else 1)) % n
        elif key in ("up", "down", "pageup", "pagedown"):
            self.scroll += -3 if key in ("up", "pageup") else 3                    # a long text
        elif self.keys and key in {k for k, _ in self.choices}:
            self.close(app, key)
        elif not self.menu and n == 1:
            self.close(app, self.choices[0][0])                                   # a text: any key closes it

    def close(self, app, answer):
        app.modal = None
        self.done(answer)


class Checklist(Dialog):
    """Which items are on ([x]): Enter or Space switches the highlighted one, Esc closes; done(the items on)."""

    def __init__(self, title, items, on, done):
        super().__init__(title, "", [(item, "") for item in items], done, menu=True, keys=False)
        self.items, self.on = items, set(on)

    def draw(self, app, h, w):
        self.choices = [(item, f"[{'x' if item in self.on else ' '}] {tr(item)}") for item in self.items]
        self.text = tr("Enter / Space: show or hide · Esc: done")
        super().draw(app, h, w)

    def key(self, app, key, raw=None):
        if key in ("enter", " "):
            self.on ^= {self.items[self.index]}
        elif key == "escape":
            self.close(app, [item for item in self.items if item in self.on])
        else:
            super().key(app, key)


class ListPage:
    """A whole page: a title, rows (wrapped when long; those that can be chosen are highlighted when chosen), a line
    for messages and one to type a value.  Esc or q goes back."""

    def __init__(self, app):
        self.app, self.mon = app, app.mon
        self.index, self.top, self.message, self.error = 0, 0, "", False
        self.typing = None                            # the text being typed, or None
        self.build()
        self.index = next((i for i, r in enumerate(self.rows) if r[2]), 0)

    def build(self):
        """Set self.rows: [(text, styles, can be chosen)] and self.heading."""

    def say(self, text, error=False):
        self.message, self.error = text, error

    def draw(self, app, h, w):
        app.scr.erase()
        app.put(0, 0, f" {self.heading} ".ljust(w), w, app.attrs["reverse"] | app.attrs["bold"])
        bottom = 2 + (1 if self.message else 0) + (1 if self.typing is not None else 0)
        room = max(h - 1 - bottom, 1)
        blocks = [wrap(text, max(w - 2, 10)) for text, _, _ in self.rows]
        first = sum(len(b) for b in blocks[:self.index])
        last = first + len(blocks[self.index]) - 1
        self.top = min(max(self.top, last - room + 1), first)
        y, line_no = 1, 0
        for i, (block, (_, styles, can)) in enumerate(zip(blocks, self.rows)):
            for k, text in enumerate(block):
                if self.top <= line_no < self.top + room:
                    selected = i == self.index
                    attr = app.attrs["reverse"] if selected else 0
                    if not selected and styles and styles[0][:2] == (0, len(self.rows[i][0])):
                        attr = app.attrs[styles[0][2]]
                    app.put(y, 1, text.ljust(w - 2) if selected else text, w - 1, attr)
                    y += 1
                line_no += 1
        row = h - bottom
        if self.message:
            app.put(row, 1, self.message, w, app.attrs["red"] if self.error else app.attrs["bold"])
            row += 1
        if self.typing is not None:
            app.put(row, 1, f"> {self.typing}▏", w, app.attrs["bold"])
            row += 1
        app.put(h - 1, 0, self.hint(), w, app.attrs["dim"])

    def hint(self):
        return tr("Esc: back")

    def key(self, app, key, raw=None):
        if self.typing is not None:
            self.type(key, raw)
            return
        selectable = [i for i, r in enumerate(self.rows) if r[2]]
        moves = {"up": -1, "down": 1, "pageup": -10, "pagedown": 10, "home": -len(self.rows), "end": len(self.rows)}
        if key in moves and selectable:
            target = self.index + moves[key]
            ahead = [i for i in selectable if (i >= target if moves[key] > 0 else i <= target)]
            self.index = ahead[0] if ahead else selectable[-1 if moves[key] > 0 else 0]
        elif key in ("escape", "q"):
            app.page = None
        elif key == "enter":
            self.activate()
        elif key in ("left", "right"):
            self.step(-1 if key == "left" else 1)
        else:
            curses.beep()

    def type(self, key, raw):
        if key == "escape":
            self.typing = None
            self.say("")
        elif key == "enter":
            self.typed(self.typing)
        elif key == "backspace":
            self.typing = self.typing[:-1]
        elif isinstance(raw, str) and len(raw) == 1 and raw.isprintable():
            self.typing += raw

    def activate(self):
        """Enter on the highlighted row."""

    def step(self, direction):
        curses.beep()

    def typed(self, text):
        """Enter after typing."""


class SettingsPage(ListPage):
    """Esc > Settings: the rows of settings.py.  Enter changes one (a switch, a choice, a number typed, the columns or
    folders of a cluster); ← → move a switch, a choice or a number one step."""

    def build(self):
        self.heading = tr("Settings")
        self.items = settings.rows(self.mon.clusters)
        self.rows = [settings.shown(r, self.mon.clusters, self.mon.prefs) + (r.editable(),) for r in self.items]

    def hint(self):
        return tr("Enter: change · ← →: less / more · Esc: back")

    def changed(self, row, value):
        self.mon.change_setting(row, value)
        self.app.settings_changed(row)
        self.build()

    def step(self, direction):
        row = self.items[self.index]
        new = settings.step(row, direction, self.mon.clusters, self.mon.prefs) if settings.enabled(row) else None
        if new is None:
            curses.beep()
        else:
            self.changed(row, new)

    def activate(self):
        row = self.items[self.index]
        if not settings.enabled(row):
            curses.beep()
        elif row.kind in ("bool", "choice", "language", "welcome"):
            self.step(1)
        elif row.kind == "number" or row.kind in settings.LISTS:
            v = settings.value(row, self.mon.clusters, self.mon.prefs)
            self.typing = ", ".join(v) if row.kind in settings.LISTS else str(v)
            if row.kind == "number":
                lo, hi, unit = settings.spec(row)[2:5]
                self.say(tr("from {lo} to {hi} {unit}", lo=lo, hi=hi, unit=tr(unit)) + "   ·   " +
                         tr("Type the value and press Enter (Esc: leave it as it was)"))
            else:
                self.say(tr(settings.what_to_type(row)) + "   ·   " +
                         tr("Type the value and press Enter (Esc: leave it as it was)"))
        elif row.kind == "columns":
            label, cols = settings.COLUMNS[row.key]
            hidden = settings.value(row, self.mon.clusters, self.mon.prefs)
            self.app.modal = Checklist(f"{row.cluster}: {tr(label)}", cols, [c for c in cols if c not in hidden],
                                       lambda shown: self.changed(row, [c for c in cols if c not in shown]))
        elif row.kind == "defaults":
            def done(answer):
                if answer == "y":
                    self.mon.restore_defaults()
                    self.app.settings_changed(settings.Row("defaults"))
                    self.build()
            self.app.modal = Dialog.ask(Question(
                tr("Restore the defaults"), tr("Put every setting of the window and of each cluster back to its "
                                               "default?"), (("y", tr("Yes")), ("n", tr("No")))), done)

    def typed(self, text):
        row = self.items[self.index]
        try:
            value = settings.parse(row, text)
        except ValueError as e:
            self.say(str(e), error=True)
            return
        self.typing = None
        self.say("")
        self.changed(row, value)


class ControlsPage(ListPage):
    """Esc > Controls (also the help): every key and what it does.  Enter on a command, then a key, gives it that
    key; the command that had it takes the old one."""

    def __init__(self, app):
        self.capturing = None
        super().__init__(app)

    def build(self):
        km = self.mon.keymap
        self.heading = tr("Controls")
        self.commands = [None] * len(FIXED) + list(COMMANDS) + ["reset", None]
        self.rows = [(f"{k:<14} {tr(what)}", ((0, len(k) + 15 + len(tr(what)), "dim"),), False) for k, what in FIXED]
        self.rows += [(f"{key_label(km.key(c)):<14} {tr(what)}", (), True) for c, (_, what) in COMMANDS.items()]
        text = tr("The mouse works too: click a line, a tab or a button; the wheel scrolls.")
        self.rows += [(tr("Restore the default keys"), (), True), (text, ((0, len(text), "dim"),), False)]

    def hint(self):
        return tr("Enter: change a key · Esc: back")

    def activate(self):
        command = self.commands[self.index]
        if command == "reset":
            self.mon.keymap.reset()
            self.keys_changed()
            self.say(tr("The default keys are back."))
        elif command:
            self.capturing = command
            self.say(tr("Press the new key for «{what}»   (Esc: leave it)", what=tr(COMMANDS[command][1])))

    def key(self, app, key, raw=None):
        if not self.capturing:
            super().key(app, key, raw)
            return
        command, self.capturing = self.capturing, None
        if key == "escape" or key is None:
            self.say("")
            return
        if not allowed(key):
            self.say(tr("{key} cannot be given to a command (it moves, opens or closes, or the terminal takes it).",
                        key=key_label(key)), error=True)
            return
        other = self.mon.keymap.rebind(command, key)
        self.keys_changed()
        moved = (" " + tr("«{what}» now has {key}.", what=tr(COMMANDS[other][1]),
                          key=key_label(self.mon.keymap.key(other)))) if other else ""
        self.say(tr("{key}: {what}.", key=key_label(key), what=tr(COMMANDS[command][1])) + moved)

    def keys_changed(self):
        self.mon.save_keys()
        self.build()
