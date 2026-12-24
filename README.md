<p align="center"><img src="docs/logo.svg" width="220" alt="Tracktor"></p>

# Tracktor

**One window for all your simulations** — the ones running on your own machine and the ones queued or running on
Slurm clusters you reach over SSH.

![Tracktor screenshot](docs/screenshot.png)

## Features

- **Local jobs**: launch anything with `track` and see it in the window with its elapsed time, RAM, CPU and GPU
  memory (summed over all its child processes), and its log updating live.  Jobs with the same command in the same
  folder are flagged as duplicates.  Right-click to terminate or kill a job (the real program, not just a wrapper).
- **Slurm clusters** (any cluster you can `ssh` into): running and queued jobs with partition, state (`R`/`PD` and
  the reason it waits) and estimated start time; job arrays grouped in one row with their progress; the `.out` and
  `.err` of each job (one at a time with two buttons, or the output above and the errors below: see Settings); `scancel` from the menu; seff-like efficiency (peak memory vs requested, CPU usage, time vs
  limit) of finished jobs; on which node and GPU number(s) each job runs (can be turned off in Settings).
- **Cluster status**: a panel under the job tables; its *+* tab opens a cluster (one tab per cluster; also
  right-click a cluster > *Show cluster status*).  It shows free nodes, CPUs, GPUs and memory per partition, jobs of
  everyone and yours, your fairshare, and the queue of everyone (your jobs in bold) with the CPUs, memory and GPUs of
  each job (given, or asked for if it is queued).  Clusters that hide other users' jobs show "—" there.  Which columns are shown can be chosen per cluster in Settings.
