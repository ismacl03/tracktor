"""The boxes and screens of the Textual interface over the main one: a question, a menu, Settings, the columns of a
cluster's status panel and Controls (the keys).  What they show and change comes from the model (settings.py,
keys.py); they only draw it and read the keys."""
from rich.text import Text
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Input, OptionList, SelectionList, Static
from textual.widgets.option_list import Option

from . import settings
from .keys import COMMANDS, FIXED, allowed, key_label
from .lang import tr
from .model import Question

STYLES = {"red": "red", "grey": "grey50", "orange": "dark_orange", "bold": "bold", "dim": "dim", "head": "bold cyan",
          "plot": "cyan", "plot2": "magenta", "plot3": "yellow",
          "tractor": "#ffc107", "smoke": "#fff3c4", "dust": "#8a7a5c"}


def styled(text, styles, wrap=False):
    """(text, ((start, end, name), …)) as Rich text: on one line (cut with …) unless `wrap`."""
    t = Text(text) if wrap else Text(text, no_wrap=True, overflow="ellipsis")
    for start, end, name in styles:
        t.stylize(STYLES[name], start, end)
    return t


class QuestionScreen(ModalScreen):
    """A question (model.Question): a button per answer (also its key); Esc gives question.escape_answer()."""
    DEFAULT_CSS = """
    QuestionScreen { align: center middle; }
    QuestionScreen > Vertical { width: 90%; max-width: 110; height: auto; max-height: 95%;
                                border: thick $accent; background: $surface; padding: 1 2; }
    QuestionScreen VerticalScroll { height: auto; max-height: 60vh; }
    QuestionScreen Horizontal { height: auto; margin-top: 1; }
    QuestionScreen Button { margin-right: 2; width: auto; min-width: 8; }
    """
    BINDINGS = [Binding("escape", "dismiss_escape", "Cancel")]

    def __init__(self, question):
        super().__init__()
        self.question = question

    def compose(self):
        with Vertical():
            yield Static(Text(self.question.title, style="bold"))
            with VerticalScroll():
                yield Static(Text(self.question.text))
            with Horizontal():
                for k, label in self.question.choices:
                    yield Button(f"{label}  ({k})", id=f"answer_{k}")

    def on_mount(self):
        self.query(Button).first().focus()

    def on_button_pressed(self, event):
        self.dismiss(event.button.id.removeprefix("answer_"))

    def on_key(self, event):
        if event.character in {k for k, _ in self.question.choices}:
            event.stop()
            self.dismiss(event.character)

    def action_dismiss_escape(self):
        self.dismiss(self.question.escape_answer())


class MenuScreen(ModalScreen):
    """A menu: [(answer, label)]; Enter or the answer's own key (if `keys`) picks one, Esc nothing (None)."""
    DEFAULT_CSS = """
    MenuScreen { align: center middle; }
    MenuScreen > Vertical { width: auto; min-width: 30; max-width: 95%; height: auto; max-height: 95%;
                            border: thick $accent; background: $surface; padding: 0 1; }
    MenuScreen OptionList { height: auto; max-height: 24; border: none; }
    """
    BINDINGS = [Binding("escape", "dismiss_none", "Close")]

    def __init__(self, title, items, keys=True):
        super().__init__()
        self.title_text, self.items, self.keys = title, items, keys

    def compose(self):
        with Vertical():
            yield Static(Text(self.title_text, style="bold"))
            yield OptionList(*[Option(f"{key_label(k):<6} {label}" if self.keys else label, id=f"item_{i}")
                               for i, (k, label) in enumerate(self.items)])

    def on_option_list_option_selected(self, event):
        self.dismiss(self.items[int(event.option.id.removeprefix("item_"))][0])

    def on_key(self, event):
        if self.keys and event.character in {k for k, _ in self.items}:
            event.stop()
            self.dismiss(event.character)

    def action_dismiss_none(self):
        self.dismiss(None)


