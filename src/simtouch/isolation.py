"""keeping isolated devices off the desktop.

a udev rule moves them to their own seat. without it they would drive the
desktop, so they are only created while it is installed, and each one's seat is
checked before it can send anything.
"""

from __future__ import annotations

import getpass
import re
import shlex
import time
from importlib import resources
from pathlib import Path

SEAT = "seat-simtouch"
GROUP = "simtouch"
RULES_FILE = "72-simtouch.rules"

# highest priority first, as udev reads them
RULE_DIRS = ("/etc/udev/rules.d", "/run/udev/rules.d", "/usr/lib/udev/rules.d", "/lib/udev/rules.d")
# the records libudev reads. reading them directly needs no udevadm on the PATH
UDEV_DATA = "/run/udev/data"

_NAME_MATCH = 'ATTRS{name}=="simtouch * (isolated)"'
_SEAT_ASSIGNMENT = re.compile(rf'ENV\{{ID_SEAT\}}\s*:?=\s*"{SEAT}"')


class IsolationError(RuntimeError):
    """an isolated device cannot be guaranteed to stay off the desktop."""


def rule_installed() -> bool:
    """whether udev has a rule that moves isolated devices to their seat."""
    seen: set[str] = set()
    for directory in RULE_DIRS:
        for file in sorted(Path(directory).glob("*.rules")):
            # a file hides its namesakes further down, even when empty or a link to /dev/null
            if file.name in seen:
                continue
            seen.add(file.name)
            try:
                text = file.read_text(errors="replace")
            except OSError:
                continue
            for line in text.replace("\\\n", "").splitlines():
                if not line.lstrip().startswith("#") and _NAME_MATCH in line and _SEAT_ASSIGNMENT.search(line):
                    return True
    return False


def require_rule() -> None:
    if not rule_installed():
        raise IsolationError(
            f"no udev rule moves isolated devices to {SEAT}, so none was created. "
            "run `simtouch isolation` for the setup commands"
        )


def _properties(key: str) -> dict[str, str]:
    """what udev has recorded about a device, or nothing if it has not finished."""
    try:
        lines = Path(UDEV_DATA, key).read_text(errors="replace").splitlines()
    except OSError:
        return {}
    return dict(line[2:].split("=", 1) for line in lines if line.startswith("E:") and "=" in line)


def _seats(device: Path) -> dict[str, str | None]:
    """the seat of an input device and of its event node, None while udev is still working.

    libinput goes by the event node's seat. udev files that under the node's
    number, which a new device can inherit from a removed one before udev has
    caught up, so the device's own record, under its unique name, has to agree.
    """
    keys = {device.name: f"+input:{device.name}"}
    for node in device.glob("event*"):
        try:
            keys[node.name] = "c" + (node / "dev").read_text().strip()
        except OSError:
            keys[node.name] = ""

    seats: dict[str, str | None] = {}
    for name, key in keys.items():
        properties = _properties(key) if key else {}
        # ID_INPUT shows that udev's input rules have run. no ID_SEAT means seat0
        seats[name] = properties.get("ID_SEAT", "seat0") if "ID_INPUT" in properties else None
    return seats


def verify(device: Path, timeout: float = 5.0) -> None:
    """wait until udev has put the device at this sysfs directory on the isolated seat, or raise."""
    deadline = time.monotonic() + timeout
    while True:
        seats = _seats(device)
        # two entries: the device and its event node
        if len(seats) > 1 and all(seat == SEAT for seat in seats.values()):
            return
        # udev works in the background, and old records can linger, so only the deadline settles it
        if time.monotonic() >= deadline:
            break
        time.sleep(0.02)

    found = ", ".join(f"{name} on {seat or 'an unknown seat'}" for name, seat in seats.items())
    raise IsolationError(
        f"udev did not move the device to {SEAT} within {timeout:g} s ({found}). "
        "check the rule from `simtouch isolation`, then run: sudo udevadm control --reload"
    )


def rules_path() -> str:
    """the copy of the udev rule that comes with this package."""
    return str(resources.files("simtouch") / RULES_FILE)


def setup_instructions() -> str:
    """the one-time setup, as commands for the user to run."""
    user = shlex.quote(getpass.getuser())
    return f"""\
# one-time setup for isolated devices. run these yourself:
sudo groupadd --force --system {GROUP}
sudo usermod -aG {GROUP} {user}
sudo install -Dm644 {shlex.quote(rules_path())} /etc/udev/rules.d/{RULES_FILE}
sudo udevadm control --reload
# then log in again to pick up the {GROUP} group, or start a shell that has it: sg {GROUP}
# the group lets a test compositor open the devices. creating them still takes write access to /dev/uinput
"""
