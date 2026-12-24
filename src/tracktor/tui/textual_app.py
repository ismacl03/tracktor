"""Tracktor in the terminal with Textual (`tracktor --tui textual`): Running / History on top, the log of the chosen
job below.  What is shown and done comes from model.Monitor; this module only draws it and reads the keys."""
import subprocess, time

from rich.highlighter import Highlighter
from rich.text import Text
from textual.app import App, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Log, OptionList, Static, Tab, Tabs
from textual.widgets.option_list import Option

from ..config import S, cset, fmt_hours
from ..local import log_line_level
from ..rows import HIST_COLS, RUN_COLS
from ..ssh import kill_active
from .model import KEYS, LABELS, NAVIGATION, TABS, Monitor, nearest

STYLES = {"red": "red", "grey": "grey50", "orange": "dark_orange", "bold": "bold", "dim": "dim"}
NOTICE_STYLES = {"ok": "green", "error": "bold red", "info": ""}
NO_JOB = "Choose a job to see its log   (↑ ↓ · Enter: unfold or its actions · ? : all the keys)"


def run():
    app = TracktorApp(Monitor())
    try:
        app.run()
    finally:
        kill_active()
    return 0


def styled(line):
    """A model.Line as Rich text, on one line."""
    t = Text(line.text, no_wrap=True, overflow="ellipsis")
    for start, end, name in line.styles:
        t.stylize(STYLES[name], start, end)
    return t


class LogColours(Highlighter):
    """Error lines in red and warnings in orange (as in the window), and what is searched for."""

    def __init__(self):
        super().__init__()
        self.find = ""

    def highlight(self, text):
        level = log_line_level(text.plain)
        if level:
            text.stylize("red" if level == "error" else "dark_orange")
        if self.find:
            text.highlight_words([self.find], "black on yellow", case_sensitive=False)


class JobList(OptionList):
    """The list of a tab.  Enter is ours (unfold, or the actions of a job); a click only selects."""
    BINDINGS = [Binding("enter", "open", "Unfold / actions", show=False)]

    def action_open(self):
        self.app.open_line()


class QuestionScreen(ModalScreen):
    """A question before an action: a button per answer (also its key); Esc answers the last one (no / cancel)."""
    DEFAULT_CSS = """
    QuestionScreen { align: center middle; }
    QuestionScreen > Vertical { width: 90%; max-width: 110; height: auto; max-height: 90%;
                                border: thick $accent; background: $surface; padding: 1 2; }
    QuestionScreen VerticalScroll { height: auto; max-height: 20; }
    QuestionScreen Horizontal { height: auto; margin-top: 1; }
    QuestionScreen Button { margin-right: 2; }
    """
    BINDINGS = [Binding("escape", "dismiss_last", "Cancel")]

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

    def action_dismiss_last(self):
        self.dismiss(self.question.choices[-1][0])


class MenuScreen(ModalScreen):
    """A menu: [(answer, label)]; Enter or the answer's own key picks one, Esc nothing."""
    DEFAULT_CSS = """
    MenuScreen { align: center middle; }
    MenuScreen > Vertical { width: auto; min-width: 40; max-width: 90%; height: auto; border: thick $accent;
                            background: $surface; padding: 0 1; }
    MenuScreen OptionList { height: auto; max-height: 24; border: none; }
    """
    BINDINGS = [Binding("escape", "dismiss_none", "Close")]

    def __init__(self, title, items, keys=True):
        super().__init__()
        self.title_text, self.items, self.keys = title, items, keys

    def compose(self):
        with Vertical():
            yield Static(Text(self.title_text, style="bold"))
            yield OptionList(*[Option(f"{k}   {label}" if self.keys else label, id=f"item_{i}")
                               for i, (k, label) in enumerate(self.items)])

    def on_option_list_option_selected(self, event):
        self.dismiss(self.items[int(event.option.id.removeprefix("item_"))][0])

    def on_key(self, event):
        if self.keys and event.character in {k for k, _ in self.items}:
            event.stop()
            self.dismiss(event.character)

    def action_dismiss_none(self):
        self.dismiss(None)


