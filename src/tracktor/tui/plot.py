"""Charts in text for the terminal interface: the progress of a job (progress.Progress) as line charts of its mean,
its variance σ² and its R̂ against the epoch, drawn with braille characters (2 × 4 dots each) so that a few lines of
a terminal hold a curve: in boxes with their titles in the border where there is room (a terminal of a normal size,
or the progress in full screen), else plain.  Lines come out as (text, styles), styles being ((start, end, name), …)
as in model.Line."""
import math

from .lang import tr

BRAILLE = 0x2800
BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))     # [dot row][dot column] inside a character
ZOOMS = (1.0, 0.5, 0.1)               # the part of the epochs shown (z): all, the last half, the last tenth
ZOOM_NAMES = ("all the epochs", "the last half", "the last tenth")
TRANSIENT = 0.1                       # the first tenth of a whole run does not set the vertical scale (it is clipped)
MIN_ROWS = 3                          # lines of dots of a chart, at least
MIN_WIDTH = 24                        # characters of a chart, at least
MIN_BOX = (28, 6)                     # a chart in a box: characters and lines, at least (borders and axis included)
# (field, title, log scale, colour) of each chart
SERIES = (("mean", None, False, "plot"), ("var", "σ²", True, "plot2"), ("rhat", "R̂", False, "plot3"))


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


def chart(title, xs, ys, width, height, log=False, label_width=None, skip=0, colour="plot"):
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
        out.append((text, ((0, lw + 1, "dim"), (lw + 1, len(text), colour))))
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


def chart_body(xs, ys, width, height, log, skip, colour):
    """The inside of a chart's box: the curve with its highest and lowest values on the left, and under it, when
    there is room, the epoch axis (its line, then its first and last epochs)."""
    shown, (lo, hi), labels = ends(ys, log, skip)
    lw = max(len(t) for t in labels)
    axis_rows = 2 if height >= 5 else 1 if height >= 3 else 0
    rows = max(height - axis_rows, 1)
    area = max(width - lw - 1, 1)
    out = []
    for i, line in enumerate(curve(xs, shown, (xs[0], xs[-1]), (lo, hi), area, rows)):
        label = labels[0] if i == 0 else labels[1] if i == rows - 1 else ""
        text = label.rjust(lw)[:lw] + ("┤" if label else "│") + line
        out.append((text, ((0, lw + 1, "dim"), (lw + 1, len(text), colour))))
    if axis_rows == 2:
        out.append((" " * lw + "└" + "─" * area, ((0, lw + 1 + area, "dim"),)))
    if axis_rows:
        out.append((axis(xs[0], xs[-1], width, lw), ((0, width, "dim"),)))
    return out


def border(width, corners, left="", right="", colour="dim"):
    """A top or bottom border width characters wide, with `left` and `right` written in it (in `colour`; the right
    one goes first when there is no room for both)."""
    inner = width - 2
    left = f"─ {left} " if left else ""
    right = f" {right} ─" if right else ""
    if left and len(left) + len(right) > inner:
        right = ""
    if len(left) > inner:
        left = left[:max(inner - 1, 0)] + "…"
    if len(right) > inner:
        right = right[:max(inner - 3, 0)] + "… ─"
    text = corners[0] + left + "─" * (inner - len(left) - len(right)) + right + corners[1]
    styles = [(0, len(text), "dim")]
    if left:
        styles.append((3, 1 + len(left) - 1, colour))
    if right:
        styles.append((len(text) - len(right), len(text) - 3, colour))
    return text, tuple(styles)


def box(width, height, body, top="", top_right="", bottom="", colour="dim"):
    """A box width × height: `top` (and `top_right`) in its top border, `bottom` at the right of its bottom border,
    and the lines of `body` ((text, styles)) inside, cut or filled to (width - 2) × (height - 2)."""
    inner = width - 2
    out = [border(width, "┌┐", top, top_right, colour)]
    for i in range(height - 2):
        text, styles = body[i] if i < len(body) else ("", ())
        text = text[:inner].ljust(inner)
        out.append(("│" + text + "│", ((0, 1, "dim"),) + tuple((a + 1, min(b, inner) + 1, name)
                                                              for a, b, name in styles if a < inner) +
                    ((inner + 1, inner + 2, "dim"),)))
    out.append(border(width, "└┘", "", bottom, "dim"))
    return out


def side_by_side(blocks, widths):
    """Blocks of lines (all as high) next to each other."""
    out = []
    for row in range(len(blocks[0])):
        text, styles = "", []
        for block, w in zip(blocks, widths):
            piece, piece_styles = block[row]
            styles += [(a + len(text), b + len(text), name) for a, b, name in piece_styles]
            text += piece.ljust(w)
        out.append((text, tuple(styles)))
    return out


def cut(text, width):
    """text, cut with … if it is wider than width."""
    return text if len(text) <= width else text[:max(width - 1, 0)] + "…"


def wrap_parts(parts, width, gap="   "):
    """Join parts into as few lines of at most `width` characters as they fit in (a part is never split)."""
    lines = []
    for part in parts:
        if lines and len(lines[-1]) + len(gap) + len(part) <= width:
            lines[-1] += gap + part
        else:
            lines.append(part)
    return lines


