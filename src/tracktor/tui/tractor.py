"""The tractor of the logo, driving about where the log goes while no job has been chosen: it comes in, skids round,
does a wheelie and parks, with a curve coming out of its exhaust; after a while it drives off, and again.  Drawn with
the characters of a quarter of a cell (2 × 2 dots each) from the shapes of the logo (icons/tracktor.svg), so that it
can turn, tilt and be of any size.  Nothing is random: a frame depends on its number and on the size only."""
import math
from functools import lru_cache

FRAME_S = 0.08                        # seconds between frames
MIN_SIZE = (30, 7)                    # characters and lines it needs, at least
MAX_ROWS = 15                         # lines of the tractor, at most
QUARTERS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"         # by its dots: 1 top left, 2 top right, 4 bottom left, 8 bottom right

# The logo's units: y down, the ground under its wheels, the middle of the tractor
GROUND, MIDDLE, HEIGHT, HALF = 111, 64, 97, 48
REAR, FRONT = (42, 88, 23, 13, 5), (96, 96, 14, 7, 2.5)              # wheels: x, y, radius, dark ring, hub
CURVE = ((90, 40), (97, 28), (104, 34), (116, 16))                   # out of the exhaust

# The frames where each part of the show ends
DRIVE, SKID, LAND, PARKED, LEAVE = 22, 46, 70, 165, 188
LOOP = LEAVE + 8
WHEELIE = 52                          # its start, after a moment still
DUST_LIFE = 15


def frame(n, width, height):
    """Frame n of the show -> `height` lines (text, styles) of `width` characters, styles as in model.Line; []
    if there is no room for it."""
    if width < MIN_SIZE[0] or height < MIN_SIZE[1]:
        return []
    return _frame(n % LOOP, width, height)


