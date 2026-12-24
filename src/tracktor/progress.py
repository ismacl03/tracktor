"""The progress of a job read from its log: the values it prints at each step of an optimisation.  Three kinds of
lines are understood:

* NetKet's progress bar, ``37%|███▋  | 110/300 [01:02<01:47, 1.77it/s, Energy=-72.133+0.001j ± 0.067 [σ²=5.5e+00,
  R̂=1.095]]``: the mean of the quantity optimised, its error, its variance σ² and the R̂ of the Markov chains;
* a line per step with its number and ``name=value`` pairs, ``[run_1]    250 2.647s/step | MC E=-89.7 S2=26.9 F=-157.0``
  or ``step 2840  E/N=-1.7087±2.1e-04  var=3.9e-02`` or ``Epoch 3/100, loss: 0.52, val_loss: 0.61``;
* any other tqdm bar with values after its times, ``110/300 [01:02<01:47, 1.77it/s, loss=0.52]``.

Local logs are read here, a bit more at each call; on a cluster, progress_script() leaves only those lines of the
logs, so that only they travel."""
import codecs, math, os, re, shlex
from dataclasses import dataclass

NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?(?:nan|inf)"
VARIANCE, RHAT = "σ²", "R̂"
# One value of a NetKet bar, as read_items() and progress_script() leave it: "110/300 Energy=-72.133+0.001j ± 0.067
# [σ²=5.5e+00, R̂=1.095]".  The step counter (110/300) is there when a bar printed it.
RAW = re.compile(r"(?:(\d+(?:/\d+)?) \[[^\[\]]*[ ,])?([A-Za-z_][A-Za-z0-9_]*)=([^\[\]=]*\[[^\]]*\])")
ITEM = re.compile(r"(?:(?P<n>\d+)(?:/\d+)? )?(?P<name>[A-Za-z_][A-Za-z0-9_]*)=(?P<stats>.*)")
STATS = re.compile(rf"(?P<mean>{NUMBER})(?:[-+](?:{NUMBER})j)?(?:\s*±\s*(?P<err>{NUMBER}))?\s*\[σ²=(?P<var>{NUMBER})"
                   rf"(?:,\s*R̂=(?P<rhat>{NUMBER}))?")
# Another tqdm bar with values
BAR = re.compile(r"(\d+)(?:/\d+|it) \[([^\[\]]*=[^\[\]]*)\]")
# A line per step: its number after one of these words, or alone at the start of the line (after a [label] or not)
EPOCH_WORDS = "[Ee]poch|EPOCH|[Ee]poca|época|Época"
STEP_WORDS = "[Ss]tep|STEP|[Ii]teration|[Ii]ter|[Ii]teración|it|[Pp]aso"
WORD = re.compile(rf"(?<![\w/.-])(?:(?P<step>{STEP_WORDS})|(?P<epoch>{EPOCH_WORDS}))[ :=#]*(?P<n>\d+)(?!\w|\.\d)")
BARE = re.compile(r"\s*(?:\[[^\]]*\]\s+)?(?P<n>\d+)(?:/\d+)?(?=[\s:])")
# name=value, name: value, with an optional error; what is in parentheses of its own is left out (comments: "(E=nan, skipped)")
PAIR = re.compile(rf"(?:^|(?<=[\s,;|\[]))(?P<name>[^\s=:,;()\[\]{{}}\d+.\-][^\s=:,;()\[\]{{}}]*(?:\([^\s()]*\))?)\s?(?P<sep>[=:])\s*"
                  rf"(?P<value>{NUMBER})(?:[-+](?:{NUMBER})j)?(?:\s*(?:±|\+/-|\+-)\s*(?P<err>{NUMBER}))?"
                  r"(?![\w:/]|\.\d)")
COMMENT = re.compile(r"(?<!\S)\([^()]*\)")
NOT_VALUES = re.compile(rf"{STEP_WORDS}|{EPOCH_WORDS}|(?i:eta|elapsed)")
# What an optimisation minimises, the most likely first: it gets the first chart (else the first value of the line)
MAIN = [re.compile(r) for r in (r"F|F/N|(?i:free_?energy)", r"F_\w+", r"(?i:loss)", r"(?i:(train|total)\w*loss)",
                                r"(?i:cost|objective|infidelity)", r"E|E/N|(?i:energy)", r"E_\w+", r"(?i:.*loss.*)")]
