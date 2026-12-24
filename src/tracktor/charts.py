"""What the charts of a job's progress show, without drawing them: which part of the run, on which scale and with which
numbers.  The terminal (tui/plot.py) and the window (ui/plots.py) both draw them from here."""
import math

from .config import S
from .progress import RHAT, VARIANCE

ZOOMS = (1.0, 0.5, 0.1)               # the part of the steps shown: all, the last half, the last tenth
ZOOM_NAMES = ("the whole run", "the last half", "the last tenth")
TRANSIENT = 0.1                       # the first tenth of a whole run does not set the vertical scale (it is clipped)
LOG_SPAN = 100                        # positive values that span more than this are drawn on a log scale


def part_shown(n, zoom):
    """-> (index of the first of n steps shown at ZOOMS[zoom], how many of those shown do not set the scale)."""
    start = 0 if ZOOMS[zoom] >= 1 else min(int(n * (1 - ZOOMS[zoom])), max(n - 2, 0))
    return start, int(n * TRANSIENT) if start == 0 and n >= 20 else 0


def log_scale(name, values):
    """Whether a quantity is drawn on a log scale: a variance, or positive values over several decades."""
    if S["plots_scale"] == "linear" or name == RHAT:
        return False
    if name == VARIANCE:
        return True
    finite = [v for v in values if math.isfinite(v)]
    return bool(finite) and min(finite) > 0 and max(finite) > LOG_SPAN * min(finite)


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


def value_text(v):
    return f"{v:.6g}" if math.isfinite(v) else "nan"


def last_text(progress, name):
    """The name of a quantity with its last value (and its error)."""
    text, error = f"{name} {value_text(progress.values(name)[-1])}", progress.errors(name)[-1]
    if math.isfinite(error) or (progress.source == "netket" and name not in (VARIANCE, RHAT)):
        text += f" ± {value_text(error)}"
    return text


def average_over(n):
    """How many of the last steps the mean covers: a tenth of them, between 10 and 100."""
    return min(max(n // 10, 10), 100, n)


def recent_mean(values):
    """-> (how many, mean) of the last finite values, or None."""
    recent = [v for v in values[-average_over(len(values)):] if math.isfinite(v)]
    return (len(recent), sum(recent) / len(recent)) if recent else None
