"""Main window: the plots of a job (what its log prints at each step), shown where its log is.  Which quantities, on
which scale and with which numbers is decided in charts.py and progress.py, as for the terminal."""
import bisect, math

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QSizePolicy, QVBoxLayout, QWidget)

from ..charts import last_text, log_scale, part_shown, recent_mean, scale, value_text, y_range

CURVE = QColor("#4a90d9")             # one curve per plot, so one colour (readable on light and dark themes)
MIN_HEIGHT = 170                      # px of a plot: with more plots than fit, the pane scrolls
RANGES = ("Whole run", "Last half", "Last tenth")          # charts.ZOOMS


def ticks(lo, hi, about):
    """Round values between lo and hi, `about` of them at most but 2 at least -> (values, decimals to write them
    with)."""
    if not hi > lo:
        return [lo], 0
    power = 10.0 ** math.ceil(math.log10(hi - lo))
    out = [lo], 0
    for m in (1, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01):              # finer and finer, while they fit
        step = m * power
        values = [k * step for k in range(math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9) + 1)]
        if len(values) > max(about, 2) and len(out[0]) >= 2:
            break
        out = values, min(max(-math.floor(math.log10(step) + 1e-9), 0), 9)
    return out


def value_ticks(lo, hi, log, about):
    """-> [(position, label)] of the vertical axis, lo and hi being as drawn (exponents on a log scale)."""
    if log:
        decades = range(math.ceil(lo - 1e-9), math.floor(hi + 1e-9) + 1)
        if len(decades) >= 2:
            every = math.ceil(len(decades) / max(about, 1))
            return [(k, f"{10.0 ** k:g}") for k in decades if k % every == 0]
        return [(v, f"{10 ** v:.3g}") for v in ticks(lo, hi, about)[0]]
    values, decimals = ticks(lo, hi, about)
    if decimals > 4 or max(abs(lo), abs(hi)) >= 1e6:
        return [(v, f"{v:.4g}") for v in values]
    return [(v, f"{v:.{decimals}f}") for v in values]


def thinned(points, width):
    """The (x, y) points of a curve, at most the lowest and the highest of each pixel column if there are many more
    than that (what is seen is the same)."""
    if len(points) <= 4 * width:
        return points
    out, column = [], []
    for p in points + [None]:
        if column and (p is None or int(p[0]) != int(column[0][0])):
            ends = {column.index(min(column, key=lambda q: q[1])), column.index(max(column, key=lambda q: q[1]))}
            out += [column[i] for i in sorted(ends | {0, len(column) - 1})]
            column = []
        if p is not None:
            column.append(p)
    return out


