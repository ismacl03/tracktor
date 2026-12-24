"""Tracktor in the terminal with Textual (`tracktor --tui textual`): three panes, the jobs (Running / History), the
log and the charts of the selected job (selected with the keys or a click), side by side or one at a time as the
terminal allows (model.layout).  What is shown and done comes from model.Monitor; this module only draws it and reads
the keys (the boxes and screens over it are in textual_screens.py)."""
import subprocess, time

from rich.highlighter import Highlighter
from rich.style import Style
from rich.text import Text
from textual.app import App, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Vertical
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Input, Log, OptionList, Static, Tab, Tabs
from textual.widgets.option_list import Option

from . import tractor
from ..config import S, cset, fmt_hours
from ..local import log_line_level
from ..ssh import kill_active
from .keys import COMMANDS
from .lang import LANGUAGES, language, tr
from .model import PANES, TABS, Monitor, Question, job_position, layout, nearest, next_job, normal_size, panes_shown
from .settings import Row
from .textual_screens import ControlsScreen, MenuScreen, QuestionScreen, SettingsScreen, styled

NOTICE_STYLES = {"ok": "green", "error": "bold red", "info": ""}
ORDER = list(PANES)                  # the panes in the order of Tab
APP_COMMANDS = {"pane", "history", "menu", "search", "filter", "sort", "find", "find_next", "find_prev", "log_up",
                "log_down", "log_start", "log_end", "wrap", "zoom", "chart", "full", "help", "quit"}
FULL_SCREEN_COMMANDS = {"full", "zoom", "chart", "pane", "help", "quit"}   # the keys that work in full screen


def run():
    app = TracktorApp(Monitor())
    try:
        app.run()
    finally:
        app.mon.quit()
        kill_active()
    return 0


def line_text(line):
    return styled(line.text, line.styles)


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
    """The list of a tab.  Enter is ours (unfold, or open the job); ← → move the log sideways, from here too (on a
    phone the log is read under the list); a click only selects."""
    BINDINGS = [Binding("enter", "open", show=False), Binding("left", "app.sideways(-1)", show=False),
                Binding("right", "app.sideways(1)", show=False)]

    def action_open(self):
        self.app.open_line()


