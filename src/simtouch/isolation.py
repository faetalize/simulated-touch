"""keeping isolated devices off the desktop.

a udev rule moves them to their own seat. without it they would drive the
desktop, so they are only created while it is installed, and each one's seat is
checked before it can send anything.
"""

from __future__ import annotations

import getpass
import os
import re
import shlex
from importlib import resources
from pathlib import Path

from . import udev

SEAT = "seat-simtouch"
GROUP = "simtouch"
RULES_FILE = "72-simtouch.rules"
UINPUT = "/dev/uinput"

# highest priority first, as udev reads them
RULE_DIRS = ("/etc/udev/rules.d", "/run/udev/rules.d", "/usr/lib/udev/rules.d", "/lib/udev/rules.d")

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


def _seats(device: Path) -> dict[str, str | None]:
    """the seat of an input device and of its event node, None while udev is still working.

    libinput goes by the event node's seat. udev files that under the node's
    number, which a new device can inherit from a removed one before udev has
    caught up, so the device's own record, under its unique name, has to agree.
    """
    records = {device.name: udev.properties(f"+input:{device.name}")}
    for node in device.glob("event*"):
        records[node.name] = udev.node_properties(node)

    # no ID_SEAT means seat0
    return {
        name: record.get("ID_SEAT", "seat0") if udev.is_set_up(record) else None
        for name, record in records.items()
    }


def _isolated(seats: dict[str, str | None]) -> bool:
    # two entries: the device and its event node
    return len(seats) > 1 and all(seat == SEAT for seat in seats.values())


def verify(device: Path, timeout: float = 5.0) -> None:
    """wait until udev has put the device at this sysfs directory on the isolated seat, or raise."""
    seats = udev.poll(lambda: _seats(device), _isolated, timeout)
    if _isolated(seats):
        return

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
    writable = os.access(UINPUT, os.W_OK)

    lines = [
        "# one-time setup for isolated devices. run these yourself:",
        f"sudo groupadd --force --system {GROUP}",
        f"sudo usermod -aG {GROUP} {user}",
        f"sudo install -Dm644 {shlex.quote(rules_path())} /etc/udev/rules.d/{RULES_FILE}",
    ]
    if not writable:
        # before the reload below, which picks this rule up too
        rule = f'KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="{GROUP}", MODE="0660", OPTIONS+="static_node=uinput"'
        lines += [
            f"# creating devices needs write access to {UINPUT}, which you do not have. this rule gives it to the",
            f"# {GROUP} group, so anyone in that group can then type and click as you. to use your distro's input",
            f'# group instead, write GROUP="input" in the rule and run: sudo usermod -aG input {user}',
            f"echo {shlex.quote(rule)} | sudo tee /etc/udev/rules.d/72-simtouch-uinput.rules",
        ]
    lines.append("sudo udevadm control --reload")
    if not writable:
        # apply the rule to the node that is already there
        lines += ["sudo modprobe uinput", "sudo udevadm trigger --settle /sys/class/misc/uinput"]
    lines += [
        f"# then log in again to pick up the {GROUP} group, or start a shell that has it: sg {GROUP}",
        "# the group lets a test compositor open the isolated devices",
    ]
    if writable:
        lines.append(f"# {UINPUT} is already writable by you, which is what creating devices needs")
    return "\n".join(lines) + "\n"