class Plot(QWidget):
    """One quantity against the step.  The step under the mouse is marked in every plot (PlotsView passes it on)."""
    hovered = pyqtSignal(object)      # an index of the steps shown, or None

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(MIN_HEIGHT); self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.name, self.xs, self.values, self.drawn, self.log = "", [], [], [], False
        self.title, self.note, self.unit, self.y, self.at = "", "", "step", (0.0, 1.0), None
        self.area, self.left = QRectF(), 0          # left: px for the values of the axis (the widest of all the plots)

    def show_quantity(self, progress, name, start, skip):
        self.name, self.unit = name, progress.unit
        self.xs, self.values = progress.epochs[start:], progress.values(name)[start:]
        self.log = log_scale(name, self.values[skip:])
        self.drawn = scale(self.values, self.log)
        lo, hi = y_range(self.drawn, 0 if self.log else skip)
        pad = (hi - lo) * 0.04
        self.y = lo - pad, hi + pad
        self.title = last_text(progress, name)
        mean = recent_mean(progress.values(name))
        self.note = (f"mean of the last {mean[0]}: {value_text(mean[1])}" if mean else "") + (
            "  ·  log scale" if self.log else "")
        if self.at is not None and self.at >= len(self.xs):
            self.at = None
        self.update()

    def set_at(self, index):
        self.at = index if index is not None and index < len(self.xs) else None
        self.update()

    def x_of(self, step):
        x0, x1 = self.xs[0], self.xs[-1]
        return self.area.left() + (self.area.width() * (step - x0) / (x1 - x0) if x1 > x0 else 0)

    def y_of(self, v):
        """May be out of the plot (the first steps do not set the scale), but not so far that it cannot be drawn."""
        lo, hi = self.y
        return self.area.bottom() - self.area.height() * min(max((v - lo) / (hi - lo), -9), 9)

    def marks(self):
        fh = self.fontMetrics().height()
        return value_ticks(*self.y, self.log, max(int((self.height() - 3 * fh) / (2 * fh)), 3))

    def label_width(self):
        return max((self.fontMetrics().horizontalAdvance(t) for _, t in self.marks()), default=0) + 10

    def paintEvent(self, ev):
        if not self.xs:
            return
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = self.palette().color(self.palette().ColorRole.WindowText)
        dim, grid = QColor(ink), QColor(ink)
        dim.setAlpha(170); grid.setAlpha(35)
        fm = p.fontMetrics(); fh = fm.height()
        left = max(self.left, self.label_width())
        self.area = QRectF(left, fh + 8, max(self.width() - left - 10, 1), max(self.height() - 2 * fh - 18, 1))
        self.paint_header(p, ink, dim, fh)
        middle = Qt.AlignmentFlag.AlignVCenter
        for v, text in self.marks():
            y = self.y_of(v)
            p.setPen(QPen(grid, 1)); p.drawLine(QPointF(self.area.left(), y), QPointF(self.area.right(), y))
            p.setPen(dim)
            p.drawText(QRectF(0, y - fh / 2, left - 6, fh), Qt.AlignmentFlag.AlignRight | middle, text)
        self.paint_steps(p, dim, fm, fh)
        p.setClipRect(self.area.adjusted(-6, -3, 6, 3)); self.paint_curve(p); p.setClipping(False)
        if self.at is not None:
            x = self.x_of(self.xs[self.at])
            p.setPen(QPen(dim, 1)); p.drawLine(QPointF(x, self.area.top()), QPointF(x, self.area.bottom()))
            if self.y[0] <= self.drawn[self.at] <= self.y[1]:
                p.setPen(QPen(self.palette().color(self.palette().ColorRole.Window), 2)); p.setBrush(CURVE)
                p.drawEllipse(QPointF(x, self.y_of(self.drawn[self.at])), 5, 5)

    def paint_header(self, p, ink, dim, fh):
        """The quantity and its last value; on the right its mean or, with the mouse on a plot, the value there."""
        bold = p.font(); normal = p.font(); bold.setBold(True)
        room = QRectF(6, 2, self.width() - 16, fh + 2)
        p.setFont(bold); p.setPen(ink)
        p.drawText(room, Qt.AlignmentFlag.AlignLeft, self.title)
        used = p.fontMetrics().horizontalAdvance(self.title) + 16
        p.setFont(normal); p.setPen(dim)
        note = self.note
        if self.at is not None:
            note = f"{self.unit} {self.xs[self.at]}:  {value_text(self.values[self.at])}"
        room.setLeft(room.left() + used)
        p.drawText(room, Qt.AlignmentFlag.AlignRight,
                   p.fontMetrics().elidedText(note, Qt.TextElideMode.ElideRight, max(int(room.width()), 0)))

    def paint_steps(self, p, dim, fm, fh):
        """The labels of the step axis."""
        x0, x1 = self.xs[0], self.xs[-1]
        widest = fm.horizontalAdvance(str(x1)) + 30
        values = [v for v in ticks(x0, x1, max(int(self.area.width() / max(widest, 70)), 1))[0] if v == int(v)]
        p.setPen(dim)
        y, end = self.area.bottom() + 4, self.width()
        name = fm.horizontalAdvance(self.unit) + 8
        for v in values or [x0]:
            text = str(int(v)); w = fm.horizontalAdvance(text) + 2
            x = min(max(self.x_of(v) - w / 2, 0), end - w)
            if x + w < end - name:                          # the name of the axis goes at its end
                p.drawText(QRectF(x, y, w, fh), Qt.AlignmentFlag.AlignCenter, text)
        p.drawText(QRectF(end - name, y, name - 4, fh), Qt.AlignmentFlag.AlignRight, self.unit)

    def paint_curve(self, p):
        """The curve, in pieces where a value is missing (nan)."""
        pieces, piece = [], []
        for x, v in zip(self.xs, self.drawn):
            if math.isfinite(v):
                piece.append((self.x_of(x), self.y_of(v)))
            elif piece:
                pieces.append(piece); piece = []
        pieces += [piece] if piece else []
        for piece in pieces:
            p.setPen(QPen(CURVE, 1.6)); p.setBrush(Qt.BrushStyle.NoBrush)
            if len(piece) > 1:
                p.drawPolyline(QPolygonF([QPointF(*q) for q in thinned(piece, max(int(self.area.width()), 1))]))
            if len(piece) == 1 or len(self.xs) <= 12:                    # few steps: also a dot on each
                p.setBrush(CURVE)
                for q in piece:
                    p.drawEllipse(QPointF(*q), 2.5, 2.5)

    def mouseMoveEvent(self, ev):
        x0, x1 = (self.xs[0], self.xs[-1]) if self.xs else (0, 0)
        if x1 <= x0:
            return
        step = x0 + (ev.position().x() - self.area.left()) / self.area.width() * (x1 - x0)
        i = min(max(bisect.bisect_left(self.xs, step), 0), len(self.xs) - 1)
        if i and step - self.xs[i - 1] < self.xs[i] - step:
            i -= 1
        self.hovered.emit(i)

    def leaveEvent(self, ev):
        self.hovered.emit(None)


