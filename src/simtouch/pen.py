"""a virtual pen on a screen tablet."""

from __future__ import annotations

from evdev import AbsInfo, ecodes as e

from . import pairing
from .device import RESOLUTION, X_MAX, Y_MAX, Device, Opener, make_spec, to_units
from .touch import TouchScreen, touch_capabilities

PRESSURE_MAX = 4095
DISTANCE_MAX = 255
HOVER_DISTANCE = 20
TILT_MAX = 90
# units per radian, which makes one unit about one degree
TILT_RESOLUTION = 57

_BUTTONS = {1: e.BTN_STYLUS, 2: e.BTN_STYLUS2}


def _capabilities() -> dict[int, list]:
    return {
        e.EV_KEY: [e.BTN_TOOL_PEN, e.BTN_TOOL_RUBBER, e.BTN_TOUCH, e.BTN_STYLUS, e.BTN_STYLUS2],
        e.EV_ABS: [
            (e.ABS_X, AbsInfo(0, 0, X_MAX, 0, 0, RESOLUTION)),
            (e.ABS_Y, AbsInfo(0, 0, Y_MAX, 0, 0, RESOLUTION)),
            (e.ABS_PRESSURE, AbsInfo(0, 0, PRESSURE_MAX, 0, 0, 0)),
            (e.ABS_DISTANCE, AbsInfo(0, 0, DISTANCE_MAX, 0, 0, 0)),
            (e.ABS_TILT_X, AbsInfo(0, -TILT_MAX, TILT_MAX, 0, 0, TILT_RESOLUTION)),
            (e.ABS_TILT_Y, AbsInfo(0, -TILT_MAX, TILT_MAX, 0, 0, TILT_RESOLUTION)),
        ],
    }


def _pressure_units(pressure: float) -> int:
    if not 0 < pressure <= 1:
        raise ValueError(f"pressure must be above 0 and at most 1, not {pressure}")
    # contact always carries some pressure, since libinput reads contact from it
    return max(1, to_units(pressure, PRESSURE_MAX, "pressure"))


def _tilt_units(tilt: tuple[float, float]) -> tuple[int, int]:
    if not all(-TILT_MAX <= angle <= TILT_MAX for angle in tilt):
        raise ValueError(f"tilt must be between -{TILT_MAX} and {TILT_MAX} degrees, not {tilt}")
    x, y = tilt
    return int(round(x)), int(round(y))