class ListScreen(Screen):
    """A whole screen with a title, a list (one line per row, wrapped if long) and a line for messages at the bottom;
    Esc or q goes back."""
    DEFAULT_CSS = """
    ListScreen #heading { height: auto; padding: 0 1; background: $panel; }
    ListScreen OptionList { height: 1fr; border: none; }
    ListScreen #edit { display: none; height: 1; border: none; padding: 0 1; }
    ListScreen #edit.shown { display: block; }
    ListScreen #message { height: auto; padding: 0 1; }
    """
    BINDINGS = [Binding("escape,q", "close", "Back")]

    def __init__(self, app_):
        super().__init__()
        self.tracktor = app_
        self.mon = app_.mon

    def compose(self):
        yield Static(id="heading")
        yield OptionList()
        yield Input(id="edit")
        yield Static(id="message")

    def on_mount(self):
        self.draw()
        self.query_one(OptionList).focus()

    def say(self, text, error=False):
        self.query_one("#message", Static).update(Text(text, style="bold red" if error else ""))

    def fill(self, prompts):
        """Put the rows ([(Text, selectable)]) in the list, the highlight where it was (at first: the first row that
        can be chosen)."""
        ol = self.query_one(OptionList)
        index = ol.highlighted
        if index is None:
            index = next((i for i, (_, selectable) in enumerate(prompts) if selectable), None)
        ol.clear_options()
        ol.add_options([Option(t, disabled=not selectable) for t, selectable in prompts])
        if index is not None:
            ol.highlighted = min(index, len(prompts) - 1)

    def action_close(self):
        self.dismiss(None)


class SettingsScreen(ListScreen):
    """Esc > Settings: the rows of settings.py.  Enter changes one (a switch, a choice, a number typed, the columns or
    folders of a cluster); ← → move a switch, a choice or a number one step."""
    BINDINGS = [Binding("left", "step(-1)", show=False), Binding("right", "step(1)", show=False)]

    def draw(self):
        self.rows = settings.rows(self.mon.clusters)
        head = Text(tr("Settings"), style="bold")
        head.append("   " + tr("Enter: change · ← →: less / more · Esc: back"), style="dim")
        self.query_one("#heading", Static).update(head)
        self.fill([(styled(*settings.shown(r, self.mon.clusters, self.mon.prefs), wrap=True), r.editable())
                   for r in self.rows])

    def current(self):
        i = self.query_one(OptionList).highlighted
        return self.rows[i] if i is not None else None

    def changed(self, row, value):
        self.mon.change_setting(row, value)
        self.tracktor.settings_changed(row)
        self.draw()

    def action_step(self, direction):
        row = self.current()
        if row is None or not settings.enabled(row):
            self.app.bell()
            return
        new = settings.step(row, direction, self.mon.clusters, self.mon.prefs)
        if new is None:
            self.app.bell()
        else:
            self.changed(row, new)

    def on_option_list_option_selected(self, event):
        row = self.rows[event.option_index]
        if not settings.enabled(row):
            self.app.bell()
        elif row.kind in ("bool", "choice", "language", "welcome"):
            self.changed(row, settings.step(row, 1, self.mon.clusters, self.mon.prefs))
        elif row.kind == "number" or row.kind in settings.LISTS:
            box = self.query_one("#edit", Input)
            v = settings.value(row, self.mon.clusters, self.mon.prefs)
            box.value = ", ".join(v) if row.kind in settings.LISTS else str(v)
            lo, hi, unit = (settings.spec(row)[2:5] if row.kind == "number" else (None, None, None))
            box.placeholder = (tr("from {lo} to {hi} {unit}", lo=lo, hi=hi, unit=tr(unit)) if row.kind == "number"
                               else tr(settings.what_to_type(row)))
            box.add_class("shown")
            self.editing = row
            self.say(tr("Type the value and press Enter (Esc: leave it as it was)"))
            box.focus()
        elif row.kind == "columns":
            label, cols = settings.COLUMNS[row.key]
            hidden = settings.value(row, self.mon.clusters, self.mon.prefs)

            def done(shown):
                if shown is not None:
                    self.changed(row, [c for c in cols if c not in shown])
            self.app.push_screen(ColumnsScreen(f"{row.cluster}: {tr(label)}", cols, hidden), done)
        elif row.kind == "defaults":
            def done(answer):
                if answer == "y":
                    self.mon.restore_defaults()
                    self.tracktor.settings_changed(settings.Row("defaults"))
                    self.draw()
            self.app.push_screen(QuestionScreen(Question(
                tr("Restore the defaults"), tr("Put every setting of the window and of each cluster back to its "
                                               "default?"), (("y", tr("Yes")), ("n", tr("No"))))), done)

    def on_input_submitted(self, event):
        row = self.editing
        try:
            value = settings.parse(row, event.value)
        except ValueError as e:
            self.say(str(e), error=True)
            return
        self.close_edit()
        self.changed(row, value)

    def close_edit(self):
        box = self.query_one("#edit", Input)
        box.remove_class("shown")
        self.say("")
        self.query_one(OptionList).focus()

    def action_close(self):
        if self.query_one("#edit", Input).has_class("shown"):
            self.close_edit()
        else:
            self.dismiss(None)

    def on_key(self, event):
        if event.key == "escape" and self.query_one("#edit", Input).has_class("shown"):
            event.stop()
            self.close_edit()