- **Disk space**: the *Storage* tab of the status panel finds your areas on each cluster by itself: your home, the
  usual variables (`$SCRATCH`, `$WORK`, `$PROJECT`, `$DATA`, CESGA's `$STORE` and `$LUSTRE`…), folders named after your
  user at the top of a disk or one level below (`/fs/agustina/<user>`, `/gpfs/scratch/<group>/<user>`), and the ones
  you add in *Settings > Clusters > Extra storage folders*.  It shows what you use against your quota (`quota`,
  Lustre's `lfs quota` per project or user, GPFS's `mmlsquota`) or, where there is none, what `du` counts and how full
  the shared disk is.  It is read every 30 minutes for every connected cluster (`du` every 6 hours), and you are warned
  (desktop, and Telegram if it is on) when an area passes 90 % of its limit or its disk 95 %.
- **Scripts and configs**: the *Scripts* tab of the status panel lists the files found in the folders of your recent
  jobs and in the folders you choose, grouped by category: Slurm (`.slurm`, or anything with `#SBATCH` lines, with
  its partition, time, CPUs, memory and GPUs; every column can be sorted), Bash and Config (`.yaml`, `.json`,
  `.toml`…).  The categories and their extensions can be changed, and new ones added (e.g. Python: `.py`), in *Folders and file types…*.  Click a file
  to open it in the viewer: edit it there and save it on the cluster with Ctrl+S (it refuses to overwrite a file
  that changed meanwhile).  Slurm scripts can be submitted (*sbatch…*) and bash scripts run on the login node
  (*Run…*, output shown when it ends); both ask first, and the job list is refreshed right away (also after *Cancel*).
- **Sorting**: click a column header of *Running* or *History* (name, time, RAM, end, duration, result…) to sort
  by it; again to reverse, a third time to go back to the usual order.  Each cluster keeps its own group.  The
  lists of the cluster status panel (partitions, queue, scripts) sort the same way.
- **Usage**: the *Usage* tab (next to *Running* and *History*) shows your CPU and GPU hours on a cluster (from
  `sacct`) per day, week or month, with a chart and the running total, since always or since a date you choose, also
  per partition and per job name.  It adds the hours of the last 7 and 30 days, the jobs that ended in each state, the
  hours spent in failed or cancelled jobs, the queue wait, and how much of the CPUs, memory and time asked for was
  really used.  For clusters where hours are paid for or granted by project, *Set prices & project…* takes a fixed
  price per CPU / GPU hour, or a base price that drops with the hours used (tiers: each one costs at most its
  hours × its price, and the hours past it are charged at the next one's; *Load tariff* fills in known ones, such as
  BIFI's Agustina), and the hours granted: it shows the cost, the tier you are in and the hours
  left.  The cost can be yours alone or that of a project: where a Slurm account is billed (as in BIFI), the tiers
  count the hours of the whole account (read with `sreport`, which gives the total even where the other users' jobs
  are hidden) and your cost is what the account pays minus what it would pay without your hours.  The billing period
  can start again every year on a given day (BIFI: 1 September); *Load tariff* sets all of this for BIFI.
- **History** of finished jobs with search and an errors-only filter; run a local job again with one click.  Hover a
  job and click **✓** to remove it from the list (its log is kept) or **🗑** to remove it and delete its log; on a
  *Local* / cluster header they act on that whole group, and *Clear history* / *Delete history* on everything.
- **Notifications** when jobs start (clusters) and finish (local and clusters), on the desktop and, optionally, on
  your phone with **Telegram**: a summary (state, time, CPU / memory used), the end of the log, the whole log and the
  plots the job made.  Arrays send one message when all their tasks are done.
- **Log viewer with tabs**, like a browser: click a job to show its log in the current tab, double-click to open it
  in a new one (Ctrl+W closes it).  Errors in red, warnings in orange, and search (Ctrl+F).
- **Plots of a job**: the *Plots* button of the viewer shows, instead of the log, what it prints at each step (loss,
  energy, variance…), a plot per quantity, updating while the job runs; no change to your program is needed (see
  [Plots](#plots)).
- **Text summary** for a terminal: `tracktor --list` prints your running jobs and the recently finished ones, local
  and on the clusters, without opening a window (e.g. over SSH from a phone).
- **In the terminal**: `tracktor --tui` shows the same Running and History lists, the log of the selected job (.out /
  .err, errors in red, search), the progress of a job (its loss, energy… per step, as charts) and the same actions
  (scancel, terminate / kill, run again, remove / delete from the history, log in to a cluster), with the keyboard or
  the mouse and without a display (e.g. over SSH from a phone); its panes follow the size of the terminal, and Esc
  opens the settings (the window's), the keys and the language (English / Spanish).
- **System tray** icon with the number of running jobs (queued cluster jobs not counted), also shown on the taskbar
  icon where the desktop supports it (KDE Plasma, Ubuntu dock); Tracktor keeps watching when the window is closed.

## Requirements

Linux with Python 3 and PyQt6 (`sudo apt install python3-pyqt6`, `sudo dnf install python3-pyqt6`,
`sudo pacman -S python-pyqt6`, or `pip install --user PyQt6`).  Optional: `notify-send` for notifications, `pdftoppm` (poppler) to show PDF plots on Telegram,
`nvidia-smi` for GPU usage, the Python package `textual` for a nicer `tracktor --tui` (`install.sh` installs it
for Tracktor; without it, curses).  For clusters: `ssh` and Slurm on the cluster side.

**macOS**: the code supports it (local jobs are watched with `psutil`), but we have not tested it on a Mac, so expect
rough edges and please open an issue.  Install the packages with `python3 -m pip install --user PyQt6 psutil`, then
Tracktor as below, and start it with `tracktor` from a terminal, with `~/.local/bin` in your `PATH`: the launcher
`install.sh` makes is for Linux.  There is no GPU usage (it needs `nvidia-smi`), and notifications come
from the menu bar icon.

## Install

```bash
git clone https://github.com/ismacl03/tracktor.git
cd tracktor
./install.sh
```

This installs `track` and `tracktor` in `~/.local/bin` (the program itself goes to `~/.local/share/tracktor/lib`)
and a **Tracktor** launcher in your application menu (and on
your desktop).  If your `python3` cannot import Textual, it also makes Tracktor a Python environment of its own
with it, for `tracktor --tui` (`~/.local/share/tracktor/venv`, with your `python3`, by `uv` if you have it, else by
`python3 -m venv`; it needs the network once, and without it `tracktor --tui` uses curses).  To remove: `./uninstall.sh` (add `--purge` to also delete
settings and history).

**Updates.**  Once a day Tracktor asks GitHub whether `main` has something newer than the version you installed (it
only asks for the list of changes; you can turn it off in *Settings > General*).  If so, you get a notification
(also on Telegram, if it is set up) and an **⬆ Update available** button in the top bar, which shows what changed and
updates with one click: `git pull` in the folder you installed from, then `install.sh`, then *Restart*.  It only
does this for a clean clone on `main`: on another branch or with changes not committed it just tells you, and you
update by hand (`git pull && ./install.sh`).  If the new version changes `track` while jobs started with it are
running, it waits until they finish.

## Usage

### Local jobs

```bash
track my_run python train.py --epochs 100                 # temporary log
track -l results/run1.log my_run python train.py          # log kept where you say
```

- Without `-l` the output goes to a **temporary log** (`~/.local/state/tracktor/logs/`), deleted when you remove
  the job with 🗑 or press *Delete history*.  Good for tests and debugging.
- With `-l <file>` the log is **permanent**: Tracktor never deletes it.  Use it for results you want to keep.

`track` runs the command in the foreground; to leave it running in the background use e.g.
`nohup track my_run python train.py >/dev/null 2>&1 &`.

**Per-project folder.**  A project can keep its job registry in its own folder: set `TRACKTOR_DIR`
(e.g. `TRACKTOR_DIR=$PWD/.jobs track ...`) and add that folder once with `./install.sh /path/to/project/.jobs`
(it is stored in `~/.config/tracktor/dirs`).  Useful when jobs are launched from a sandbox that cannot write to your
home folder.

### Clusters

Press **+**, give the cluster a name and pick a `Host` from your `~/.ssh/config` (or type `user@server`).  Tracktor
uses your normal `ssh`, so ports, keys, `ProxyJump`, etc. come from `~/.ssh/config`.  It polls `squeue`/`sacct`
every 60 s by default (configurable per cluster), reusing one SSH connection.

If the cluster needs a password, a key passphrase or 2FA, right-click it and choose **Connect…**: a terminal opens,
you log in once, and the connection stays open (9 h of inactivity by default; see Settings).

If `squeue` is only available after something like `module load slurm`, put that in the cluster's *Setup commands*.

### From a terminal or over SSH

```bash
tracktor --list                  # running jobs + those finished in the last 24 h, local and on the clusters
tracktor --list --clusters       # only the clusters (or --local); --hours 48 for a longer history
```

It needs no display, so it works over a plain `ssh` (from a phone, too), and it reuses the SSH connections of the
window, so clusters with 2FA answer without logging in again while Tracktor is running.

To see the window itself from another computer, connect with X forwarding (`ssh -Y host`, e.g. from WSL on
Windows 11) and run `tracktor`: opened over SSH it starts its own window there instead of bringing up the one on the
desktop.  Without a display it tells you to use `--tui` or `--list`.

### In the terminal: `tracktor --tui`

```bash
tracktor --tui                   # the job lists and the logs in the terminal, with the keyboard
tracktor --tui curses            # the same with curses (only the standard library)
```

It is drawn with [Textual](https://textual.textualize.io/) if your `python3` has it or `install.sh` put it in
Tracktor's own environment (then `tracktor --tui` runs itself with that environment's python; the window keeps your
`python3`), and with Python's own curses otherwise; `--tui textual` and `--tui curses` choose.  Both show and do the same, with the same keys (Textual also takes the mouse; curses, clicks
and the wheel where the terminal sends them).  No display is needed, so it also works over a plain `ssh`.  It reads
the same jobs, clusters and settings as the window and reuses its SSH connections; both can be open at once (each
saves only what you change in it; the other shows it when it is opened again).

It has three panes: the jobs (*Running* and *History*, `h` switches between them), and the log and the progress of
the job selected in the list (with the keys or a click: both follow it).  They share the terminal as its size
allows, and follow it when it changes: all three in a big one (the list over the log, the progress at the right); in
a smaller one the list and, below it or beside it, the log or the progress (the one gone to last stays there while
you move in the list); in a small one (a phone, say) one pane at a time.  Tab goes to the next pane, the line above
them says which one has the keys, and a click on one goes there.  In a terminal of a
normal size (80 × 24 or more) each pane and each chart is drawn in a box with its title in the border, as system
monitors do; a smaller one keeps every line for the jobs.  The last line shows the keys of the pane with the keys;
a click (a tap on a phone) on one does the same.  Until a job is chosen, Tracktor's tractor drives about where
the log goes (it stands still with `TEXTUAL_ANIMATIONS=none`, with Textual).

*Running* and *History* list your jobs as the window does: local jobs with their time, RAM, CPU and GPU; cluster
jobs with their partition, state and estimated start; arrays in one line (Enter unfolds them).  The log of the
selected job follows its end; for cluster jobs, `o` / `e` show the .out or the .err; ← → move it sideways (from the
list too, where the log is read on a phone) and `w` wraps its long lines.  Jobs that start or finish are announced
in the second line.  Cancelling, terminating, running again and deleting ask first.

**Progress.** The progress pane draws what the selected job prints at each step (see [Plots](#plots)).  Enter on a job
shows its charts where the log was (the list keeps the keys, so moving in it shows each job's charts); Enter again, or
`F` anywhere, puts them in full screen, where the arrows go from job to job and Tab shows the next charts (Esc goes
back).  Up to three are shown together; `g` goes on to the next ones.  `z` shows the whole run, the last half or the
last tenth.

**Esc** (with nothing to close) opens the menu: *Settings* are those of the window's ⚙ dialog, in the same
sections, and each cluster's (those only the window uses say so); a change is saved at once in the same files, on
top of what they hold.  *Controls* lists every key; Enter on one and then a key gives it that key (the one that had
it takes the old one).  *Language*: English or Spanish (the system's at first).  The language, the keys chosen and
whether to show the welcome box at start are kept in `~/.config/tracktor/tui.json`.

| Key | What it does |
|---|---|
| ↑ ↓ PgUp PgDn Home End | move; in the log: scroll it; in the charts: the job before / after |
| ← → | the log sideways (also from the list); in the charts: the job before / after |
| Enter | a job: its charts where the log was; again: full screen; unfold a group or an array |
| Tab | next pane: jobs → log → progress |
| h | Running ⇄ History |
| F | the progress in full screen (Esc goes back) |
| Esc | close what is open; the menu (settings, controls, language, quit) |
| m | the actions of the selected line |
| [ ], { } | scroll the log up / down; its start / its end (it follows the end again) |
| w | wrap long log lines (or not) |
| z, g | progress: all the epochs / the last half / the last tenth; another chart when only one fits (in full screen also Tab) |
| /, f | search the history; all / errors only / OK only |
| s | sort by a column (again: reverse, a third time: the usual order) |
| Ctrl+F, n, N | find in the log; next; previous |
| o, e | the .out / .err of a cluster job |
| k, K | terminate (SIGTERM) / kill (SIGKILL) a local job |
| c | cancel a cluster job or a whole array (scancel) |
| a | run a finished local job again |
| x, X | remove from the history; also delete its logs (on a group header: its whole history) |
| C, D | clear the whole history; also delete the logs |
| r | ask the clusters now |
| l, L | log in to a cluster (password, 2FA… in this same terminal); disconnect |
| ?, q | all the keys (Controls); quit |

On a phone, e.g. Termux over `ssh`: its row of extra keys has Esc, Tab and the arrows, a tap selects a line or
presses a key of the last line, and a swipe up or down scrolls (sideways swipes do not reach the programs it runs:
← → or a tap on ◀ ▶ move the log).

Without installing (or without PyQt6, e.g. on a login node), it also runs from a clone: `./tracktor --tui`.

### Plots

Tracktor plots what a job prints at each step, read from its log (the .out or the .err, whichever has it): in the
window, the *Plots* button next to *Output* / *Errors* (or *Log*, for local jobs); in the terminal, the progress pane.
It understands:

- a line per step with its number, alone at the start of the line (after a `[label]` or not) or after *step*, *epoch*,
  *iter*…, and `name=value` pairs (`name: value` too after one of those words), with or without `± error`:
  `[run_1]  250 2.6s/step | MC E=-89.7 S2=26.9 F=-157.0`, `step 2840  E/N=-1.7087±2.1e-04  var=3.9e-02`,
  `Epoch 3/100, loss: 0.52, val_loss: 0.61`;
- NetKet's progress bar: `Energy=-72.13 ± 0.07 [σ²=5.5e+00, R̂=1.09]`;
- any other `tqdm` bar with values: `110/300 [01:02<01:47, 1.77it/s, loss=0.52]`.

There is a plot per quantity against the step, counted across the stages of the job.  What the job minimises goes
first (`F`, `F_…`, a loss, a cost, then `E` or `Energy`; else the first value of the line); the others follow as they
are printed, without those that never change.  The first tenth of a run does not set the vertical scale (the first
steps would flatten the rest).  In the window, the mouse on a plot reads the values of that step in all of them.  A
cluster job's log is reduced on the cluster (`grep` / `sed`), and only the steps not received yet travel.

*Settings > Plots*, for the window and the terminal: which quantities go first (their names as in the log, e.g.
`F, loss, Energy`: each job shows those it has), which are never shown, and the vertical scale (automatic: logarithmic
for σ² and for positive values over more than two decades; or always linear).  For the window only: opening the logs
on their plots when they have them, and how many plots per row.

### Settings

The ⚙ button: refresh rates and the columns of the status panel (per cluster: pick it in the drop-down), days of
cluster history, how long a connection opened by hand stays open (hours or days), the date format (dd/mm/yy by
default), how the `.out` / `.err` of cluster jobs are shown, the plots, notifications, tray behaviour and log font.

### Telegram

Each user makes their own bot (no account or server of anyone else is involved), in *Settings > Notifications*:

1. In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot` and choose a name and a username ending in
   `bot`.  It answers with a token.
2. Paste the token in Tracktor and press **Connect**.
3. Open the link that appears (or search your bot in Telegram) and press **Start**.
4. **Send test**.

Tracktor then gives the bot its logo, a description and a menu of commands, and the bot answers (only to your chat,
while Tracktor runs): `/running`, `/history` (last 24 h), `/log <id or name> [lines]`, `/err <id>`, `/plots <id>`,
`/status <cluster>` (free nodes and GPUs), `/usage [cluster]` (hours and cost), `/disk [cluster]` (disk space and
quotas), `/cancel <id>` (asks first) and
`/help`.  Each report has buttons for the last 200 lines of the log and for all the plots.

What is sent and when can be changed there (by default: every job that ran at least 5 minutes, failed ones always).
Plots: a job can announce them by printing `TRACKTOR_PLOT: path/to/figure.png` (relative to its folder); if it
announces none, the newest images (png, jpg, pdf) written in its folder while it ran are sent (5 at most).  The token
is kept in `~/.config/tracktor/telegram.json`, readable only by you; messages go through Telegram's servers.  Reports
are sent while Tracktor is running (window or tray).

When cluster jobs are deleted from the history (🗑 / *Delete history*), only `.out`/`.err` files whose name contains
the job number are deleted on the cluster.

#### Continue an agent conversation from Telegram

After pairing your private bot chat, use a terminal in the agent's project folder to link a saved conversation.
Replace `SESSION_ID` with that conversation's UUID and choose a short name to use in Telegram.

```bash
tracktor agent link codex SESSION_ID --name tracktor
tracktor agent link claude SESSION_ID --name simulations
```

For a Codex conversation in a project folder without a Git repository, add `--skip-git-repo-check` to its link
command.

Tracktor runs the `codex` / `claude` program it finds in `PATH`.  If your shell runs it through an alias or a
function (for example to start it inside a sandbox such as nono or firejail), Tracktor would skip it, and
`tracktor agent link` warns you.  Put what that alias or function does in a script that ends with
`exec … claude "$@"`, and link with `--executable /path/to/script`: every turn from Telegram then goes through it.
`tracktor agent status` shows what each conversation runs.

Keep Tracktor running. Send `/conversation` in Telegram to choose from your linked conversations, or send
`/conversation simulations` to switch directly. `/agent` shows the active conversation's provider and project
folder. Tracktor remembers your selection across restarts. An existing unnamed link appears as `default`.

Plain messages go to the active conversation via `codex exec resume` or `claude --print --resume`. Use
`/ask your message` to forward a prompt that starts with a slash. Replies begin with the conversation name
and a colon. Switching while a reply is in progress affects future prompts. Long replies arrive as text files.
When the reply links to figures in the linked project, Tracktor also attaches them in Telegram. Raster figures
appear as photos when Telegram accepts them, and PDF and SVG figures arrive as files.
Telegram job commands such as `/running` still work.

After 10 seconds, a turn gets one silent Telegram status message. Tracktor edits it as work progresses or a
Codex question waits for your answer, and refreshes the elapsed time every 30 seconds. The final reply and its
attachments arrive separately.

When Codex already has the conversation open, Tracktor submits the message to Codex's queue and waits for that
message's reply. Exit an interactive Claude Code session before using Telegram so both clients avoid writing to
the same conversation at once. Use `tracktor agent status` to list your conversations locally.
`tracktor agent unlink NAME` disconnects the named conversation and `tracktor agent unlink` disconnects
the active one. If you unlink the active conversation, choose another in Telegram before sending a prompt.

#### Answer Codex questions from Telegram

When a Codex turn started from Telegram asks for input, Tracktor sends a question labeled with its conversation
name. Tap a choice or use Telegram's **Reply** on the question to type an answer. One-time command and permission
approvals show the action or permission being requested. The answer goes to the turn that asked the question,
and Tracktor waits for that turn's final reply. Its one-hour agent timer pauses while you have a question to answer.

For conversations already open in Codex Desktop, configure Tracktor's local question tool in Codex's
`~/.codex/config.toml`, using the full path to your installed Tracktor command:

```toml
[mcp_servers.tracktor_telegram]
command = "/absolute/path/to/tracktor"
args = ["agent", "mcp"]
tool_timeout_sec = 86460

[mcp_servers.tracktor_telegram.tools.ask]
approval_mode = "approve"
```

In Codex Desktop, reload the MCP servers after adding the entry. The approval setting applies to the tool that
posts questions to your paired chat. Codex still handles its own permission checks. Built-in pop-ups in an
already-open Desktop session belong to that Desktop connection. For Telegram turns in those sessions, the agent
uses the Tracktor question tool. Tracktor can relay native questions and approvals when it opens the Codex turn
itself.

## Files

| Path | What |
|---|---|
| `~/.config/tracktor/settings.json` | settings |
| `~/.config/tracktor/clusters.json` | clusters |
| `~/.config/tracktor/dirs` | extra job folders to watch |
| `~/.config/tracktor/agent.json` | named conversations and the active Telegram selection |
| `~/.local/state/tracktor/` | running jobs (`*.job`), `history.jsonl`, temporary logs, the last update announced |
| `~/.local/share/tracktor/install.json` | where the installed copy comes from (folder, commit), for the update check |
| `~/.cache/tracktor/ssh/` | SSH master connection sockets |

## Code layout

`tracktor` is a small launcher; the program is the `src/tracktor` package (it can also be run with
`python3 -m tracktor` from `src/`).  Only `tracktor.ui` uses Qt, so `tracktor --list` and `tracktor --tui` run without it.

| Module | What |
|---|---|
| `config.py` | paths, settings, per-cluster settings, file types of the Scripts tab |
| `local.py` | local jobs started with `track`: running ones, history, logs, CPU / RAM / GPU |
| `ssh.py` | SSH: master connections, non-interactive commands, log-in terminal |
| `slurm.py` | Slurm queries and their parsing: jobs, history, efficiency, log paths, cluster status |
| `jobs.py` | the jobs without drawing them: background queries to the clusters (jobs, logs, efficiency), which jobs start and finish, and the actions on them (scancel, removing them from the history, running a local job again) |
| `rows.py` | what the Running and History lists show (local and cluster jobs, arrays grouped), the history filter and how each column sorts |
| `scripts.py` | the Scripts tab: finding files on a cluster, `#SBATCH` options |
| `telegram.py`, `report.py` | Telegram Bot API; what is sent when a job finishes (summary, log, plots) |
| `agent.py` | local agent linking and resuming a selected conversation from Telegram |
| `agent_input.py` | Telegram questions, Codex approvals, and the local MCP question tool |
| `storage.py` | disk space on a cluster: your areas, their quotas (`quota`, `lfs quota`, `mmlsquota`) or `du` and `df` |
| `updates.py` | is there a newer version on GitHub; update (`git pull` + `install.sh`) |
| `usage.py` | the Usage tab: your jobs from `sacct` turned into CPU / GPU hours per period, and its metrics |
| `cli.py` | `tracktor --list` |
| `progress.py` | the progress of a job read from its log (lines per step with `name=value`, NetKet's progress bar, other bars), locally and with a command run on the cluster |
| `charts.py` | which part of a run its plots show, on which scale and with which numbers (terminal and window) |
| `tui/model.py` | what `tracktor --tui` shows and does, without drawing: the lists as lines of text, the log and the progress of a job, how the panes share the terminal, the actions and the questions before them |
| `tui/plot.py` | the charts of the progress pane, in text (braille) |
| `tui/tractor.py` | the tractor that drives about where the log goes while no job is chosen |
| `tui/keys.py`, `tui/prefs.py`, `tui/lang.py` | the keys (and those changed in Controls), what the terminal keeps in `tui.json`, its texts in English and Spanish |
| `tui/settings.py` | Esc > Settings: the window's settings and each cluster's, as rows to change one at a time |
| `tui/textual_app.py`, `tui/textual_screens.py` | `tracktor --tui textual`: the model drawn with Textual, and its boxes and screens |
| `tui/curses_app.py`, `tui/curses_boxes.py` | `tracktor --tui curses`: the same with curses (standard library only) |
| `app.py` | entry point (options, single instance) |
| `ui/main_window.py` | the window; split in mixins: `tables.py` (Running / History), `logview.py` (log viewer and its tabs), `plots.py` (the plots of a log), `editor.py` (editing / submitting cluster files), `status_panel.py` (cluster status), `usage_tab.py` (Usage), `updates_ui.py` (update button and dialog), `telegram_notify.py` (reports to Telegram), `telegram_bot.py` (the bot's commands), `clusters.py` (scancel, connecting, adding clusters); the jobs and their rows come from `jobs.py` and `rows.py` |
| `ui/dialogs.py`, `ui/telegram_setup.py`, `ui/common.py` | dialogs (and the Telegram set-up); shared widgets, icons, notifications |

## Contributors

- [@ismacl03](https://github.com/ismacl03): author and maintainer.
- [@IvanHuarte](https://github.com/IvanHuarte): the terminal interface (`tracktor --tui`, with Textual and curses),
  the progress charts, and the job logic shared with the window.
- [@mgallegoq](https://github.com/mgallegoq): Codex and Claude Code conversations from Telegram (`tracktor agent`)
  and the macOS support in the code.

## License

Copyright 2026 The Tracktor authors.  Licensed under the [Apache License 2.0](LICENSE).
