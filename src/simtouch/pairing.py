"""checking that libinput groups a pen the way it was asked to.

libinput pairs a pen with a touchscreen in its device group, and the group comes
from the LIBINPUT_DEVICE_GROUP property that libinput's own udev rules set.
without it every device is alone in its group, so a pen pairs with whichever
touchscreen came first, and an unpaired pen rejects touches like a paired one.
"""

from __future__ import annotations

from pathlib import Path

from . import udev

GROUP_PROPERTY = "LIBINPUT_DEVICE_GROUP"


class PairingError(RuntimeError):
    """libinput would not pair a pen the way it was asked to."""


def _record(device: Path) -> dict[str, str]:
    # libinput's rule describes event nodes
    node = next(device.glob("event*"), None)
    return {} if node is None else udev.node_properties(node)


def verify(pen: Path, partner: Path, phys: str, partner_name: str, timeout: float = 5.0) -> None:
    """wait until libinput's group joins a pen to its partner and to nothing else, or raise.

    pen and partner are sysfs directories. the partner is the pen's stand-in, or
    the screen it is paired with, and both were made with the same phys. a group
    that keeps all of that phys cannot take in a device made with another one,
    which keeps an unpaired pen apart from every other screen.
    """

    def probe() -> tuple[dict[str, str], dict[str, str]]:
        return _record(pen), _record(partner)

    def matches(records: tuple[dict[str, str], dict[str, str]]) -> bool:
        group, partner_group = (record.get(GROUP_PROPERTY) for record in records)
        return all(map(udev.is_set_up, records)) and group == partner_group and phys in (group or "")

    records = udev.poll(probe, matches, timeout)
    if matches(records):
        return

    names = ("the pen", partner_name)
    for name, record in zip(names, records):
        if not udev.is_set_up(record):
            raise PairingError(f"udev did not finish setting up {name} within {timeout:g} s")
    for name, record in zip(names, records):
        if GROUP_PROPERTY not in record:
            raise PairingError(
                f"udev set no {GROUP_PROPERTY} for {name}, so libinput cannot tell which touchscreen the pen "
                "belongs to. libinput's udev rules are missing (80-libinput-device-groups.rules): install the "
                "libinput package, libinput-bin on Debian and Ubuntu, then run: sudo udevadm control --reload"
            )
    group, partner_group = (record[GROUP_PROPERTY] for record in records)
    if group != partner_group:
        raise PairingError(f"libinput puts the pen in group {group!r} and {partner_name} in {partner_group!r}")
    raise PairingError(
        f"libinput's group {group!r} leaves out part of the phys {phys!r}, so other screens could share it"
    )