class LogView(Log):
    """The log: ← → move it sideways a third of its width.  Without a job, the tractor drives about in its place."""
    BINDINGS = [Binding("left", "sideways(-1)", show=False), Binding("right", "sideways(1)", show=False)]
    wanted_x = 0             # where it goes sideways once its lines, just written again, are measured

    frame, picture = 0, None                      # of the tractor: its number and its lines (None: a log is shown)

    def on_mount(self):
        self.watch(self, "virtual_size", self.go_back_sideways, init=False)
        self.tractor_timer = self.set_interval(tractor.FRAME_S, self.next_frame, pause=True)

    def show_tractor(self, shown):
        if shown == (self.picture is not None):
            return
        self.set_class(shown, "-tractor")                      # nothing to scroll: its bars are not seen
        if shown:
            self.frame = 0
            self.draw_tractor()
            self.tractor_timer.resume()
        else:
            self.picture = None
            self.tractor_timer.pause()
            self.refresh()

    def next_frame(self):
        """It waits while something else is over it (the welcome box) or the log is hidden."""
        if self.app.screen is self.screen and self.screen.maximized is None and self.size.width:
            self.frame += 1
            self.draw_tractor()

    def draw_tractor(self):
        still = self.app.animation_level == "none"             # TEXTUAL_ANIMATIONS=none: parked
        size = self.scrollable_content_region
        self.picture = tractor.frame(tractor.PARKED - 1 if still else self.frame, size.width, size.height)
        self.refresh()

    def render_line(self, y):
        if self.picture is None:
            return super().render_line(y)
        line = styled(*self.picture[y]) if y < len(self.picture) else Text()
        return Strip(line.render(self.app.console)).adjust_cell_length(self.size.width).apply_style(self.rich_style)

    def go_back_sideways(self, size):
        """Textual measures the lines in a thread: before that the log has no width, and it cannot move sideways."""
        if self.wanted_x and size.width:
            x, self.wanted_x = self.wanted_x, 0
            self.call_after_refresh(self.scroll_to, x=x, animate=False)

    def action_sideways(self, direction):
        self.wanted_x = 0
        self.scroll_to(x=max(self.scroll_x + direction * max(self.size.width // 3, 4), 0), animate=False)


class ProgressView(Widget, can_focus=True):
    """The charts of the selected job, redrawn for its size (model.progress_view): in boxes in a terminal of a normal
    size and in full screen (Enter, or F, maximizes it; Esc or Enter again goes back).  The arrows go to the job
    before or after it in the list, also in full screen."""
    BINDINGS = [Binding("up,left", "app.step_job(-1)", show=False),
                Binding("down,right", "app.step_job(1)", show=False),
                Binding("enter", "app.command('full')", show=False)]

    def render(self):
        full = self.is_maximized
        lines = self.app.mon.progress_view(self.size.width, self.size.height, self.app.boxed or full, full,
                                           self.app.position() if full else "")
        t = Text(no_wrap=True, overflow="ellipsis")
        for i, line in enumerate(lines):
            t.append("\n" if i else "")
            t.append(line_text(line))
        return t

    def action_chart(self, step):
        self.app.mon.next_chart(step)
        self.refresh()


class TracktorApp(App):
    """The panes (model.layout decides which and where), a status line and the last notice on top, the keys below."""
    TITLE = "Tracktor"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    #status { height: 1; padding: 0 1; background: $panel; }
    #notice { height: 1; padding: 0 1; }
    #panes { height: 1; padding: 0 1; }
    #body { height: 1fr; layout: vertical; }
    #body.-three, #body.-side { layout: horizontal; }
    #left { height: 1fr; width: 1fr; layout: vertical; }
    #body.-side #left { layout: horizontal; }
    #body.-three #left { width: 3fr; }
    #jobs_pane, #log_pane, #progress_pane { height: 1fr; width: 1fr; }
    #body.-three #progress_pane { width: 2fr; border-left: vkey $panel; }
    #body.-side #log_pane, #body.-side #progress_pane { border-left: vkey $panel; }
    #body.-boxed #jobs_pane, #body.-boxed #log_pane { border: solid $foreground 30%; border-title-color: $text-accent;
                                                      border-title-style: bold; }
    #body.-boxed #jobs_pane:focus-within, #body.-boxed #log_pane:focus-within { border: solid $accent; }
    #body.-boxed #progress_pane { border-left: none; }
    #body.-boxed ProgressView, ProgressView.-maximized { padding: 0; }
    .-hidden { display: none; }
    Tabs { height: 2; }
    #search, #find { display: none; height: 1; border: none; padding: 0 1; }
    #search.shown, #find.shown { display: block; }
    JobList { height: 1fr; border: none; padding: 0; }
    #title { height: auto; max-height: 5; padding: 0 1; background: $panel; }
    LogView { height: 1fr; padding: 0 1; }
    LogView.-tractor { scrollbar-background: $surface; scrollbar-background-hover: $surface;
                       scrollbar-corner-color: $surface; }
    ProgressView { height: 1fr; padding: 0 1; }
    ProgressView:focus { background-tint: $foreground 5%; }
    #hints { height: 1; padding: 0 1; background: $panel; }
    """
    BINDINGS = ([Binding("escape", "escape", show=False)] +
                [Binding(key, f"command('{c}')", id=c, show=False, priority=c == "pane")
                 for c, (key, _) in COMMANDS.items()])

    def __init__(self, monitor):
        super().__init__()
        self.mon = monitor
        self.tab = "run"
        self.focus_pane, self.mode = "jobs", None
        self.second = "log"                          # the log or the progress, beside the list (model.panes_shown)
        self.keys = {tab: None for tab in TABS}      # the selected line of each tab, by its key …
        self.where = {tab: 0 for tab in TABS}        # … and its place, in case it is gone
        self.lines = []                              # the lines of the list shown
        self.stream = "out"                          # .out or .err of the chosen cluster job
        self.log_shown = None                        # (what, text) now in the log, not to write it again
        self.log_job = None                          # (job, stream) last written in the log
        self.wrap = S["wrap_log"]
        self.colours = LogColours()
        self.matches, self.match_index = [], -1      # lines of the log with what is searched for
        self.timer = None
        self.boxed = False                           # a terminal of a normal size: panes in boxes (model.normal_size)

    def compose(self):
        yield Static(id="status")
        yield Static(id="notice")
        yield Static(id="panes")
        with Vertical(id="body"):
            with Vertical(id="left"):
                with Vertical(id="jobs_pane"):
                    yield Tabs(*[Tab(tr(name), id=tab) for tab, name in TABS.items()])
                    yield Input(id="search")
                    yield JobList(id="jobs")
                with Vertical(id="log_pane"):
                    yield Static(id="title")
                    yield LogView(id="log", highlight=True, auto_scroll=False)
                    yield Input(id="find")
            with Vertical(id="progress_pane"):
                yield ProgressView(id="progress")
        yield Static(id="hints")

    def check_action(self, action, parameters):
        """While a box or another screen is open, the main screen does not react to its keys: Textual already keeps
        the app's keys away from them, but not Tab, which is a priority key here (q still quits).  With the progress
        in full screen, only the keys for it work."""
        if action == "command" and parameters and parameters[0] == "quit":
            return True
        if self.screen.maximized is not None:
            return action in ("sideways", "step_job") or action == "command" and parameters[0] in FULL_SCREEN_COMMANDS
        return len(self.screen_stack) == 1

    def on_mount(self):
        self.query_one(LogView).highlighter = self.colours
        self.keys_changed()
        self.arrange()
        self.tick()
        self.timer = self.set_interval(S["local_every"], self.tick)
        self.query_one(JobList).focus()
        if self.mon.prefs["welcome"]:
            title, text = self.mon.welcome()
            question = Question(title, text, (("y", tr("Start")), ("n", tr("Do not show this again"))), cancel="y")
            self.push_screen(QuestionScreen(question), lambda answer: self.mon.welcome_shown(answer != "n"))

    def tick(self):
        self.mon.refresh()
        self.redraw()

    def redraw(self):
        self.query_one("#status", Static).update(Text("Tracktor   ·   " + self.mon.status, no_wrap=True,
                                                      overflow="ellipsis"))
        self.query_one("#notice", Static).update(self.last_notice())
        self.query_one("#hist", Tab).label = self.mon.tab_title("hist")
        self.draw_list()
        self.draw_log()
        self.query_one(ProgressView).refresh()

    def last_notice(self):
        if not self.mon.notices:
            return Text(tr("Jobs that start or finish are announced here"), style="dim", no_wrap=True)
        t, text, level = self.mon.notices[-1]
        notice = Text(time.strftime("%H:%M  ", time.localtime(t)), style="dim", no_wrap=True, overflow="ellipsis")
        notice.append(text, style=NOTICE_STYLES[level])
        return notice

    # ── the panes ──
    def arrange(self):
        """Show the panes that fit (model.layout) and say which one has the focus."""
        self.mode = layout(self.size.width, self.size.height)
        self.boxed = normal_size(self.size.width, self.size.height)
        shown = panes_shown(self.mode, self.focus_pane, self.second)
        body = self.query_one("#body")
        for mode in ("three", "side", "stacked", "single"):
            body.set_class(mode == self.mode, f"-{mode}")
        body.set_class(self.boxed, "-boxed")
        for pane in PANES:
            self.query_one(f"#{pane}_pane").set_class(pane not in shown, "-hidden")
        self.query_one("#left").set_class("jobs" not in shown and "log" not in shown, "-hidden")
        bar = self.query_one("#panes", Static)
        bar.set_class(self.mode == "three" and self.boxed, "-hidden")     # every pane is there, in its box
        t = Text(no_wrap=True, overflow="ellipsis")
        for i, (pane, name) in enumerate(PANES.items()):
            t.append(" │ " if i else "", style="dim")
            look = "reverse bold" if pane == self.focus_pane else "bold" if pane in shown else "dim"
            t.append(f" {tr(name)} ", style=Style.parse(look) + Style(meta={"@click": f"app.pane('{pane}')"}))
        t.append(f"    {tr('{key}: next pane', key=self.mon.key('pane'))}", style="dim")
        bar.update(t)
        self.draw_hints()
        self.call_after_refresh(self.arranged)

    def draw_hints(self):
        """The keys of the pane with the focus, at the bottom (a click or a tap on one does the same)."""
        actions = {"escape": "app.escape", "open": "app.open_line", "left": "app.sideways(-1)",
                   "right": "app.sideways(1)"}
        hints = Text(no_wrap=True, overflow="ellipsis")
        for i, (key, what, action) in enumerate(self.mon.hints(self.focus_pane)):
            click = Style(meta={"@click": actions.get(action, f"app.command('{action}')")})
            hints.append("  ·  " if i and key != "▶" else " " if i else "", style="dim")
            hints.append(key, style=Style(bold=True) + click)
            hints.append(f" {what}" if what else "", style=click)
        self.query_one("#hints", Static).update(hints)

    def arranged(self):
        """Once the panes have their new sizes: the list and the log drawn again for them."""
        self.lines, self.log_shown = [], None
        self.redraw()

    def action_pane(self, pane):
        """Give the focus to a pane (and show it if it was hidden)."""
        self.focus_pane = pane
        if pane != "jobs":
            self.second = pane
        self.arrange()
        self.set_focus(self.query_one({"jobs": JobList, "log": LogView, "progress": ProgressView}[pane]))

    def on_descendant_focus(self, event):
        """A click (or Tab in Textual's own way) gave the focus to a pane."""
        for pane, widget in (("jobs", JobList), ("log", LogView), ("progress", ProgressView)):
            if isinstance(event.widget, widget) and pane != self.focus_pane:
                self.focus_pane = pane
                if pane != "jobs":
                    self.second = pane
                self.arrange()

    def on_resize(self, event):
        self.arrange()

    # ── the list ──
    def draw_list(self):
        jl = self.query_one(JobList)
        lines = self.mon.lines(self.tab, max(jl.scrollable_content_region.width - 1, 30))
        if [(l.key, bool(l.payload)) for l in lines] == [(l.key, bool(l.payload)) for l in self.lines]:
            for i, (new, old) in enumerate(zip(lines, self.lines)):
                if new != old:
                    jl.replace_option_prompt_at_index(i, line_text(new))
            self.lines = lines
            return
        y = jl.scroll_y
        self.lines = lines
        jl.clear_options()
        jl.add_options([Option(line_text(l), disabled=not l.payload) for l in lines])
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
        """Enter: unfold a group or an array; on a job, its charts where the log was (the list keeps the keys, so that
        moving in it shows each job's charts), or in full screen if they were already there."""
        line = self.current()
        if line is None or not line.payload:
            return
        if self.mon.toggle(self.tab, line):
            self.draw_list()
            return
        if self.mode == "single":
            self.action_pane("progress")
        elif self.mode == "three" or self.second == "progress":
            self.command_full()
        else:
            self.second = "progress"
            self.arrange()

    def step_job(self, step):
        """The job before (-1) or after (+1) the selected one, in the list: its log and its charts."""
        target = next_job(self.lines, self.query_one(JobList).highlighted, step)
        if target is None:
            self.bell()
        else:
            self.query_one(JobList).highlighted = target

    def action_step_job(self, step):
        self.step_job(step)

    def position(self):
        """Where the selected job is in its list ("3/12")."""
        return job_position(self.lines, (self.mon.chosen or {}).get("key"))

    def on_tabs_tab_activated(self, event):
        self.tab = event.tab.id
        self.lines = []
        self.draw_list()
        if not isinstance(self.focused, Input) and self.focus_pane == "jobs":   # "/" opens the search first
            self.set_focus(self.query_one(JobList))

    def other_tab(self):
        self.query_one(Tabs).active = "hist" if self.tab == "run" else "run"

    # ── the log ──
    def choose(self, payload):
        if payload.get("key") != (self.mon.chosen or {}).get("key"):
            self.stream, self.log_shown = "out", None        # another job: its output first
        self.mon.chosen = payload
        self.draw_log()
        self.query_one(ProgressView).refresh()                # its charts too

    def draw_log(self):
        p, log, title = self.mon.chosen, self.query_one(LogView), self.query_one("#title", Static)
        self.query_one("#log_pane").border_title = Text(tr("Log") + (f" · {p['label']}" if p else ""))
        if not p:
            title.update(tr("Choose a job to see its log   (↑ ↓ · Enter: open it · Esc: menu · {help}: all the keys)",
                            help=self.mon.key("help")))
            if self.log_shown is not None:
                log.clear(); self.log_shown = None
            log.show_tractor(True)
            return
        log.show_tractor(False)
        lines, text = self.mon.log(p, self.stream)
        t = Text(no_wrap=True, overflow="ellipsis")
        for i, l in enumerate(lines):
            t.append(("\n" if i else "") + l, style="bold" if i == 0 else "dim" if i > 1 else "")
        if self.colours.find:
            where = f"{self.match_index + 1}/{len(self.matches)}" if self.matches else tr("not found")
            t.append("\n" + tr("find «{what}»: {where}   (Enter / {next}: next · {prev}: previous · Esc: close)",
                               what=self.colours.find, where=where, next=self.mon.key("find_next"),
                               prev=self.mon.key("find_prev")), style="black on yellow")
        title.update(t)
        width = max(log.scrollable_content_region.width, 10)
        what = (p.get("key"), self.stream, self.colours.find, self.wrap and width)
        if self.log_shown == (what, text):
            return
        same_job = self.log_shown is None and self.log_job == what[:2] or \
            self.log_shown is not None and self.log_shown[0][:2] == what[:2]
        at_end = not same_job or log.scroll_y >= log.max_scroll_y - 1
        x, y = (log.wanted_x or log.scroll_x, log.scroll_y) if same_job else (0, 0)       # sideways: where it was
        rows = text.split("\n")
        if self.wrap:
            rows = [r[i:i + width] for r in rows for i in range(0, max(len(r), 1), width)]
        log.clear()
        log.wanted_x = x
        log.write_lines(rows, scroll_end=False)
        if at_end and not self.colours.find:
            log.scroll_end(animate=False)
        else:
            log.scroll_to(y=y, animate=False)
        self.log_job = what[:2]
        self.log_shown = (what, text)
        self.matches = [i for i, l in enumerate(rows) if self.colours.find and self.colours.find.lower() in l.lower()]

    # ── the keys ──
    def action_command(self, command):
        """A key of keys.COMMANDS: what the interface does itself, or an action on the selected line."""
        if command in APP_COMMANDS:
            getattr(self, f"command_{command}")()
            return
        line = self.current()
        p = line.payload if line else None
        if command in ("out", "err") and (p or {}).get("kind") != "cluster" and \
                (self.mon.chosen or {}).get("kind") == "cluster":
            p = self.mon.chosen                      # .out / .err of the log shown, wherever the cursor is
        action = self.mon.action_for(self.tab, p, command)
        if action is None:
            self.bell()
            return
        self.do(action, p)

    def action_escape(self):
        """Esc: close the search or the find box if one is open; else the menu."""
        box = self.focused
        if isinstance(box, Input):
            box.value = ""
            box.remove_class("shown")
            self.set_focus(self.query_one(JobList if box.id == "search" else LogView))
            return
        items = [("settings", tr("Settings")), ("controls", tr("Controls (keys)")),
                 ("language", f"{tr('Language')}: {LANGUAGES[language()]}"), ("quit", tr("Quit"))]

        def picked(answer):
            if answer == "settings":
                self.push_screen(SettingsScreen(self))
            elif answer == "controls":
                self.push_screen(ControlsScreen(self))
            elif answer == "language":
                self.push_screen(MenuScreen(tr("Language"), list(LANGUAGES.items()), keys=False), self.language)
            elif answer == "quit":
                self.exit()
        self.push_screen(MenuScreen("Tracktor", items, keys=False), picked)

    def language(self, code):
        if code:
            self.mon.change_setting(Row("language"), code)
            self.settings_changed(Row("language"))

    def command_pane(self):
        if self.screen.maximized is not None:                # in full screen: another chart
            self.command_chart()
        else:
            self.action_pane(ORDER[(ORDER.index(self.focus_pane) + 1) % len(ORDER)])

    def command_chart(self):
        self.mon.next_chart(1)
        self.query_one(ProgressView).refresh()

    def command_history(self):
        self.other_tab()

    def command_full(self):
        """The progress in full screen, or back (Textual's maximize: Esc also goes back)."""
        view = self.query_one(ProgressView)
        if self.screen.maximized is view:
            self.screen.minimize()
        else:
            self.screen.maximize(view, container=False)
            self.set_focus(view)
        view.refresh()

    def action_sideways(self, direction):
        """← → (or a tap on ◀ ▶): the log sideways; in the charts, the job before or after."""
        if self.focus_pane == "progress" or self.screen.maximized is not None:
            self.step_job(direction)
        else:
            self.query_one(LogView).action_sideways(direction)

    def command_menu(self):
        line = self.current()
        p = line.payload if line else None
        items, actions = self.mon.menu(self.tab, p)
        if not items:
            self.bell()
            return
        what = p.get("label") or p.get("group", "")

        def picked(key):
            if key:
                self.do(actions[key], p)
        self.push_screen(MenuScreen(what, items), picked)

    def command_search(self):
        if self.focus_pane != "jobs":
            self.action_pane("jobs")
        if self.tab != "hist":
            self.query_one(Tabs).active = "hist"
        box = self.query_one("#search", Input)
        box.value = self.mon.search
        box.add_class("shown")
        self.set_focus(box)              # now, not later: what is typed next is the search, not commands

    def command_filter(self):
        self.mon.next_shown()
        self.mon.refresh()
        self.redraw()

    def command_sort(self):
        def picked(answer):
            self.mon.sorted_by(self.tab, answer)
            self.lines = []
            self.draw_list()
        self.push_screen(MenuScreen(tr("Sort by (again: reverse)"), self.mon.sort_choices(self.tab), keys=False),
                         picked)

    def command_find(self):
        if self.focus_pane != "log" and self.mode != "three":
            self.action_pane("log")
        box = self.query_one("#find", Input)
        box.add_class("shown")
        self.set_focus(box)

    def command_find_next(self):
        self.find_step(1)

    def command_find_prev(self):
        self.find_step(-1)

    def command_log_up(self):
        self.scroll_log(-1)

    def command_log_down(self):
        self.scroll_log(1)

    def scroll_log(self, direction):
        log = self.query_one(LogView)
        log.scroll_to(y=log.scroll_y + direction * max(log.size.height // 2, 1), animate=False)

    def command_log_start(self):
        self.query_one(LogView).scroll_home(animate=False)

    def command_log_end(self):
        self.query_one(LogView).scroll_end(animate=False)              # and it follows the end again

    def command_wrap(self):
        self.wrap = not self.wrap
        self.log_shown = None
        self.draw_log()
        self.mon.notice(tr("Long log lines: wrapped") if self.wrap else tr("Long log lines: whole (← → in the log)"))
        self.query_one("#notice", Static).update(self.last_notice())

    def command_zoom(self):
        self.mon.next_zoom()
        self.query_one(ProgressView).refresh()

    def command_help(self):
        self.push_screen(ControlsScreen(self))

    def command_quit(self):
        self.exit()

    # ── actions on a line ──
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
                print(tr("Logging in to {name} ({host})…", name=c["name"], host=c["host"]) + "\n", flush=True)
                ok = subprocess.run(argv).returncode == 0
                print("\n" + (tr("Connected: the connection stays open for {time}.",
                                 time=fmt_hours(cset(c, "persist_hours"))) if ok else tr("Could not connect.")))
                input(tr("Press Enter to go back to Tracktor."))
        except SuspendNotSupported:
            self.mon.notice(tr("{name}: log in from another terminal with:  {command}", name=c["name"],
                               command=" ".join(argv)), "error")
        self.mon.logged_in(c)
        self.redraw()

    # ── after Settings, Controls or Language ──
    def settings_changed(self, row):
        """What the main screen shows differently after a change in Settings."""
        if row.kind in ("language", "defaults"):
            self.relabel()
        if row.key == "wrap_log" or row.kind == "defaults":
            self.wrap, self.log_shown = S["wrap_log"], None
        if row.key == "local_every" or row.kind == "defaults":
            self.timer.stop()
            self.timer = self.set_interval(S["local_every"], self.tick)
        self.lines, self.log_shown = [], None
        self.redraw()

    def keys_changed(self):
        """The keys chosen in Controls, for Textual."""
        self.set_keymap(dict(self.mon.keymap.custom))
        self.relabel()

    def relabel(self):
        """The texts of the main screen in the language chosen (and with the keys chosen)."""
        for tab, name in TABS.items():
            self.query_one(f"#{tab}", Tab).label = self.mon.tab_title(tab)
        self.query_one("#search", Input).placeholder = tr(
            "Search the history (name, job id, state…)   Enter: keep   Esc: clear")
        self.query_one("#find", Input).placeholder = tr("Find in the log   Enter: next   Esc: close")
        self.query_one("#jobs_pane").border_title = Text(tr("Jobs"))
        self.draw_hints()
        if self.mode:
            self.arrange()
        self.lines, self.log_shown = [], None

    def action_open_line(self):
        self.open_line()

    # ── find in the log ──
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
            self.find_step(1)

    def on_input_submitted(self, event):
        if event.input.id == "find":
            self.find_step(1)
        else:
            self.query_one(JobList).focus()

    def find_step(self, step):
        if not self.matches:
            if self.colours.find:
                self.bell()
            return
        self.match_index = (self.match_index + step) % len(self.matches)
        self.query_one(LogView).scroll_to(y=max(self.matches[self.match_index] - 2, 0), animate=False)
        self.draw_log()
