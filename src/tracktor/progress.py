"""The progress of a job read from its log: the value a NetKet progress bar prints at each step of an optimisation,
e.g. ``37%|███▋  | 110/300 [01:02<01:47, 1.77it/s, Energy=-72.133+0.001j ± 0.067 [σ²=5.5e+00, R̂=1.095]]``: the
mean of the quantity optimised (its name before the =), its error, its variance σ² and the R̂ of the Markov chains.
Local logs are read here, a bit more at each call; on a cluster, progress_script() leaves only those values in the
logs, so that only they travel."""
import codecs, math, os, re, shlex

# One value of a progress bar, as read_items() and progress_script() leave it: "110/300 Energy=-72.133+0.001j ± 0.067
# [σ²=5.5e+00, R̂=1.095]".  The step counter (110/300) is there when a bar printed it.
RAW = re.compile(r"(?:(\d+(?:/\d+)?) \[[^\[\]]*[ ,])?([A-Za-z_][A-Za-z0-9_]*)=([^\[\]=]*\[[^\]]*\])")
ITEM = re.compile(r"(?:(?P<n>\d+)(?:/\d+)? )?(?P<name>[A-Za-z_][A-Za-z0-9_]*)=(?P<stats>.*)")
NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?(?:nan|inf)"
STATS = re.compile(rf"(?P<mean>{NUMBER})(?:[-+](?:{NUMBER})j)?(?:\s*±\s*(?P<err>{NUMBER}))?\s*\[σ²=(?P<var>{NUMBER})"
                   rf"(?:,\s*R̂=(?P<rhat>{NUMBER}))?")
# The same on a cluster, with grep and sed (POSIX ERE; LC_ALL=C: bytes, whatever the locale)
GREP = r"([0-9]+(/[0-9]+)? \[[^][]*)?[A-Za-z_][A-Za-z0-9_]*=[^]=[]*\[[^]]*\]"   # [^]=[]: not [^][=] ([= starts a class)
SED = r"s/^([0-9]+(\/[0-9]+)?) \[[^][]*[ ,]([A-Za-z_][A-Za-z0-9_]*=)/\1 \3/"
READ_AT_ONCE = 8 * 2 ** 20      # bytes of a local log read per call: a long log is read over several refreshes


class Progress:
    """The values of one quantity (`name`, e.g. "Energy") step by step.  `epochs` count the steps from 1, across the
    successive progress bars of a log (the stages of a job); `mean`, `err`, `var` (σ²) and `rhat` (R̂) are nan where
    the bar did not print them."""

    def __init__(self):
        self.restart(None)

    def restart(self, name):
        self.name = name
        self.epochs, self.mean, self.err, self.var, self.rhat = [], [], [], [], []
        self._last = self._counter = None
        self._offset = 0

    def feed(self, item):
        """One value: "110/300 Energy=-72.133+0.001j ± 0.067 [σ²=5.5e+00, R̂=1.095]" (the counter is optional).  A bar
        prints each step twice, before and after its counter moves on; a counter that goes back starts a new bar."""
        m = ITEM.fullmatch(item.strip())
        s = m and STATS.match(m["stats"])
        if not s:
            return
        if m["name"] != self.name:               # another quantity: the job went on to another kind of stage
            self.restart(m["name"])
        n = int(m["n"]) if m["n"] is not None else None
        if m["stats"] == self._last:             # the same step, printed again
            self._counter = self._counter if n is None else n
            return
        self._last = m["stats"]
        if n is None:
            epoch = self.epochs[-1] + 1 if self.epochs else 1
        else:
            if self._counter is not None and n < self._counter:
                self._offset += self._counter
            self._counter = n
            epoch = max(self._offset + n + 1, self.epochs[-1] + 1 if self.epochs else 1)
        self.epochs.append(epoch)
        for values, key in ((self.mean, "mean"), (self.err, "err"), (self.var, "var"), (self.rhat, "rhat")):
            values.append(float(s[key]) if s[key] else math.nan)

    def copy(self):
        new = Progress()
        new.__dict__.update({k: list(v) if isinstance(v, list) else v for k, v in self.__dict__.items()})
        return new


def read_items(text):
    """The progress values in a piece of a log, in order (a line rewritten with \\r gives one per version)."""
    out = []
    for segment in re.split(r"[\r\n]", text):
        for m in RAW.finditer(segment):
            out.append(f"{m[1]} {m[2]}={m[3]}" if m[1] else f"{m[2]}={m[3]}")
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

    def progress(self):
        """The Progress of the log that has the most values."""
        return max(self.files.values(), key=lambda f: len(f.epochs))


def progress_script(paths, offsets):
    """Shell command for a cluster: for each log of `paths`, "@@FILE <its size> <offset for the next time>" and then the
    progress values (as Progress.feed() takes them) from its byte offsets[i] on: a long log is read whole only once.
    The next offset is where its last line starts, as it may still be being written; if it was already whole, it is
    sent again the next time and feed() ignores it."""
    parts = []
    for path, offset in zip(paths, offsets):
        parts.append(f"""f={shlex.quote(path)}; n={int(offset)}
if [ -r "$f" ]; then
  s=$(($(wc -c < "$f")))
  if [ $s -lt $n ]; then echo "@@FILE $s 0"
  else
    new() {{ tail -c +$((n + 1)) "$f" | head -c $((s - n)) | tr '\\r' '\\n'; }}
    rest=$({{ new; echo x; }} | tail -n 1 | wc -c)
    echo "@@FILE $s $((s - rest + 2))"
    new | grep -a -E -o {shlex.quote(GREP)} | sed -E {shlex.quote(SED)} | uniq
  fi
else echo "@@FILE -1 0"; fi""")
    return "export LC_ALL=C\n" + "\n".join(parts)