class HelpScreen(ModalScreen):
    """All the keys."""
    DEFAULT_CSS = """
    HelpScreen { align: center middle; }
    HelpScreen > VerticalScroll { width: 90%; max-width: 100; height: auto; max-height: 90%;
                                  border: thick $accent; background: $surface; padding: 1 2; }
    """
    BINDINGS = [Binding("escape,q,question_mark", "dismiss", "Close")]

    def compose(self):
        t = Text("Keys\n\n", style="bold")
        for k, what in NAVIGATION + [(k, what) for k, (_, what) in KEYS.items()]:
            t.append(f"{k:>14}   ", style="bold")
            t.append(what + "\n")
        t.append("\nThe mouse works too: click a line, a tab or a button; the wheel scrolls.", style="dim")
        with VerticalScroll():
            yield Static(t)


class TracktorApp(App):
    """Running / History (tabs) on top, the log of the chosen job below, a status line and the last notice above."""
    TITLE = "Tracktor"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    #status { height: 1; padding: 0 1; background: $panel; }
    #notice { height: 1; padding: 0 1; }
    Tabs { height: 2; }
    #search, #find { display: none; height: 1; border: none; padding: 0 1; }
    #search.shown, #find.shown { display: block; }
    JobList { height: 1fr; border: none; padding: 0; }
    #title { height: auto; max-height: 5; padding: 0 1; background: $panel; }
    Log { height: 1fr; padding: 0 1; }
    """
    BINDINGS = ([Binding("q", "quit", "Quit"), Binding("tab", "other_tab", "Running/History", priority=True),
                 Binding("m", "menu", "Actions"), Binding("slash", "search", "Search"),
                 Binding("f", "filter", "Errors/OK", show=False), Binding("s", "sort", "Sort"),
                 Binding("ctrl+f", "find", "Find in log"), Binding("n", "find_step(1)", show=False),
                 Binding("N", "find_step(-1)", show=False), Binding("question_mark", "help", "Keys"),
                 Binding("left_square_bracket", "log_scroll(-1)", show=False),
                 Binding("right_square_bracket", "log_scroll(1)", show=False),
                 Binding("left_curly_bracket", "log_home", show=False),
                 Binding("right_curly_bracket", "log_end", show=False)]
                + [Binding(k, f"key('{k}')", show=False) for k in KEYS])

    def __init__(self, monitor):
        super().__init__()
        self.mon = monitor
        self.tab = "run"
        self.keys = {tab: None for tab in TABS}      # the selected line of each tab, by its key …
        self.where = {tab: 0 for tab in TABS}        # … and its place, in case it is gone
        self.lines = []                              # the lines of the list shown
        self.stream = "out"                          # .out or .err of the chosen cluster job
        self.log_shown = None                        # (what, text) now in the log, not to write it again
        self.colours = LogColours()
        self.matches, self.match_index = [], -1      # lines of the log with what is searched for

    def compose(self):
        yield Static(id="status")
        yield Static(id="notice")
        yield Tabs(*[Tab(name, id=tab) for tab, name in TABS.items()])
        yield Input(placeholder="Search the history (name, job id, state…)   Enter: keep   Esc: clear", id="search")
        yield JobList(id="jobs")
        yield Static(NO_JOB, id="title")
        yield Log(id="log", highlight=True, auto_scroll=False)
        yield Input(placeholder="Find in the log   Enter: next   Esc: close", id="find")
        yield Footer()

    def check_action(self, action, parameters):
        """While a question, a menu or the help is open, the list behind does not react: Textual already keeps the
        app's keys away from them, but not Tab, which is a priority key here (q still quits)."""
        return action == "quit" or len(self.screen_stack) == 1

    def on_mount(self):
        self.query_one(Log).highlighter = self.colours
        self.tick()
        self.set_interval(S["local_every"], self.tick)
        self.query_one(JobList).focus()

    def tick(self):
        self.mon.refresh()
        self.redraw()

    def redraw(self):
        self.query_one("#status", Static).update(Text("Tracktor   ·   " + self.mon.status, no_wrap=True,
                                                      overflow="ellipsis"))
        self.query_one("#notice", Static).update(self.last_notice())
        filters = ([self.mon.shown] if self.mon.shown != "All" else []) + ([f"«{self.mon.search}»"]
                                                                        if self.mon.search else [])
        self.query_one("#hist", Tab).label = "History" + (f"  ({', '.join(filters)})" if filters else "")
        self.draw_list()
        self.draw_log()

    def last_notice(self):
        if not self.mon.notices:
            return Text("Jobs that start or finish are announced here", style="dim", no_wrap=True)
        t, text, level = self.mon.notices[-1]
        notice = Text(time.strftime("%H:%M  ", time.localtime(t)), style="dim", no_wrap=True, overflow="ellipsis")
        notice.append(text, style=NOTICE_STYLES[level])
        return notice

    # ── the list ──
    def draw_list(self):
        jl = self.query_one(JobList)
        lines = self.mon.lines(self.tab, max(jl.scrollable_content_region.width - 1, 30))
        if [(l.key, bool(l.payload)) for l in lines] == [(l.key, bool(l.payload)) for l in self.lines]:
            for i, (new, old) in enumerate(zip(lines, self.lines)):
                if new != old:
                    jl.replace_option_prompt_at_index(i, styled(new))
            self.lines = lines
            return
        y = jl.scroll_y
        self.lines = lines
        jl.clear_options()
        jl.add_options([Option(styled(l), disabled=not l.payload) for l in lines])
        index = nearest(lines, self.keys[self.tab], self.where[self.tab])
        if index is not None:
            jl.highlighted = index
            jl.scroll_to(y=min(y, jl.max_scroll_y), animate=False)
            jl.scroll_to_highlight()

    def current(self):
        """The selected line (or None)."""
        i = self.query_one(JobList).highlighted
        return self.lines[i] if i is not None and i < len(self.lines) else None

    def on_option_list_option_highlighted(self, event):
        if event.option_list.id != "jobs" or event.option_index >= len(self.lines):
            return
        line = self.lines[event.option_index]
        self.where[self.tab] = event.option_index
        if line.key == self.keys[self.tab]:
            return                                   # the list was rebuilt: same line, nothing to do
        self.keys[self.tab] = line.key
        if line.payload and line.payload["kind"] != "group":
            self.choose(line.payload)

    def on_option_list_option_selected(self, event):
        """A click on a group or an array (Enter is JobList.action_open)."""
        line = self.current()
        if event.option_list.id == "jobs" and line and self.mon.toggle(self.tab, line):
            self.draw_list()

    def open_line(self):
        line = self.current()
        if line is None:
            return
        if self.mon.toggle(self.tab, line):
            self.draw_list()
        else:
            self.action_menu()

    def on_tabs_tab_activated(self, event):
        self.tab = event.tab.id
        self.lines = []
        self.draw_list()
        if not isinstance(self.focused, Input):          # "/" opens the search and then changes the tab
            self.set_focus(self.query_one(JobList))

    def action_other_tab(self):
        self.query_one(Tabs).active = "hist" if self.tab == "run" else "run"

    def on_resize(self, event):
        self.lines = []
        self.draw_list()

    # ── the log ──
    def choose(self, payload):
        if payload.get("key") != (self.mon.chosen or {}).get("key"):
            self.stream, self.log_shown = "out", None        # another job: its output first
        self.mon.chosen = payload
        self.draw_log()

    def draw_log(self):
        p, log, title = self.mon.chosen, self.query_one(Log), self.query_one("#title", Static)
        if not p:
            title.update(NO_JOB)
            if self.log_shown is not None:
                log.clear(); self.log_shown = None
            return
        lines, text = self.mon.log(p, self.stream)
        t = Text(no_wrap=True, overflow="ellipsis")
        for i, l in enumerate(lines):
            t.append(("\n" if i else "") + l, style="bold" if i == 0 else "dim" if i > 1 else "")
        if self.colours.find:
            where = f"{self.match_index + 1}/{len(self.matches)}" if self.matches else "not found"
            t.append(f"\nfind «{self.colours.find}»: {where}   (Enter / n: next · N: previous · Esc: close)",
                     style="black on yellow")
        title.update(t)
        what = (p.get("key"), self.stream, self.colours.find)
        if self.log_shown == (what, text):
            return
        same_job = self.log_shown is not None and self.log_shown[0][:2] == what[:2]
        at_end = not same_job or log.scroll_y >= log.max_scroll_y - 1
        y = log.scroll_y
        log.clear()
        log.write_lines(text.split("\n"), scroll_end=False)
        if at_end and not self.colours.find:
            log.scroll_end(animate=False)
        else:
            log.scroll_to(y=y, animate=False)
        self.log_shown = (what, text)
        self.matches = [i for i, l in enumerate(text.split("\n")) if self.colours.find and
                        self.colours.find.lower() in l.lower()]

    def action_log_scroll(self, direction):
        log = self.query_one(Log)
        log.scroll_to(y=log.scroll_y + direction * max(log.size.height // 2, 1), animate=False)

    def action_log_home(self):
        self.query_one(Log).scroll_home(animate=False)

    def action_log_end(self):
        self.query_one(Log).scroll_end(animate=False)              # and it follows the end again

    # ── actions ──
    def action_key(self, key):
        line = self.current()
        p = line.payload if line else None
        if key in "oe" and (p or {}).get("kind") != "cluster" and (self.mon.chosen or {}).get("kind") == "cluster":
            p = self.mon.chosen                      # .out / .err of the log shown, wherever the cursor is
        action = self.mon.action_for_key(self.tab, p, key)
        if action is None:
            self.bell()
            return
        self.do(action, p)

    def do(self, action, p):
        if action in ("out", "err"):
            self.choose(p)
            self.stream, self.log_shown = action, None
            self.draw_log()
            return
        if action == "login":
            self.login(p)
            return
        question = self.mon.question(action, p)
        if question is None:
            self.mon.do(action, p)
            self.redraw()
            return

        def answered(answer):
            self.mon.do(action, p, question, answer)
            self.redraw()
        self.push_screen(QuestionScreen(question), answered)

    def login(self, p):
        c, argv = self.mon.login_argv(p)
        if c is None:
            return
        try:
            with self.suspend():
                print(f"Logging in to {c['name']} ({c['host']})…\n", flush=True)
                ok = subprocess.run(argv).returncode == 0
                print(f"\nConnected: the connection stays open for {fmt_hours(cset(c, 'persist_hours'))}." if ok
                      else "\nCould not connect.")
                input("Press Enter to go back to Tracktor.")
        except SuspendNotSupported:
            self.mon.notice(f"{c['name']}: log in from another terminal with:  {' '.join(argv)}", "error")
        self.mon.logged_in(c)
        self.redraw()

    def action_menu(self):
        line = self.current()
        actions = self.mon.actions(self.tab, line.payload if line else None)
        if not actions:
            self.bell()
            return
        what = line.payload.get("label") or line.payload.get("group", "")

        def picked(key):
            if key:
                self.do(dict(actions)[key], line.payload)
        self.push_screen(MenuScreen(what, [(k, LABELS[a]) for k, a in actions]), picked)

    def action_sort(self):
        heads = RUN_COLS if self.tab == "run" else HIST_COLS
        items = [(str(i), head) for i, head in enumerate(heads)] + [("usual", "The usual order")]

        def picked(col):
            if col == "usual":
                self.mon.sort[self.tab] = None
            elif col is not None:
                self.mon.sort_by(self.tab, int(col))
            self.lines = []
            self.draw_list()
        self.push_screen(MenuScreen("Sort by (again: reverse)", items, keys=False), picked)

    def action_filter(self):
        self.mon.next_shown()
        self.mon.refresh()
        self.redraw()

    def action_search(self):
        if self.tab != "hist":
            self.query_one(Tabs).active = "hist"
        box = self.query_one("#search", Input)
        box.value = self.mon.search
        box.add_class("shown")
        self.set_focus(box)              # now, not later: what is typed next is the search, not commands

    def action_help(self):
        self.push_screen(HelpScreen())

    def on_input_changed(self, event):
        if event.input.id == "search":
            self.mon.search = event.value
            self.mon.refresh()
            self.redraw()
        elif event.input.id == "find":
            self.colours.find = event.value
            self.log_shown = None
            self.draw_log()
            self.match_index = -1
            self.action_find_step(1)

    def on_input_submitted(self, event):
        if event.input.id == "find":
            self.action_find_step(1)
        else:
            self.query_one(JobList).focus()

    def on_key(self, event):
        """Esc in a search box: clear it and close it."""
        box = self.focused
        if event.key == "escape" and isinstance(box, Input):
            event.stop()
            box.value = ""
            box.remove_class("shown")
            self.query_one(JobList).focus()

    # ── find in the log ──
    def action_find(self):
        box = self.query_one("#find", Input)
        box.add_class("shown")
        self.set_focus(box)

    def action_find_step(self, step):
        if not self.matches:
            if self.colours.find:
                self.bell()
            return
        self.match_index = (self.match_index + step) % len(self.matches)
        self.query_one(Log).scroll_to(y=max(self.matches[self.match_index] - 2, 0), animate=False)
        self.draw_log()