class PlotsView(QWidget):
    """The plots of a job, or why there are none, under a line with the part of the run to show."""

    def __init__(self):
        super().__init__()
        self.zoom, self.last, self.plots, self.cols = 0, None, [], 0
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout(); lay.addLayout(top)
        self.info = QLabel(); self.info.setWordWrap(True); top.addWidget(self.info, 1)
        self.ranges = QButtonGroup(self); self.ranges.setExclusive(True)
        for i, text in enumerate(RANGES):
            b = QPushButton(text); b.setCheckable(True); b.setChecked(i == 0)
            self.ranges.addButton(b, i); top.addWidget(b)
        self.ranges.idClicked.connect(self.set_zoom)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget(); self.grid = QGridLayout(inside); self.grid.setContentsMargins(0, 0, 0, 0)
        self.scroll.setWidget(inside); lay.addWidget(self.scroll, 1)

    def set_zoom(self, zoom):
        self.zoom = zoom
        if self.last:
            self.show_progress(*self.last)

    def show_progress(self, progress, message, cols):
        """progress: a progress.Progress, or None: `message` says why."""
        self.last = progress, message, cols
        names = progress.charts() if progress else []
        for b in self.ranges.buttons():
            b.setVisible(bool(names))
        if progress:
            message = (f"{progress.unit} {progress.epochs[-1]}  ·  {len(progress.epochs)} values" if names else
                       "Every quantity of this log is hidden (Settings > Plots).")
        self.info.setText(message)
        self.lay_out(len(names), cols)
        if names:
            start, skip = part_shown(len(progress.epochs), self.zoom)
            for plot, name in zip(self.plots, names):
                plot.show_quantity(progress, name, start, skip)
            left = max(plot.label_width() for plot in self.plots)            # the same steps, one above the other
            for plot in self.plots:
                plot.left = left

    def lay_out(self, n, cols):
        """n plots, `cols` in each row."""
        if n == len(self.plots) and cols == self.cols:
            return
        while len(self.plots) > n:
            plot = self.plots.pop(); self.grid.removeWidget(plot); plot.hide(); plot.deleteLater()
        while len(self.plots) < n:
            plot = Plot(); plot.hovered.connect(self.mark); self.plots.append(plot)
        for i, plot in enumerate(self.plots):
            self.grid.addWidget(plot, i // cols, i % cols)
        for c in range(max(cols, self.cols)):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        self.cols = cols

    def mark(self, index):
        for plot in self.plots:
            plot.set_at(index)