# The same lines on a cluster, with grep and sed (POSIX ERE; LC_ALL=C: bytes, whatever the locale).  grep may let
# through more than parse() takes, never less.
VALUE = r"[-+]?(\.?[0-9]|nan|inf)"
GREP = "|".join((
    r"([0-9]+(/[0-9]+)? \[[^][]*)?[A-Za-z_][A-Za-z0-9_]*=[^]=[]*\[[^]]*\]",     # [^]=[]: not [^][=] ([= starts a class)
    r"[0-9]+(/[0-9]+|it) \[[^][]*=[^][]*\]",
    rf"^(.*[^A-Za-z0-9_/.-])?({STEP_WORDS}|{EPOCH_WORDS})[ :=#]*[0-9].*[=:][[:space:]]*{VALUE}.*",
    rf"^[[:space:]]*(\[[^]]*\][[:space:]]+)?[0-9]+(/[0-9]+)?[[:space:]:].*=[[:space:]]*{VALUE}.*"))
SED = (r"s/^([0-9]+(\/[0-9]+)?) \[[^][]*[ ,]([A-Za-z_][A-Za-z0-9_]*=[^]=[]*\[)/\1 \3/",      # NetKet's: only the value
       r"s/^[[:space:]]*\[[^]]*\][[:space:]]+//")                                          # the [label] of a line
READ_AT_ONCE = 2 * 2 ** 20      # bytes of a local log read per call: a long log is read over several refreshes


@dataclass(frozen=True)
class Step:
    """What one line says.  source: "netket", "bar" (another tqdm bar), "step", "epoch" (the word before the number)
    or "" (the number alone); n: the step number, or None; values: {name: (value, error)}, nan if there is none."""
    source: str
    n: int
    values: dict


def pairs(text, separators="=:"):
    """{name: (value, error)} of the name=value pairs of a text."""
    out = {}
    for m in PAIR.finditer(COMMENT.sub(" ", text)):
        name = m["name"].strip("|") if m["name"].count("|") % 2 else m["name"]         # "|E=1|", but the norm |g|=1
        if m["sep"] in separators and name and not NOT_VALUES.fullmatch(name):
            out[name] = (float(m["value"]), float(m["err"]) if m["err"] else math.nan)
    return out


def netket_step(n, name, stats):
    s = STATS.match(stats)
    if not s:
        return None
    err, var, rhat = (float(s[k]) if s[k] else math.nan for k in ("err", "var", "rhat"))
    return Step("netket", None if n is None else int(str(n).split("/")[0]),
                {name: (float(s["mean"]), err), VARIANCE: (var, math.nan), RHAT: (rhat, math.nan)})


def line_step(text):
    """The Step of a line with a step number and values, or None."""
    words = list(WORD.finditer(text))
    if words:                                                  # "Epoch 3, step 120, loss: 0.5": the step
        m = next((w for w in words if w["step"]), words[0])
        source, separators = "step" if m["step"] else "epoch", "=:"
    else:
        m, source, separators = BARE.match(text), "", "="
    values = pairs(text[m.end():], separators) if m else {}
    return Step(source, int(m["n"]), values) if values else None


def parse(item):
    """The Step of an item (see read_items()), or None if it has no values."""
    m = ITEM.fullmatch(item.strip())
    got = m and netket_step(m["n"], m["name"], m["stats"])
    if got:
        return got
    raw = RAW.search(item)
    netket = raw and netket_step(*raw.groups())
    if netket and netket.n is not None:
        return netket
    m = BAR.search(item)
    values = pairs(m[2], "=") if m else {}
    if values:
        return Step("bar", int(m[1]), values)
    return line_step(item) or netket


class Series:
    """The values of one kind of line, step by step: `epochs` (the step numbers, going on across the stages of a job)
    and, for each name, its `values` and `errors`, as long as epochs (nan where a line did not have them)."""

    def __init__(self):
        self.epochs, self.values, self.errors = [], {}, {}
        self._last = self._counter = None
        self._offset = 0

    def copy(self):
        new = Series()
        new.__dict__.update(self.__dict__, epochs=list(self.epochs),
                            values={k: list(v) for k, v in self.values.items()},
                            errors={k: list(v) for k, v in self.errors.items()})
        return new

    def _append(self, epoch):
        self.epochs.append(epoch)
        for column in (*self.values.values(), *self.errors.values()):
            column.append(math.nan)

    def _set(self, values):
        for name, (value, error) in values.items():
            for table, x in ((self.values, value), (self.errors, error)):
                table.setdefault(name, [math.nan] * len(self.epochs))[-1] = x

    def _stage(self, n):
        """A counter that goes back starts a new stage, after the steps of the one before."""
        if self._counter is not None and n < self._counter:
            self._offset += self._counter
        self._counter = n

    def add_bar(self, step):
        """A bar prints each step twice, before and after its counter moves on."""
        values = repr(step.values)                             # as text: nan is equal to nan
        if values == self._last:                               # the same step, printed again
            self._counter = self._counter if step.n is None else step.n
            return
        self._last = values
        following = self.epochs[-1] + 1 if self.epochs else 1
        if step.n is None:
            self._append(following)
        else:
            self._stage(step.n)
            self._append(max(self._offset + step.n + 1, following))
        self._set(step.values)

    def add_line(self, step):
        """A step may come in several lines (training, then validation), or again when its line was read half
        written: they are one."""
        if step.n != self._counter:
            self._stage(step.n)
            epoch = self._offset + step.n
            self._append(max(epoch, self.epochs[-1] + 1) if self.epochs else epoch)
        self._set(step.values)