def progress_lines(progress, width, height, zoom=0, which=0, zoom_key="z", title="", boxed=False, chart_key="g"):
    """The progress of a job in a pane width × height: the charts of the mean, σ² and R̂ against the epoch, stacked
    if there is room, else side by side, else only chart `which`.  boxed: each chart in a box with its last value and
    `title` (which job) in the borders, if they fit; else plain, under the last values and `title`.  zoom: an index of
    ZOOMS (zoom_key: the key that changes it); chart_key: the key that shows another chart when only one fits.
    -> (lines as (text, styles), how many charts are shown)."""
    p = progress
    n = len(p.epochs)
    start = 0 if ZOOMS[zoom] >= 1 else min(int(n * (1 - ZOOMS[zoom])), max(n - 2, 0))
    xs = p.epochs[start:]
    skip = int(len(xs) * TRANSIENT) if start == 0 and len(xs) >= 20 else 0
    last = n - 1
    series = [(getattr(p, field)[start:], name or p.name, log, colour) for field, name, log, colour in SERIES
              if any(math.isfinite(v) for v in getattr(p, field))]
    values = {"mean": f"{p.name} {value_text(p.mean[last])} ± {value_text(p.err[last])}",
              "var": f"σ² {value_text(p.var[last])}", "rhat": f"R̂ {value_text(p.rhat[last])}"}
    recent = [v for v in p.mean[-average_over(n):] if math.isfinite(v)]
    mean = (tr("mean of the last {n} epochs: {value}", n=len(recent), value=value_text(sum(recent) / len(recent)))
            if recent else "")
    shown = tr("showing {what} ({key})", what=tr(ZOOM_NAMES[zoom]), key=zoom_key)
    if boxed and xs and series:
        heads = [values[field] for field, _, _, _ in SERIES if any(math.isfinite(v) for v in getattr(p, field))]
        got = boxed_lines(series, heads, xs, skip, width, height, which, title, mean,
                          f"{tr('epoch')} {p.epochs[last]} · {shown}", chart_key)
        if got:
            return got
    head = ([cut(title, width)] if title else []) + wrap_parts(list(values.values()) +
                                                              [f"{tr('epoch')} {p.epochs[last]}"], width)
    if mean:
        head += wrap_parts([mean, shown], width)
    head = head[:max(height - MIN_ROWS - 2, 1)]
    out = [(t[:width], ((0, min(len(t), width), "bold"),) if i == 0 else ()) for i, t in enumerate(head)]
    room = height - len(out) - 1                         # the epoch axis takes the last line
    if not xs or not series or room < 2:
        return out, 0
    lw = min(max(len(t) for ys, _, log, _ in series for t in ends(ys, log, skip)[2]), 10)
    per_chart = room // len(series)
    if per_chart >= MIN_ROWS + 1:                        # stacked
        for i, (ys, name, log, colour) in enumerate(series):
            rows = per_chart + (room % len(series) if i == len(series) - 1 else 0)
            out += chart(name + (f"  ({tr('log scale')})" if log else ""), xs, ys, width, rows, log, lw, skip,
                         colour)
        out.append((axis(xs[0], xs[-1], width, lw), ((0, width, "dim"),)))
        return out, len(series)
    if width >= len(series) * (MIN_WIDTH + 1) - 1 and room >= MIN_ROWS + 1:     # side by side
        w = (width + 1) // len(series) - 1
        blocks = [chart(name, xs, ys, w, room, log, lw, skip, colour) + [(axis(xs[0], xs[-1], w, lw),
                                                                           ((0, w, "dim"),))]
                  for ys, name, log, colour in series]
        out += [(t.rstrip(), st) for t, st in side_by_side(blocks, [w + 1] * len(blocks))]
        return out, len(series)
    ys, name, log, colour = series[which % len(series)]
    hint = f"  ({which % len(series) + 1}/{len(series)}  {chart_key})"
    out += chart(name + hint, xs, ys, width, room, log, lw, skip, colour)
    out.append((axis(xs[0], xs[-1], width, lw), ((0, width, "dim"),)))
    return out, 1


def boxed_lines(series, heads, xs, skip, width, height, which, title, mean, shown, chart_key="g"):
    """The charts in boxes (see progress_lines), or None if they do not fit.  `title` (which job) goes in the top
    border of the first box, or on a line above the boxes when it does not fit there."""
    n = len(series)
    min_w, min_h = MIN_BOX
    first = width // n if width >= n * min_w and height < n * (min_h + 1) else width      # the first box's width
    if title and len(heads[0]) + len(title) + 8 > first:
        got = boxed_lines(series, heads, xs, skip, width, height - 1, which, "", mean, shown, chart_key)
        title = cut(title, width)
        return ([(title, ((0, len(title), "bold"),))] + got[0], got[1]) if got else None

    def one(i, w, h, right="", bottom=""):
        ys, name, log, colour = series[i]
        right = right or (tr("log scale") if log else "")
        return box(w, h, chart_body(xs, ys, w - 2, h - 2, log, skip, colour), heads[i], right, bottom, colour)

    def extras(i):
        """What goes in the borders of chart i: which job (the first), the mean (the first), what is shown (last)."""
        return dict(right=title if i == 0 else "", bottom=" · ".join(x for x in (
            mean if i == 0 else "", shown if i == n - 1 else "") if x))
    if width >= min_w and height >= n * (min_h + 1):                         # stacked
        heights = [height // n + (1 if i < height % n else 0) for i in range(n)]
        return [line for i, h in enumerate(heights) for line in one(i, width, h, **extras(i))], n
    if width >= n * min_w and height >= min_h + 1:                           # side by side
        widths = [width // n + (1 if i < width % n else 0) for i in range(n)]
        return side_by_side([one(i, w, height, **extras(i)) for i, w in enumerate(widths)], widths), n
    if width >= min_w and height >= min_h:                                   # one at a time
        i = which % n
        hint = f"{i + 1}/{n} {chart_key}"
        return one(i, width, height, right=title, bottom=f"{hint} · {shown}"), 1
    return None