class ColumnsScreen(ModalScreen):
    """Which columns a cluster's status panel shows: Enter or Space switches one, Esc keeps the choice."""
    DEFAULT_CSS = """
    ColumnsScreen { align: center middle; }
    ColumnsScreen > Vertical { width: auto; min-width: 30; max-width: 95%; height: auto; max-height: 95%;
                               border: thick $accent; background: $surface; padding: 0 1; }
    ColumnsScreen SelectionList { height: auto; max-height: 20; border: none; }
    """
    BINDINGS = [Binding("escape", "done", "Keep")]

    def __init__(self, title, cols, hidden):
        super().__init__()
        self.title_text, self.cols, self.hidden = title, cols, hidden

    def compose(self):
        with Vertical():
            yield Static(Text(self.title_text, style="bold"))
            yield SelectionList(*[(tr(c), c, c not in self.hidden) for c in self.cols])
            yield Static(Text(tr("Enter / Space: show or hide · Esc: done"), style="dim"))

    def action_done(self):
        self.dismiss(list(self.query_one(SelectionList).selected))


class ControlsScreen(ListScreen):
    """Esc > Controls (also the help): every key and what it does.  Enter on a command, then a key, gives it that
    key; the command that had it takes the old one."""

    def on_mount(self):
        self.capturing = None
        super().on_mount()

    def draw(self):
        km = self.mon.keymap
        head = Text(tr("Controls"), style="bold")
        head.append("   " + tr("Enter: change a key · Esc: back"), style="dim")
        self.query_one("#heading", Static).update(head)
        self.commands = [None] * len(FIXED) + list(COMMANDS) + ["reset"]
        prompts = [(Text(f"{k:<14} {tr(what)}", style="dim"), False) for k, what in FIXED]
        prompts += [(Text(f"{key_label(km.key(c)):<14} {tr(what)}"), True) for c, (_, what) in COMMANDS.items()]
        prompts.append((Text(tr("Restore the default keys")), True))
        prompts.append((Text(tr("The mouse works too: click a line, a tab or a button; the wheel scrolls."),
                             style="dim"), False))
        self.commands.append(None)
        self.fill(prompts)

    def on_option_list_option_selected(self, event):
        command = self.commands[event.option_index]
        if command == "reset":
            self.mon.keymap.reset()
            self.keys_changed()
            self.say(tr("The default keys are back."))
        elif command:
            self.capturing = command
            self.say(tr("Press the new key for «{what}»   (Esc: leave it)", what=tr(COMMANDS[command][1])))
            self.query_one(OptionList).disabled = True
            self.set_focus(None)

    def on_key(self, event):
        if not self.capturing:
            return
        event.stop()
        event.prevent_default()
        command, self.capturing = self.capturing, None
        ol = self.query_one(OptionList)
        ol.disabled = False
        ol.focus()
        if event.key == "escape":
            self.say("")
            return
        key = event.character if event.character and len(event.character) == 1 and event.character.isprintable() \
            else event.key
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
        self.tracktor.keys_changed()
        self.draw()