class Progress:
    """What a job printed step by step.  Each kind of line has its own Series, as each counts on its own; what is
    shown is NetKet's bar if there is one, else the lines per step, else another bar.  `name` is the main quantity
    (what is minimised), `mean` and `err` its values and errors; `var` (σ²) and `rhat` (R̂) are NetKet's.  `first`: the
    names the user wants first (Settings), over all that (empty: automatic); `hidden`: those not to show."""

    def __init__(self):
        self.series, self.first, self.hidden = {}, (), ()

    def feed(self, item):
        """Add an item (see read_items())."""
        step = parse(item)
        if not step:
            return
        series = self.series.get(step.source)
        if step.source == "netket" and series and next(iter(step.values)) not in series.values:
            series = None                        # another quantity: the job went on to another kind of stage
        if series is None:
            series = self.series[step.source] = Series()
        (series.add_bar if step.source in ("netket", "bar") else series.add_line)(step)

    def copy(self):
        new = Progress()
        new.first, new.hidden = self.first, self.hidden
        new.series = {k: s.copy() for k, s in self.series.items()}
        return new

    def wanted(self, source):
        """Whether a kind of line has a quantity of `first`."""
        return any(name in self.series[source].values for name in self.first)

    @property
    def source(self):
        """The kind of line shown, or None."""
        def rank(source):
            n = len(self.series[source].epochs)
            return self.wanted(source), source == "netket", source != "bar" and n > 1, n
        return max(self.series, key=rank, default=None)

    @property
    def shown(self):
        return self.series.get(self.source) or Series()

    @property
    def epochs(self):
        return self.shown.epochs

    @property
    def unit(self):
        """What the steps are called: "epoch" or "step"."""
        return "epoch" if self.source in ("netket", "epoch", None) else "step"

    def values(self, name):
        return self.shown.values.get(name, [])

    def errors(self, name):
        return self.shown.errors.get(name, [])

    def charts(self):
        """The names of the quantities worth a chart: those of `first`, the main one and the others as they are
        printed, but for those that came only once or never change (settings such as lr=0.001)."""
        names = self._automatic_charts()
        first = [name for name in self.first if any(math.isfinite(v) for v in self.values(name))]
        return [name for name in first + [n for n in names if n not in first] if name not in self.hidden]

    def _automatic_charts(self):
        shown = self.shown
        finite = {name: [v for v in vs if math.isfinite(v)] for name, vs in shown.values.items()}
        if self.source == "netket":
            return [name for name, vs in finite.items() if vs]
        several = [name for name, vs in finite.items() if len(vs) > 1] or [name for name, vs in finite.items() if vs]
        main = next((name for r in MAIN for name in several if r.fullmatch(name)), None)
        moving = [name for name in several if len(shown.epochs) < 3 or len(set(finite[name])) > 1]
        main = main or next(iter(moving or several), None)
        return [main] * (main is not None) + [name for name in moving if name != main]

    @property
    def name(self):
        if self.source == "netket" and not self.wanted("netket"):
            return next(iter(self.shown.values))
        return next(iter(self.charts()), None)

    @property
    def mean(self):
        return self.values(self.name)

    @property
    def err(self):
        return self.errors(self.name)

    @property
    def var(self):
        return self.values(VARIANCE)

    @property
    def rhat(self):
        return self.values(RHAT)


