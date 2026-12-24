"""Charts in text for the terminal interface: the progress of a job (progress.Progress) as line charts of its mean,
its variance σ² and its R̂ against the epoch, drawn with braille characters (2 × 4 dots each) so that a few lines of
a terminal hold a curve.  Lines come out as (text, styles), styles being ((start, end, name), …) as in model.Line."""
import math

from .lang import tr

BRAILLE = 0x2800
BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))     # [dot row][dot column] inside a character
ZOOMS = (1.0, 0.5, 0.1)               # the part of the epochs shown (z): all, the last half, the last tenth
ZOOM_NAMES = ("all the epochs", "the last half", "the last tenth")
TRANSIENT = 0.1                       # the first tenth of a whole run does not set the vertical scale (it is clipped)
MIN_ROWS = 3                          # lines of dots of a chart, at least
MIN_WIDTH = 24                        # characters of a chart, at least
SERIES = (("mean", None, False), ("var", "σ²", True), ("rhat", "R̂", False))   # (field, title, log scale)


def dots(points, width, height):
    """-> `height` strings of `width` braille characters with the dots of `points` ((column, row) of dots, from the
    top left) on."""
    grid = [[0] * width for _ in range(height)]
    for x, y in points:
        if 0 <= x < 2 * width and 0 <= y < 4 * height:
            grid[y // 4][x // 2] |= BITS[y % 4][x % 2]
    return ["".join(chr(BRAILLE + b) for b in row) for row in grid]


def segment(a, b):
    """The dots of the straight line from dot a to dot b (Bresenham)."""
    (x0, y0), (x1, y1) = a, b
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x1 > x0 else -1), (1 if y1 > y0 else -1)
    err, out = dx + dy, []
    while True:
        out.append((x0, y0))
        if (x0, y0) == (x1, y1):
            return out
        e2 = 2 * err
        if e2 >= dy:
            err += dy; x0 += sx
        if e2 <= dx:
            err += dx; y0 += sy


def curve(xs, ys, x_range, y_range, width, height):
    """Braille lines of a curve through (xs, ys): consecutive points joined, values beyond y_range drawn at its edge
    and non-finite values leaving a gap."""
    (x0, x1), (y0, y1) = x_range, y_range
    cols, rows = 2 * width - 1, 4 * height - 1
    points, prev = [], None
    for x, y in zip(xs, ys):
        if not math.isfinite(y):
            prev = None
            continue
        c = round((x - x0) / (x1 - x0) * cols) if x1 > x0 else 0
        r = round((y1 - min(max(y, y0), y1)) / (y1 - y0) * rows) if y1 > y0 else rows // 2
        points += segment(prev, (c, r)) if prev else [(c, r)]
        prev = (c, r)
    return dots(points, width, height)


def scale(values, log):
    """The values as drawn: their log10 on a log scale (values <= 0 are left out)."""
    if not log:
        return list(values)
    return [math.log10(v) if v > 0 and math.isfinite(v) else math.nan for v in values]


def y_range(values, skip):
    """(lowest, highest) of the finite values, without the first `skip` ones if enough remain; never empty."""
    finite = [v for v in values[skip:] if math.isfinite(v)] or [v for v in values if math.isfinite(v)]
    if not finite:
        return 0.0, 1.0
    lo, hi = min(finite), max(finite)
    if hi - lo < 1e-12 * max(abs(lo), 1.0):
        pad = max(abs(lo) * 1e-3, 1e-9)
        return lo - pad, hi + pad
    return lo, hi


def tick(v, span, log=False):
    """A label of the vertical axis: enough decimals to tell apart the ends of a range `span` wide."""
    if log:
        return f"{10 ** v:.2g}"
    decimals = min(max(math.ceil(-math.log10(span)) + 1, 0), 6) if span > 0 else 3
    return f"{v:.{decimals}f}"


