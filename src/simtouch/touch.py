"""a virtual multitouch touchscreen speaking multitouch protocol B."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from evdev import AbsInfo, ecodes as e

from .device import RESOLUTION, X_MAX, Y_MAX, Device, Opener, make_spec, to_units

SIZE_MAX = 255
FINGER_SIZE = 40
TRACKING_ID_MAX = 65535


def touch_capabilities(slots: int) -> dict[int, list]:
    def axis(maximum: int, resolution: int = 0) -> AbsInfo:
        return AbsInfo(0, 0, maximum, 0, 0, resolution)

    # no BTN_TOOL_FINGER, DOUBLETAP or TRIPLETAP: libinput ignores them on a
    # multitouch screen, and the kernel's event-codes document says userspace
    # reads BTN_TOOL_FINGER as the mark of a touchpad
    return {
        e.EV_KEY: [e.BTN_TOUCH],
        e.EV_ABS: [
            (e.ABS_X, axis(X_MAX, RESOLUTION)),
            (e.ABS_Y, axis(Y_MAX, RESOLUTION)),
            (e.ABS_MT_SLOT, axis(slots - 1)),
            (e.ABS_MT_POSITION_X, axis(X_MAX, RESOLUTION)),
            (e.ABS_MT_POSITION_Y, axis(Y_MAX, RESOLUTION)),
            (e.ABS_MT_TRACKING_ID, axis(TRACKING_ID_MAX)),
            (e.ABS_MT_TOUCH_MAJOR, axis(SIZE_MAX)),
            (e.ABS_MT_WIDTH_MAJOR, axis(SIZE_MAX)),
        ],
    }


def _check_size(size: int) -> int:
    if not 0 <= size <= SIZE_MAX:
        raise ValueError(f"contact size must be between 0 and {SIZE_MAX}, not {size}")
    return size


@dataclass
class _SlotChange:
    """what one slot has to report in the pending frame."""

    tracking_id: int | None = None
    state: tuple[int, int, int, int] | None = None
    lifted: bool = False


class Finger:
    """one contact. it holds a slot from down() until up()."""

    def __init__(self, screen: TouchScreen, major: int, width: int | None) -> None:
        self._screen = screen
        self.major = _check_size(major)
        self.width = self.major if width is None else _check_size(width)
        self.slot: int | None = None
        self.tracking_id: int | None = None
        self.position = (0, 0)

    @property
    def is_down(self) -> bool:
        return self.slot is not None

    def down(self, x: float, y: float, *, major: int | None = None, width: int | None = None) -> None:
        if self.is_down:
            raise RuntimeError("finger is already down")
        self._screen._down(self, self._update(x, y, major, width))

    def move(self, x: float, y: float, *, major: int | None = None, width: int | None = None) -> None:
        if not self.is_down:
            raise RuntimeError("finger is not down")
        self._screen._move(self, self._update(x, y, major, width))

    def up(self) -> None:
        if not self.is_down:
            raise RuntimeError("finger is not down")
        self._screen._up(self)

    def _update(self, x: float, y: float, major: int | None, width: int | None) -> tuple[int, int, int, int]:
        # validate everything before changing anything
        position = (to_units(x, X_MAX), to_units(y, Y_MAX))
        if major is not None:
            major = _check_size(major)
        if width is not None:
            width = _check_size(width)
        elif major is not None:
            width = major

        self._screen._check_open()
        self.position = position
        self.major = self.major if major is None else major
        self.width = self.width if width is None else width
        return (*self.position, self.major, self.width)


class TouchScreen(Device):
    """a direct touchscreen covering a whole output, with coordinates from 0 to 1."""

    def __init__(
        self,
        slots: int = 10,
        name: str = "touchscreen",
        identity: str = "visible",
        *,
        opener: Opener | None = None,
    ) -> None:
        if slots < 1:
            raise ValueError("a touchscreen needs at least one slot")
        self.slots = slots
        # fingers on the glass, oldest first
        self._contacts: list[Finger] = []
        self._pending: dict[int, _SlotChange] = {}
        self._depth = 0
        self._touching = False
        self._next_tracking_id = 0
        self.identity = identity
        super().__init__(make_spec(name, identity, touch_capabilities(slots)), opener)

    def finger(self, *, major: int = FINGER_SIZE, width: int | None = None) -> Finger:
        """a new contact, not yet touching. a large major makes a palm."""
        return Finger(self, major, width)

    @contextmanager
    def frame(self) -> Iterator[None]:
        """send every finger change made inside the block as one report."""
        self._check_open()
        self._depth += 1
        try:
            yield
        finally:
            # also runs on errors, so the device never disagrees with the fingers
            self._depth -= 1
            if not self._depth:
                self._commit()

    def _down(self, finger: Finger, state: tuple[int, int, int, int]) -> None:
        # a slot lifted in this frame stays taken until the lift has been sent
        taken = {contact.slot for contact in self._contacts} | self._pending.keys()
        slot = next((index for index in range(self.slots) if index not in taken), None)
        if slot is None:
            raise RuntimeError(f"all {self.slots} slots are in use")

        with self.frame():
            finger.slot = slot
            finger.tracking_id = self._allocate_tracking_id()
            self._contacts.append(finger)
            self._pending[slot] = _SlotChange(tracking_id=finger.tracking_id, state=state)

    def _move(self, finger: Finger, state: tuple[int, int, int, int]) -> None:
        with self.frame():
            self._pending.setdefault(finger.slot, _SlotChange()).state = state

    def _up(self, finger: Finger) -> None:
        self._check_open()
        change = self._pending.get(finger.slot)
        if change is not None and change.tracking_id is not None:
            # one report cannot carry both ends of a contact
            raise RuntimeError("finger cannot go down and up in the same frame")

        with self.frame():
            self._pending.setdefault(finger.slot, _SlotChange()).lifted = True
            self._contacts.remove(finger)
            finger.slot = None
            finger.tracking_id = None

    def _allocate_tracking_id(self) -> int:
        in_use = {contact.tracking_id for contact in self._contacts}
        while True:
            tracking_id = self._next_tracking_id
            self._next_tracking_id = (tracking_id + 1) % (TRACKING_ID_MAX + 1)
            if tracking_id not in in_use:
                return tracking_id

    def _commit(self) -> None:
        if not self._pending:
            return

        events: list[tuple[int, int, int]] = []
        for slot, change in sorted(self._pending.items()):
            events.append((e.EV_ABS, e.ABS_MT_SLOT, slot))
            if change.tracking_id is not None:
                events.append((e.EV_ABS, e.ABS_MT_TRACKING_ID, change.tracking_id))
            if change.state is not None:
                codes = (e.ABS_MT_POSITION_X, e.ABS_MT_POSITION_Y, e.ABS_MT_TOUCH_MAJOR, e.ABS_MT_WIDTH_MAJOR)
                events.extend((e.EV_ABS, code, value) for code, value in zip(codes, change.state))
            if change.lifted:
                events.append((e.EV_ABS, e.ABS_MT_TRACKING_ID, -1))
        self._pending.clear()

        # the single-touch axes follow the oldest contact
        if self._contacts:
            x, y = self._contacts[0].position
            events.append((e.EV_ABS, e.ABS_X, x))
            events.append((e.EV_ABS, e.ABS_Y, y))

        if bool(self._contacts) != self._touching:
            self._touching = bool(self._contacts)
            events.append((e.EV_KEY, e.BTN_TOUCH, int(self._touching)))

        self._emit(events)

    def _release(self) -> None:
        self._commit()
        with self.frame():
            for finger in list(self._contacts):
                finger.up()