def read_items(text):
    """The pieces of a log with values, in order, as Progress.feed() takes them and the cluster sends them: whole lines
    with a step number, or only the value of a bar (a line rewritten with \\r gives one per version)."""
    out = []
    for segment in re.split(r"[\r\n]", text):
        if "=" not in segment and ":" not in segment:
            continue
        found = list(RAW.finditer(segment))
        if not any(m[1] for m in found) and line_step(segment):
            out.append(segment.strip())
            continue
        values = [f"{m[1]} {m[2]}={m[3]}" if m[1] else f"{m[2]}={m[3]}" for m in found]
        out += values or [m[0] for m in BAR.finditer(segment)]
    return out


class LogProgress:
    """The progress in a local log, read from where the previous call stopped (at most READ_AT_ONCE bytes a call)."""

    def __init__(self, path):
        self.path = path
        self.offset, self.size, self.rest, self.last = 0, 0, "", None
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.progress = Progress()
        self.error = ""

    def read(self):
        """-> the Progress, with what was added to the log since the last call."""
        try:
            with open(self.path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size < self.offset:                  # written again from the start (the job ran again)
                    self.__init__(self.path)
                f.seek(self.offset)
                data = f.read(min(size - self.offset, READ_AT_ONCE))
        except OSError as e:
            self.error = str(e)
            return self.progress
        self.error, self.size = "", size
        self.offset += len(data)
        text = self.rest + self.decoder.decode(data)
        cut = max(text.rfind("\r"), text.rfind("\n")) + 1      # the last line may still be being written
        self.rest = text[cut:]
        for item in read_items(text[:cut]):
            if item != self.last:
                self.last = item
                self.progress.feed(item)
        return self.progress

    def done(self):
        """Whether the whole log has been read."""
        return self.offset >= self.size


class RemoteProgress:
    """The progress in the logs of a cluster job (.out and .err: the one that has it), as progress_script() sends it:
    each time only what was added to them since the last one (from `offsets` on, in bytes)."""

    def __init__(self, paths):
        self.paths = list(dict.fromkeys(paths))
        self.files = {p: Progress() for p in self.paths}
        self.sizes = {p: -1 for p in self.paths}
        self.offsets = {p: 0 for p in self.paths}
        self.t, self.error = 0.0, ""

    def script(self):
        return progress_script(self.paths, [self.offsets[p] for p in self.paths])

    def feed(self, out):
        """What progress_script() printed -> a new RemoteProgress with it added (this one is not changed: the
        interface may be reading it meanwhile)."""
        new = RemoteProgress(self.paths)
        new.files = {p: f.copy() for p, f in self.files.items()}
        new.sizes, new.offsets = dict(self.sizes), dict(self.offsets)
        parts = out.split("@@FILE")[1:]
        for path, part in zip(self.paths, parts):
            head, _, body = part.partition("\n")
            try:
                size, offset = map(int, head.split())
            except ValueError:
                size, offset = -1, 0
            if size < new.sizes[path]:                 # the log was written again: everything once more next time
                new.files[path], new.sizes[path], new.offsets[path] = Progress(), -1, 0
                continue
            new.sizes[path], new.offsets[path] = size, offset
            for item in body.splitlines():
                new.files[path].feed(item)
        return new

    def progress(self, first=(), hidden=()):
        """The Progress of the log that has the quantities of `first` (see Progress), or else the most values."""
        for f in self.files.values():
            f.first, f.hidden = tuple(first), tuple(hidden)
        return max(self.files.values(), key=lambda f: (any(map(f.wanted, f.series)), len(f.epochs)))


def progress_script(paths, offsets):
    """Shell command for a cluster: for each log of `paths`, "@@FILE <its size> <offset for the next time>" and then the
    progress values (as Progress.feed() takes them) from its byte offsets[i] on: a long log is read whole only once.
    The next offset is where its last line starts, as it may still be being written: it is sent again, whole, the next
    time, and feed() takes both as one step."""
    parts = []
    sed = " ".join(f"-e {shlex.quote(e)}" for e in SED)
    for path, offset in zip(paths, offsets):
        parts.append(f"""f={shlex.quote(path)}; n={int(offset)}
if [ -r "$f" ]; then
  s=$(($(wc -c < "$f")))
  if [ $s -lt $n ]; then echo "@@FILE $s 0"
  else
    new() {{ tail -c +$((n + 1)) "$f" | head -c $((s - n)) | tr '\\r' '\\n'; }}
    rest=$({{ new; echo x; }} | tail -n 1 | wc -c)
    echo "@@FILE $s $((s - rest + 2))"
    new | grep -a -E -o {shlex.quote(GREP)} | sed -E {sed} | uniq
  fi
else echo "@@FILE -1 0"; fi""")
    return "export LC_ALL=C\n" + "\n".join(parts)
