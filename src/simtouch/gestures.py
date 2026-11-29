"""ready-made gestures. each one adds its steps to a timeline."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .device import X_MAX, Y_MAX
from .pen import Pen
from .timing import Point, Timeline, path
from .touch import TouchScreen

# how long fingers rest after landing, and between the parts of a longer gesture
SETTLE = 0.05
SEGMENT_PAUSE = 0.04
# well under the 50 ms of silence after which libinput can drop a pen out of contact
PEN_PAUSE = 0.02

PALM_MAJOR = 200
PALM_WIDTH = 230


def _units(x: int, y: int) -> Point:
    """a position given in touchscreen units."""
    return x / X_MAX, y / Y_MAX


def _two_fingers(
    timeline: Timeline,
    screen: TouchScreen,
    start: tuple[Point, Point],
    segments: Sequence[tuple[Point, Point, float]],
    *,
    segment_pause: float = 0.0,
) -> None:
    first, second = screen.finger(), screen.finger()

    def down() -> None:
        with screen.frame():
            first.down(*start[0])
            second.down(*start[1])

    def move(points: tuple[Point, Point]) -> None:
        with screen.frame():
            first.move(*points[0])
            second.move(*points[1])

    def up() -> None:
        with screen.frame():
            first.up()
            second.up()

    timeline.at(0, down)
    time = SETTLE
    current = start
    for end_first, end_second, duration in segments:
        pairs = zip(path([current[0], end_first], duration), path([current[1], end_second], duration))
        time = timeline.follow(time, pairs, move) + segment_pause
        current = (end_first, end_second)
    timeline.at(time, up)


def tap(timeline: Timeline, screen: TouchScreen) -> None:
    finger = screen.finger()
    timeline.at(0, lambda: finger.down(*_units(16000, 16000)))
    timeline.at(0.12, finger.up)


def drag(timeline: Timeline, screen: TouchScreen) -> None:
    finger = screen.finger()
    start, end = _units(14000, 14000), _units(21000, 16500)
    timeline.at(0, lambda: finger.down(*start))
    time = timeline.follow(SETTLE, path([start, end], 0.22), lambda point: finger.move(*point))
    timeline.at(time, finger.up)


# two fingers close together and further apart around the same centre
_NEAR = (_units(16717, 16717), _units(17283, 17283))
_WIDE = (_units(15939, 15939), _units(18061, 18061))
# two fingers side by side
_LEVEL = (_units(16500, 15000), _units(17500, 15000))
_LEVEL_MOVED = (_units(20500, 19500), _units(21500, 19500))


def two_finger_pan(timeline: Timeline, screen: TouchScreen) -> None:
    _two_fingers(timeline, screen, _LEVEL, [(*_LEVEL_MOVED, 0.24)])


def pinch_in(timeline: Timeline, screen: TouchScreen) -> None:
    _two_fingers(timeline, screen, _WIDE, [(*_NEAR, 0.24)])


def pinch_out(timeline: Timeline, screen: TouchScreen) -> None:
    _two_fingers(timeline, screen, _NEAR, [(*_WIDE, 0.24)])


def pan_zoom(timeline: Timeline, screen: TouchScreen) -> None:
    _two_fingers(
        timeline,
        screen,
        _LEVEL,
        [(*_LEVEL_MOVED, 0.24), (_units(19750, 18250), _units(22250, 20750), 0.24)],
        segment_pause=SEGMENT_PAUSE,
    )


def zoom_pan(timeline: Timeline, screen: TouchScreen) -> None:
    _two_fingers(
        timeline,
        screen,
        _NEAR,
        [(*_WIDE, 0.24), (_units(19939, 18439), _units(22061, 20561), 0.24)],
        segment_pause=SEGMENT_PAUSE,
    )


def zoom_dezoom(timeline: Timeline, screen: TouchScreen) -> None:
    _two_fingers(timeline, screen, _NEAR, [(*_WIDE, 0.24), (*_NEAR, 0.24)], segment_pause=SEGMENT_PAUSE)


def zoom_dezoom_pan(timeline: Timeline, screen: TouchScreen) -> None:
    _two_fingers(
        timeline,
        screen,
        _NEAR,
        [(*_WIDE, 0.24), (*_NEAR, 0.24), (_units(20717, 18717), _units(21283, 19283), 0.26)],
        segment_pause=SEGMENT_PAUSE,
    )


def _stroke(timeline: Timeline, pen: Pen, start: float) -> float:
    """approach, draw a bent line with rising pressure, lift and leave."""
    line = [(0.42, 0.50), (0.50, 0.46), (0.58, 0.50)]
    draw = list(path(line, 0.5))
    time = timeline.follow(start, path([(0.40, 0.52), line[0]], 0.2), lambda point: pen.hover(*point))
    timeline.at(time, lambda: pen.press(0.3))
    time = timeline.follow(
        time + PEN_PAUSE,
        enumerate(draw, start=1),
        lambda item: pen.move(*item[1], pressure=0.3 + 0.4 * item[0] / len(draw)),
    )
    timeline.at(time, pen.lift)
    time = timeline.follow(time + PEN_PAUSE, path([line[-1], (0.60, 0.52)], 0.15), lambda point: pen.hover(*point))
    timeline.at(time, pen.leave)
    return time


def pen_stroke(timeline: Timeline, pen: Pen) -> None:
    _stroke(timeline, pen, 0)


def pen_hover(timeline: Timeline, pen: Pen) -> None:
    loop = [(0.42, 0.45), (0.58, 0.45), (0.58, 0.55), (0.42, 0.55), (0.42, 0.45)]
    timeline.at(0, lambda: pen.hover(*loop[0]))
    time = timeline.follow(PEN_PAUSE, path(loop, 1.2), lambda point: pen.hover(*point))
    timeline.at(time, pen.leave)


def pen_eraser(timeline: Timeline, pen: Pen) -> None:
    """come into range tip first, flip to the eraser and rub back and forth."""
    rub = [(0.44, 0.50), (0.56, 0.50), (0.44, 0.50), (0.56, 0.50)]

    def erase_hover(point: Point) -> None:
        pen.hover(*point, eraser=True)

    time = timeline.follow(0, path([(0.42, 0.52), (0.44, 0.52)], 0.2), lambda point: pen.hover(*point))
    time = timeline.follow(time, path([(0.44, 0.52), rub[0]], 0.2), erase_hover)
    timeline.at(time, lambda: pen.press(0.6))
    time = timeline.follow(time + PEN_PAUSE, path(rub, 0.8), lambda point: pen.move(*point))
    timeline.at(time, pen.lift)
    time = timeline.follow(time + PEN_PAUSE, path([rub[-1], (0.58, 0.52)], 0.15), erase_hover)
    timeline.at(time, pen.leave)


def palm_rest(timeline: Timeline, screen: TouchScreen, pen: Pen) -> None:
    """draw a stroke while a palm rests on the screen next to it."""
    palm = screen.finger(major=PALM_MAJOR, width=PALM_WIDTH)
    timeline.at(0, lambda: palm.down(0.62, 0.62))
    time = _stroke(timeline, pen, SETTLE)
    timeline.at(time + SETTLE, palm.up)


@dataclass(frozen=True)
class Gesture:
    """run is called with the timeline, then the touchscreen and pen it asks for."""

    run: Callable[..., None]
    description: str
    touch: bool = False
    pen: bool = False


GESTURES: dict[str, Gesture] = {
    "tap": Gesture(tap, "one finger taps", touch=True),
    "drag": Gesture(drag, "one finger drags", touch=True),
    "two-finger-pan": Gesture(two_finger_pan, "two fingers pan", touch=True),
    "pinch-in": Gesture(pinch_in, "two fingers pinch together", touch=True),
    "pinch-out": Gesture(pinch_out, "two fingers spread apart", touch=True),
    "pan-zoom": Gesture(pan_zoom, "pan, then zoom in", touch=True),
    "zoom-pan": Gesture(zoom_pan, "zoom in, then pan", touch=True),
    "zoom-dezoom": Gesture(zoom_dezoom, "zoom in, then back out", touch=True),
    "zoom-dezoom-pan": Gesture(zoom_dezoom_pan, "zoom in, back out, then pan", touch=True),
    "pen-stroke": Gesture(pen_stroke, "the pen draws a stroke", pen=True),
    "pen-hover": Gesture(pen_hover, "the pen circles without touching", pen=True),
    "pen-eraser": Gesture(pen_eraser, "the pen flips over and erases", pen=True),
    "palm-rest": Gesture(palm_rest, "the pen draws while a palm rests nearby", touch=True, pen=True),
}