@lru_cache(maxsize=2 * LOOP)
def _frame(n, width, height):
    rows = min(height - 1, MAX_ROWS)
    unit = HEIGHT / (2 * rows)                       # of the logo, in a dot's height; a dot is half as wide
    top = (height - 1 - rows) * 2 // 3               # blank lines above
    x, turn, tilt, spin, curve = pose(n, width)
    dots = {}                                        # (column, row) in dots -> style
    for px, py in dust(n, width, unit):
        dots[px, py] = "dust"
    left = round(2 * x)
    for (px, py), style in sprite(unit, turn, tilt, spin, curve).items():
        dots[left + px, py] = style
    lines = [("", ())] * top
    for row in range(rows):
        lines.append(text_line([[dots.get((2 * col + i % 2, 2 * (row - rows) + i // 2)) for i in range(4)]
                                for col in range(width)]))
    return lines + [ground(n, width)] + [("", ())] * (height - 1 - rows - top)


def text_line(cells):
    """A line from the four dots of each character; a character has one colour, that of the tractor if it is there."""
    text, styles, last = "", [], None
    for col, cell in enumerate(cells):
        text += QUARTERS[sum(1 << i for i, dot in enumerate(cell) if dot)]
        style = next((s for s in ("tractor", "smoke", "dust") if s in cell), None)
        if style and style == last:
            styles[-1] = (styles[-1][0], col + 1, style)
        elif style:
            styles.append((col, col + 1, style))
        last = style
    return text, tuple(styles)


# ── the show ──
def ease(t):
    """0 → 1, fast at first and slower and slower."""
    return 1 - (1 - min(max(t, 0), 1)) ** 2


def place(n, width):
    """Where the middle of the tractor is, in characters."""
    middle, slide, out = width / 2, width * 0.16, HALF / HEIGHT * 2 * MAX_ROWS + 4
    if n < DRIVE:
        return -out + (middle - slide + out) * n / DRIVE
    if n < SKID:
        return middle - slide + slide * ease((n - DRIVE) / (SKID - DRIVE))
    if n < PARKED:
        return middle
    return middle + (width - middle + out) * ((n - PARKED) / (LEAVE - PARKED)) ** 2


def pose(n, width):
    """-> (place, turn, tilt, spin of the wheels, part of the curve drawn), rounded so that frames are reused."""
    x, turn, tilt = place(n, width), 0, 0
    if DRIVE <= n < SKID:                            # all the way round
        turn = round(24 * ease((n - DRIVE) / (SKID - DRIVE))) % 24
    elif WHEELIE <= n < LAND:
        t = (n - WHEELIE) / (LAND - WHEELIE)
        tilt = round(26 * math.sin(math.pi * t ** 0.7))
    elif PARKED <= n < PARKED + 10:                  # it starts with its nose up
        tilt = round(12 * math.sin(math.pi * (n - PARKED) / 10))
    spin = n % 4 if n < DRIVE or WHEELIE <= n < LAND or n >= PARKED else 0
    parked = n - LAND
    curve = min(parked % 32 / 20, 1) if 0 <= parked < PARKED - LAND else (n % 4 + 1) / 4
    return x, turn, tilt, spin, round(curve, 2)


def dust(n, width, unit):
    """The dots of the clouds raised by the rear wheel in the skid, on landing and on leaving."""
    out = set()
    for born in range(max(n - DUST_LIFE, 0), n + 1):
        if not (DRIVE - 3 <= born < SKID - 4 or LAND - 2 <= born <= LAND or PARKED <= born < PARKED + 8):
            continue
        age = n - born
        size = (3 + 0.9 * age) / unit
        side = 1 if born == LAND else -1             # landing: the front wheel
        x = 2 * place(born, width) + 2 * (side * 28 - 0.8 * age + (born * 7 % 11) - 5) / unit
        y = -size * 0.7 - age * 0.7 / unit
        for px in range(int(x - 2 * size), int(x + 2 * size) + 1):
            for py in range(int(y - size) - 1, 0):
                if ((px - x) / 2) ** 2 + (py - y) ** 2 <= size ** 2 and (px * 7 + py * 13 + born) % DUST_LIFE > age + 1:
                    out.add((px, py))
    return out


def ground(n, width):
    """The ground, with the marks of the skid on it."""
    unit = HALF / HEIGHT * MAX_ROWS
    a = min(max(int(place(DRIVE, width) - unit), 0), width)
    b = min(max(int(place(min(n, SKID), width)), a), width) if n >= DRIVE else a
    return "─" * a + "━" * (b - a) + "─" * (width - b), ((0, width, "dim"),)


# ── the drawing ──
@lru_cache(maxsize=512)
def sprite(unit, turn, tilt, spin, curve):
    """The dots of the tractor -> {(column from its middle, row from the ground: -1 the first): style}.  `turn`: 24ths
    of a turn; `tilt`: degrees, on the rear wheel."""
    cos = math.cos(math.tau * turn / 24)
    front = abs(cos) < 0.4                           # it is seen from the front (or from behind)
    squeeze = math.copysign(max(abs(cos), 0.55), cos)
    sin_t, cos_t = math.sin(math.radians(tilt)), math.cos(math.radians(tilt))
    out = {}
    columns, rows = int(2 * 66 / unit), int(125 / unit)
    for px in range(-columns, columns + 1):
        for py in range(-rows, 0):
            x, y = (px + 0.5) * unit / 2, (py + 0.5) * unit
            if front:
                style = front_view(x, GROUND + y)
            else:
                x = x / squeeze + MIDDLE - REAR[0]
                x, y = x * cos_t - y * sin_t, x * sin_t + y * cos_t
                style = side_view(REAR[0] + x, GROUND + y, spin, curve, 0.75 * unit)
            if style:
                out[px, py] = style
    return out


def side_view(x, y, spin, curve, thick):
    """What the logo has at (x, y): "tractor", "smoke" (the curve) or None."""
    for wx, wy, radius, ring, hub in (REAR, FRONT):
        r = math.hypot(x - wx, y - wy)
        if r <= radius:
            if hub < r < ring:                       # the dark ring, with two spokes that turn
                angle = math.atan2(y - wy, x - wx) - spin * math.pi / 4
                return "tractor" if radius > 20 and abs(math.sin(angle)) * r < 0.9 * thick else None
            return "tractor"
        if r <= radius + thick and y < wy:           # a gap between the wheel and the body
            return None
    if 33 <= x <= 57 and 37 <= y <= 54:              # the window
        return None
    if 26 <= x <= 64 and 30 <= y <= 74 or 58 <= x <= 106 and 58 <= y <= 80 or 86 <= x <= 93 and 40 <= y <= 62:
        return "tractor"
    end = CURVE[0][0] + curve * (CURVE[-1][0] - CURVE[0][0])
    for (xa, ya), (xb, yb) in zip(CURVE, CURVE[1:]):
        t = min(max(((x - xa) * (xb - xa) + (y - ya) * (yb - ya)) / ((xb - xa) ** 2 + (yb - ya) ** 2), 0), 1)
        if x <= end and math.hypot(x - xa - t * (xb - xa), y - ya - t * (yb - ya)) <= max(2.5, thick):
            return "smoke"
    return None


def front_view(x, y):
    x = abs(x)
    if x <= 12 and 37 <= y <= 54 or 6 <= x <= 11 and 68 <= y <= 75:       # the window and the lights
        return None
    if x <= 19 and 30 <= y <= 60 or x <= 15 and 60 <= y <= 95 or 20 <= x <= 31 and 66 <= y or x <= 31 and 84 <= y <= 90:
        return "tractor"
    return None
