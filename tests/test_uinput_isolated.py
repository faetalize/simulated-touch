"""real isolated devices, with the udev rule installed as `simtouch isolation` describes.

like test_uinput.py, only for a machine without a desktop.
"""

import grp
import os
import stat
import subprocess

import pytest
from conftest import UINPUT_ENABLED
from libinput_tools import DebugEvents, pause, settle

from simtouch import SEAT, Pen, TouchScreen, cli, isolation

pytestmark = [
    pytest.mark.uinput,
    pytest.mark.isolation,
    pytest.mark.skipif(not UINPUT_ENABLED, reason="set SIMTOUCH_UINPUT_TESTS=1 to create real devices"),
]


@pytest.fixture(autouse=True)
def rule():
    assert isolation.rule_installed(), "these tests need the rule from `simtouch isolation`"


def udev_properties(node):
    command = ["udevadm", "info", "--query=property", f"--name={node}"]
    output = subprocess.run(command, check=True, capture_output=True, text=True).stdout
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def test_isolated_devices_are_on_their_own_seat():
    with TouchScreen(identity="isolated") as screen, Pen(identity="isolated") as pen:
        with Pen(paired_with=screen) as paired:
            # no settling first: a device is on its seat by the time it is returned
            devices = (screen, pen, pen.stand_in, paired)
            for device in devices:
                assert udev_properties(device.devnode)["ID_SEAT"] == SEAT, device.name
                node = os.stat(device.devnode)
                assert grp.getgrgid(node.st_gid).gr_name == "simtouch", device.name
                assert stat.S_IMODE(node.st_mode) == 0o660, device.name


def test_only_the_isolated_seat_sees_isolated_devices():
    with TouchScreen(identity="isolated") as screen, Pen(identity="isolated") as pen:
        # shows that seat0 is being watched
        with TouchScreen(name="control") as control:
            settle()
            isolated = [screen.name, pen.name, pen.stand_in.name]
            with DebugEvents(seat="seat0", expect=[control.name]) as desktop:
                with DebugEvents(seat=SEAT, expect=isolated) as test_seat:
                    for target in (control, screen):
                        finger = target.finger()
                        finger.down(0.5, 0.5)
                        pause()
                        finger.up()
                    pen.hover(0.5, 0.5)
                    pen.press(0.5)
                    pause()
                    pen.lift()
                    pen.leave()

    assert not any("(isolated)" in line for line in desktop.added()), desktop.output
    assert not any("(visible)" in line for line in test_seat.added()), test_seat.output
    # the control's tap is all that seat0 receives
    assert desktop.names("TOUCH_DOWN") == ["TOUCH_DOWN"]
    assert desktop.names("TABLET_TOOL") == []
    assert test_seat.names("TOUCH_DOWN") == ["TOUCH_DOWN"]
    assert "TABLET_TOOL_PROXIMITY" in test_seat.names("TABLET_TOOL")
    assert "TABLET_TOOL_TIP" in test_seat.names("TABLET_TOOL")


@pytest.mark.parametrize("command", [["tap"], ["pen-stroke"], ["palm-rest"], ["palm-rest", "--paired"]])
def test_command_line_gestures_run_isolated(command):
    assert cli.main([*command, "--isolated", "--delay", "0"]) == 0
