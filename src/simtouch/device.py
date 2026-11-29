"""what a virtual device is, and where its events go."""

from __future__ import annotations

import fcntl
import itertools
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from evdev import ecodes as e

from . import isolation

IDENTITIES = ("visible", "isolated")

X_MAX = 32767
Y_MAX = 32767

# units per millimetre. libinput ignores a tablet without a resolution, and the
# touchscreen carries the same one so both describe a single surface
RESOLUTION = 100

BUS_USB = 0x03
VENDOR = 0x1234
PRODUCT = 0x5678
VERSION = 0x0001

# uinput's limit, including the terminating nul
MAX_NAME_BYTES = 80

SYSFS_INPUT = "/sys/devices/virtual/input"
# UI_GET_SYSNAME(64) from linux/uinput.h
_UI_GET_SYSNAME_64 = 0x8040552C

_serial = itertools.count()


class Writer(Protocol):
    """destination for a device's events. evdev.UInput satisfies it."""

    def write(self, etype: int, code: int, value: int) -> None: ...

    def syn(self) -> None: ...

    def close(self) -> None: ...


class Recorder:
    """a writer that keeps events in memory instead of creating a device.

    it can stand in for the opener of a device: TouchScreen(opener=Recorder).
    """

    def __init__(self, spec: DeviceSpec | None = None) -> None:
        self.spec = spec
        self.events: list[tuple[int, int, int]] = []
        self.closed = False

    def write(self, etype: int, code: int, value: int) -> None:
        self.events.append((etype, code, value))

    def syn(self) -> None:
        self.write(e.EV_SYN, e.SYN_REPORT, 0)

    def close(self) -> None:
        self.closed = True

    def frames(self) -> list[list[tuple[int, int, int]]]:
        """events grouped by SYN_REPORT, without the reports themselves."""
        frames: list[list[tuple[int, int, int]]] = []
        current: list[tuple[int, int, int]] = []
        for event in self.events:
            if event[:2] == (e.EV_SYN, e.SYN_REPORT):
                frames.append(current)
                current = []
            else:
                current.append(event)
        if current:
            raise ValueError("events after the last SYN_REPORT")
        return frames

    def clear(self) -> None:
        self.events.clear()


@dataclass(frozen=True)
class DeviceSpec:
    name: str
    identity: str
    phys: str
    capabilities: Mapping[int, list]
    input_props: tuple[int, ...]


def make_spec(
    label: str,
    identity: str,
    capabilities: Mapping[int, list],
    phys: str | None = None,
) -> DeviceSpec:
    """a udev rule can match the name "simtouch * (<identity>)" or the phys "simtouch/<identity>/*".

    libinput derives a device's group from its ids and phys. every device has the
    same ids, so each gets its own phys, and with it its own group, unless one is
    given to join that device's group.
    """
    if identity not in IDENTITIES:
        raise ValueError(f"identity must be one of {', '.join(IDENTITIES)}, not {identity!r}")

    name = f"simtouch {label} ({identity})"
    if len(name.encode()) >= MAX_NAME_BYTES:
        raise ValueError(f"device name is too long for uinput: {name!r}")

    if phys is None:
        # unique across processes. no dots and no "/input", where libinput cuts a group short
        phys = f"simtouch/{identity}/{os.getpid()}-{next(_serial)}"
    return DeviceSpec(name, identity, phys, capabilities, (e.INPUT_PROP_DIRECT,))


def sysfs_directory(fd: int) -> Path:
    """the /sys directory of the very device behind a uinput file descriptor."""
    name = fcntl.ioctl(fd, _UI_GET_SYSNAME_64, bytes(64)).split(b"\0", 1)[0].decode()
    return Path(SYSFS_INPUT, name)


def open_uinput(spec: DeviceSpec):
    """create the real device. needs write access to /dev/uinput.

    an isolated device is refused without the udev rule, and is only returned
    once udev has put it on the isolated seat.
    """
    from evdev import UInput

    isolated = spec.identity == "isolated"
    if isolated:
        isolation.require_rule()

    device = UInput(
        dict(spec.capabilities),
        name=spec.name,
        phys=spec.phys,
        bustype=BUS_USB,
        vendor=VENDOR,
        product=PRODUCT,
        version=VERSION,
        input_props=list(spec.input_props),
    )
    if isolated:
        try:
            isolation.verify(sysfs_directory(device.fd))
        except BaseException:
            device.close()
            raise
    return device


Opener = Callable[[DeviceSpec], Writer]


def to_units(value: float, maximum: int, what: str = "coordinate") -> int:
    """scale a normalised 0..1 value to device units."""
    # the tolerance absorbs float error from interpolation
    if not -1e-9 <= value <= 1 + 1e-9:
        raise ValueError(f"{what} must be between 0 and 1, not {value}")
    return int(round(min(1.0, max(0.0, value)) * maximum))


class Device:
    """shared lifetime handling for the virtual devices."""

    def __init__(self, spec: DeviceSpec, opener: Opener | None = None) -> None:
        self.spec = spec
        self.writer: Writer = (opener or open_uinput)(spec)
        self._closed = False

    @property
    def name(self) -> str:
        return self.spec.name

    def _sysfs(self) -> Path | None:
        """the /sys directory, if this is a real device."""
        fd = getattr(self.writer, "fd", -1)
        return None if self._closed or fd < 0 else sysfs_directory(fd)

    @property
    def devnode(self) -> str | None:
        """the /dev/input/event* path, if this is a real device."""
        directory = self._sysfs()
        node = None if directory is None else next(directory.glob("event*"), None)
        return None if node is None else f"/dev/input/{node.name}"

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError(f"{self.name} is closed")

    def _emit(self, events: list[tuple[int, int, int]]) -> None:
        for event in events:
            self.writer.write(*event)
        self.writer.syn()

    def _release(self) -> None:
        """end every ongoing interaction before the device goes away."""

    def close(self) -> None:
        if self._closed:
            return
        try:
            self._release()
        finally:
            self._closed = True
            self.writer.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()