class Pen(Device):
    """a pen on a screen tablet covering a whole output, with coordinates from 0 to 1.

    the pen is out of range, hovering, or in contact:
    hover() brings it into range, press() touches down, lift() returns to
    hovering and leave() takes it out of range. tilt is (x, y) in degrees.

    libinput can reject touches while a pen is in range. paired_with=screen makes
    it do that to that screen, as on pen hardware, and gives the pen the screen's
    identity. without it, touches keep arriving. a real pen is only returned once
    udev shows that libinput will group it that way.
    """

    def __init__(
        self,
        name: str = "pen",
        identity: str | None = None,
        *,
        paired_with: TouchScreen | None = None,
        opener: Opener | None = None,
    ) -> None:
        if paired_with is not None:
            paired_with._check_open()
            if identity not in (None, paired_with.identity):
                raise ValueError(f"a paired pen takes its screen's identity, {paired_with.identity!r}")
            identity = paired_with.identity
        identity = identity or "visible"

        # the key of the tool in range: BTN_TOOL_PEN, BTN_TOOL_RUBBER or None
        self._tool: int | None = None
        self._contact = False
        self._pressure = 0
        self._position = (0, 0)
        self._tilt = (0, 0)
        self._distance = HOVER_DISTANCE
        self._held: set[int] = set()

        phys = None if paired_with is None else paired_with.spec.phys
        spec = make_spec(name, identity, _capabilities(), phys)
        # libinput pairs a tablet with the first touchscreen it sees, whatever its
        # group, and only a screen in the tablet's own group takes over from that
        # one. an unpaired pen therefore brings a silent screen in its group to
        # absorb the pairing
        self.stand_in: Device | None = None
        if paired_with is None:
            stand_in = make_spec(f"{name} stand-in", identity, touch_capabilities(1), spec.phys)
            self.stand_in = Device(stand_in, opener)
        try:
            super().__init__(spec, opener)
        except BaseException:
            if self.stand_in is not None:
                self.stand_in.close()
            raise
        try:
            self._check_pairing(paired_with)
        except BaseException:
            self.close()
            raise

    def _check_pairing(self, paired_with: TouchScreen | None) -> None:
        partner = self.stand_in if paired_with is None else paired_with
        directories = self._sysfs(), partner._sysfs()
        # nothing to look up for a device that only records
        if all(directories):
            name = "its stand-in" if paired_with is None else "the screen"
            pairing.verify(*directories, self.spec.phys, name)

    @property
    def in_range(self) -> bool:
        return self._tool is not None

    @property
    def in_contact(self) -> bool:
        return self._contact

    @property
    def is_eraser(self) -> bool:
        return self._tool == e.BTN_TOOL_RUBBER

    def hover(self, x: float, y: float, eraser: bool = False, *, tilt: tuple[float, float] | None = None) -> None:
        """come into range, or move while hovering. eraser says which end faces the screen.

        libinput drops a pen that has been silent for 50 ms until the first time
        it leaves, so keep calling this to hold a pen still.
        """
        self._check_open()
        if self._contact:
            raise RuntimeError("pen is in contact, use move() or lift() first")

        position = (to_units(x, X_MAX), to_units(y, Y_MAX))
        units = None if tilt is None else _tilt_units(tilt)
        tool = e.BTN_TOOL_RUBBER if eraser else e.BTN_TOOL_PEN

        # the kernel wants the old tool gone in its own report before the new one
        if self._tool is not None and self._tool != tool:
            self.leave()

        entering = self._tool is None
        self._tool = tool
        self._position = position
        if units is not None:
            self._tilt = units
        # the kernel drops unchanged values, so the distance alternates to make
        # every report of a still pen reach libinput
        self._distance = HOVER_DISTANCE if entering or self._distance != HOVER_DISTANCE else HOVER_DISTANCE + 1

        events = [(e.EV_KEY, tool, 1)] if entering else []
        events += self._motion()
        if entering:
            events.append((e.EV_ABS, e.ABS_PRESSURE, 0))
        events.append((e.EV_ABS, e.ABS_DISTANCE, self._distance))
        self._emit(events)

    def press(self, pressure: float) -> None:
        """touch the screen where the pen hovers. libinput reports contact from 0.05 up."""
        self._check_open()
        if self._tool is None:
            raise RuntimeError("pen is out of range, call hover() first")
        if self._contact:
            raise RuntimeError("pen is already in contact")

        self._pressure = _pressure_units(pressure)
        self._contact = True
        self._emit([
            (e.EV_ABS, e.ABS_DISTANCE, 0),
            (e.EV_ABS, e.ABS_PRESSURE, self._pressure),
            (e.EV_KEY, e.BTN_TOUCH, 1),
        ])

    def move(
        self,
        x: float,
        y: float,
        pressure: float | None = None,
        *,
        tilt: tuple[float, float] | None = None,
    ) -> None:
        """draw: move while in contact, keeping the pressure unless given."""
        self._check_open()
        if not self._contact:
            raise RuntimeError("pen is not in contact, use hover() or press() first")

        position = (to_units(x, X_MAX), to_units(y, Y_MAX))
        units = None if tilt is None else _tilt_units(tilt)
        if pressure is not None:
            self._pressure = _pressure_units(pressure)
        self._position = position
        if units is not None:
            self._tilt = units
        self._emit([*self._motion(), (e.EV_ABS, e.ABS_PRESSURE, self._pressure)])

    def lift(self) -> None:
        """end contact and keep hovering."""
        self._check_open()
        if not self._contact:
            raise RuntimeError("pen is not in contact")

        self._contact = False
        self._pressure = 0
        self._distance = HOVER_DISTANCE
        self._emit([
            (e.EV_ABS, e.ABS_PRESSURE, 0),
            (e.EV_KEY, e.BTN_TOUCH, 0),
            (e.EV_ABS, e.ABS_DISTANCE, self._distance),
        ])

    def leave(self) -> None:
        """go out of range, lifting first if needed."""
        self._check_open()
        if self._tool is None:
            raise RuntimeError("pen is already out of range")
        if self._contact:
            self.lift()

        events = [(e.EV_KEY, code, 0) for code in sorted(self._held)]
        events += [(e.EV_ABS, e.ABS_DISTANCE, 0), (e.EV_KEY, self._tool, 0)]
        self._held.clear()
        self._tool = None
        self._tilt = (0, 0)
        self._emit(events)

    def button(self, number: int, down: bool) -> None:
        """press or release barrel button 1 or 2 while the pen is in range."""
        self._check_open()
        if number not in _BUTTONS:
            raise ValueError(f"button must be 1 or 2, not {number}")
        if self._tool is None:
            raise RuntimeError("pen is out of range, call hover() first")

        code = _BUTTONS[number]
        if (code in self._held) == bool(down):
            return
        self._held.symmetric_difference_update({code})
        self._emit([(e.EV_KEY, code, int(bool(down)))])

    def _motion(self) -> list[tuple[int, int, int]]:
        return [
            (e.EV_ABS, e.ABS_X, self._position[0]),
            (e.EV_ABS, e.ABS_Y, self._position[1]),
            (e.EV_ABS, e.ABS_TILT_X, self._tilt[0]),
            (e.EV_ABS, e.ABS_TILT_Y, self._tilt[1]),
        ]

    def _release(self) -> None:
        if self._tool is not None:
            self.leave()

    def close(self) -> None:
        try:
            super().close()
        finally:
            # after the pen, so it never outlives its stand-in
            if self.stand_in is not None:
                self.stand_in.close()
