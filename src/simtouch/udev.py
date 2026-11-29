"""what udev has recorded about devices."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

# the records libudev reads. reading them directly needs no udevadm on the PATH
UDEV_DATA = "/run/udev/data"

T = TypeVar("T")


def properties(key: str) -> dict[str, str]:
    """the properties in one record, or nothing if udev has not written it."""
    try:
        lines = Path(UDEV_DATA, key).read_text(errors="replace").splitlines()
    except OSError:
        return {}
    return dict(line[2:].split("=", 1) for line in lines if line.startswith("E:") and "=" in line)


def node_properties(node: Path) -> dict[str, str]:
    """the record of the event node at this sysfs directory, which udev files under its number."""
    try:
        number = (node / "dev").read_text().strip()
    except OSError:
        return {}
    return properties(f"c{number}")


def is_set_up(record: dict[str, str]) -> bool:
    """whether udev has run its input rules on the device."""
    return "ID_INPUT" in record


def poll(probe: Callable[[], T], done: Callable[[T], bool], timeout: float) -> T:
    """probe until the result will do or the time is up, and return the last one.

    udev works in the background, and a record can be left over from a removed
    device with the same number, so only the deadline settles a bad result.
    """
    deadline = time.monotonic() + timeout
    while True:
        result = probe()
        if done(result) or time.monotonic() >= deadline:
            return result
        time.sleep(0.02)