def average_over(n):
    """How many of the last epochs the mean in the header covers: a tenth of them, between 10 and 100."""
    return min(max(n // 10, 10), 100, n)


def value_text(v):
    return f"{v:.6g}" if math.isfinite(v) else "nan"


def ends(ys, log, skip):
    """(highest, lowest) labels of a chart of ys and the range they stand for."""
    shown = scale(ys, log)
    lo, hi = y_range(shown, 0 if log else skip)
    return shown, (lo, hi), [tick(hi, hi - lo, log), tick(lo, hi - lo, log)]


def chart(title, xs, ys, width, height, log=False, label_width=None, skip=0):
    """A chart `width` characters wide and `height` lines high: its title, then the curve with the highest and lowest
    values on the left (label_width characters: give the same to charts that share the epoch axis below them).
    skip: the first values that do not set the vertical scale (on a linear scale only)."""
    shown, (lo, hi), labels = ends(ys, log, skip)
    lw = label_width or max(len(t) for t in labels)
    rows = max(height - 1, 1)
    area = max(width - lw - 1, 1)
    body = curve(xs, shown, (xs[0], xs[-1]) if xs else (0, 1), (lo, hi), area, rows)
    out = [(title[:width], ((0, min(len(title), width), "bold"),))]
    for i, line in enumerate(body):
        label = labels[0] if i == 0 else labels[1] if i == rows - 1 else ""
        text = label.rjust(lw)[:lw] + ("┤" if label else "│") + line
        out.append((text, ((0, lw + 1, "dim"), (lw + 1, len(text), "plot"))))
    return out


def axis(first, last, width, label_width):
    """The epoch axis under a chart whose curve starts at column label_width + 1."""
    left, right, name = str(first), str(last), tr("epoch")
    room = width - label_width - 1
    text = " " * (label_width + 1) + left
    middle = room - len(left) - len(right)
    if middle >= len(name) + 2:
        pad = middle - len(name)
        text += " " * (pad // 2) + name + " " * (pad - pad // 2) + right
    elif middle >= 1:
        text += " " * middle + right
    return text[:width]


def wrap_parts(parts, width, gap="   "):
    """Join parts into as few lines of at most `width` characters as they fit in (a part is never split)."""
    lines = []
    for part in parts:
        if lines and len(lines[-1]) + len(gap) + len(part) <= width:
            lines[-1] += gap + part
        else:
            lines.append(part)
    return lines


def progress_lines(progress, width, height, zoom=0, which=0, zoom_key="z"):
    """The progress of a job in a pane width × height: its last values, then the charts of the mean, σ² and R̂
    against the epoch (stacked if there is room, else side by side, else only chart `which`), with the epoch axis.
    zoom: an index of ZOOMS (zoom_key: the key that changes it).  -> (lines as (text, styles), how many charts are
    shown)."""
    p = progress
    n = len(p.epochs)
    start = 0 if ZOOMS[zoom] >= 1 else min(int(n * (1 - ZOOMS[zoom])), max(n - 2, 0))
    xs = p.epochs[start:]
    skip = int(len(xs) * TRANSIENT) if start == 0 and len(xs) >= 20 else 0
    last = n - 1
    parts = [f"{p.name} {value_text(p.mean[last])} ± {value_text(p.err[last])}", f"σ² {value_text(p.var[last])}",
             f"R̂ {value_text(p.rhat[last])}", f"{tr('epoch')} {p.epochs[last]}"]
    head = wrap_parts(parts, width)
    recent = [v for v in p.mean[-average_over(n):] if math.isfinite(v)]
    if recent:
        head += wrap_parts([tr("mean of the last {n} epochs: {value}", n=len(recent),
                               value=value_text(sum(recent) / len(recent))),
                            tr("showing {what} ({key})", what=tr(ZOOM_NAMES[zoom]), key=zoom_key)], width)
    series = [(getattr(p, field)[start:], title or p.name, log) for field, title, log in SERIES
              if any(math.isfinite(v) for v in getattr(p, field))]
    head = head[:max(height - MIN_ROWS - 2, 1)]
    out = [(t[:width], ((0, min(len(t), width), "bold"),) if i == 0 else ()) for i, t in enumerate(head)]
    room = height - len(out) - 1                         # the epoch axis takes the last line
    if not xs or not series or room < 2:
        return out, 0
    lw = min(max(len(t) for ys, _, log in series for t in ends(ys, log, skip)[2]), 10)
    per_chart = room // len(series)
    if per_chart >= MIN_ROWS + 1:                        # stacked
        for i, (ys, title, log) in enumerate(series):
            rows = per_chart + (room % len(series) if i == len(series) - 1 else 0)
            out += chart(title + (f"  ({tr('log scale')})" if log else ""), xs, ys, width, rows, log, lw, skip)
        out.append((axis(xs[0], xs[-1], width, lw), ((0, width, "dim"),)))
        return out, len(series)
    if width >= len(series) * (MIN_WIDTH + 1) - 1 and room >= MIN_ROWS + 1:     # side by side
        w = (width + 1) // len(series) - 1
        blocks = [chart(title, xs, ys, w, room, log, lw, skip) for ys, title, log in series]
        blocks = [block + [(axis(xs[0], xs[-1], w, lw), ((0, w, "dim"),))] for block in blocks]
        for row in range(room + 1):
            text, styles = "", []
            for block in blocks:
                piece, piece_styles = block[row] if row < len(block) else ("", ())
                styles += [(a + len(text), b + len(text), name) for a, b, name in piece_styles]
                text += piece.ljust(w) + " "
            out.append((text.rstrip(), tuple(styles)))
        return out, len(series)
    ys, title, log = series[which % len(series)]
    hint = f"  ({which % len(series) + 1}/{len(series)}  ← →)"
    out += chart(title + hint, xs, ys, width, room, log, lw, skip)
    out.append((axis(xs[0], xs[-1], width, lw), ((0, width, "dim"),)))
    return out, 1
