"""real devices, checked through libinput.

these create input devices that drive any running desktop, so they only run with
SIMTOUCH_UINPUT_TESTS=1, on a machine without one. they expect the isolation
rule to be absent; test_uinput_isolated.py covers it installed.
"""

import re
import subprocess
import time
from pathlib import Path

import pytest
from conftest import UINPUT_ENABLED
from libinput_tools import DebugEvents, KernelInputEvents, pause, settle

from simtouch import IsolationError, PairingError, Pen, Timeline, TouchScreen, cli, isolation, path
from simtouch.gestures import GESTURES

pytestmark = [
    pytest.mark.uinput,
    pytest.mark.skipif(not UINPUT_ENABLED, reason="set SIMTOUCH_UINPUT_TESTS=1 to create real devices"),
]

def list_devices():
    output = subprocess.run(["libinput", "list-devices"], check=True, capture_output=True, text=True).stdout
    devices = {}
    for block in output.split("\n\n"):
        fields = dict(
            (name.strip(), value.strip())
            for name, _, value in (line.partition(":") for line in block.splitlines())
        )
        if "Kernel" in fields:
            devices[fields["Kernel"]] = fields
    return devices


def tablet_summary(events):
    """proximity and tip changes, such as ("pen", "proximity-in") or ("tip", "down")."""
    summary = []
    for name, rest in events:
        if name == "TABLET_TOOL_PROXIMITY":
            match = re.search(r"\b(pen|eraser)\b.*?(proximity-in|proximity-out)", rest)
            assert match, rest
            summary.append((match[1], match[2]))
        elif name == "TABLET_TOOL_TIP":
            summary.append(("tip", rest.split()[-1]))
    return summary


def keep_hovering(pen, x, y, seconds, **kwargs):
    timeline = Timeline()
    timeline.follow(0, path([(x, y), (x, y)], seconds), lambda point: pen.hover(*point, **kwargs))
    timeline.run()


def test_libinput_classifies_the_devices():
    with TouchScreen() as screen, Pen() as pen:
        settle()
        devices = list_devices()
        touch, tablet, stand_in = (devices[d.devnode] for d in (screen, pen, pen.stand_in))

    assert touch["Capabilities"].split() == ["touch"]
    assert tablet["Capabilities"].split() == ["tablet"]
    assert stand_in["Capabilities"].split() == ["touch"]
    assert tablet["Group"] == stand_in["Group"]
    assert tablet["Group"] != touch["Group"]


def test_paired_pen_shares_the_screens_group():
    with TouchScreen() as screen, Pen(paired_with=screen) as pen:
        settle()
        devices = list_devices()
        assert devices[pen.devnode]["Group"] == devices[screen.devnode]["Group"]


def udev_group(device):
    command = ["udevadm", "info", "--query=property", f"--name={device.devnode}"]
    output = subprocess.run(command, check=True, capture_output=True, text=True).stdout
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)["LIBINPUT_DEVICE_GROUP"]


def test_pens_are_grouped_by_the_time_they_are_returned():
    with TouchScreen() as screen, Pen() as unpaired, Pen(paired_with=screen) as paired:
        # no settling first
        assert udev_group(unpaired) == udev_group(unpaired.stand_in)
        assert udev_group(unpaired) != udev_group(screen)
        assert udev_group(paired) == udev_group(screen)


@pytest.fixture
def without_libinputs_group_rules():
    """mask the libinput rule that groups devices, as on a system that lacks it."""
    name = "80-libinput-device-groups.rules"
    assert any(Path(directory, name).exists() for directory in ("/usr/lib/udev/rules.d", "/lib/udev/rules.d"))
    mask = Path("/etc/udev/rules.d", name)
    assert not mask.exists() and not mask.is_symlink()

    def reload():
        subprocess.run(["udevadm", "control", "--reload"], check=True)
        settle()

    mask.symlink_to("/dev/null")
    try:
        reload()
        yield
    finally:
        mask.unlink()
        reload()


def test_pens_are_refused_without_libinputs_group_rules(without_libinputs_group_rules):
    with TouchScreen() as screen:
        for kwargs in ({}, {"paired_with": screen}):
            with pytest.raises(PairingError, match="no LIBINPUT_DEVICE_GROUP"):
                Pen(**kwargs)
        settle()
        # the screen stays, and nothing is left of either pen
        names = re.findall(r'N: Name="(simtouch [^"]*)"', Path("/proc/bus/input/devices").read_text())
        assert names == [screen.name]


def test_tap():
    with TouchScreen() as screen:
        settle()
        with DebugEvents(screen.devnode) as log:
            finger = screen.finger()
            finger.down(0.25, 0.75)
            pause()
            finger.up()

    assert log.names("TOUCH") == ["TOUCH_DOWN", "TOUCH_FRAME", "TOUCH_UP", "TOUCH_FRAME"]
    assert re.search(r"25\.0\d/\s*75\.0\d", log.events("TOUCH_DOWN")[0][1])


def test_two_fingers_arrive_in_one_frame():
    with TouchScreen() as screen:
        settle()
        with DebugEvents(screen.devnode) as log:
            first, second = screen.finger(), screen.finger()
            with screen.frame():
                first.down(0.4, 0.4)
                second.down(0.6, 0.6)
            pause()
            with screen.frame():
                first.up()
                second.up()

    assert log.names("TOUCH") == [
        "TOUCH_DOWN", "TOUCH_DOWN", "TOUCH_FRAME",
        "TOUCH_UP", "TOUCH_UP", "TOUCH_FRAME",
    ]


def test_pen_stroke():
    with Pen() as pen:
        settle()
        with DebugEvents(pen.devnode) as log:
            keep_hovering(pen, 0.4, 0.5, 0.2)
            pen.press(0.5)
            pause()
            pen.move(0.6, 0.5, pressure=0.8)
            pause()
            pen.lift()
            keep_hovering(pen, 0.6, 0.5, 0.2)
            pen.leave()

    assert tablet_summary(log.events("TABLET_TOOL")) == [
        ("pen", "proximity-in"), ("tip", "down"), ("tip", "up"), ("pen", "proximity-out"),
    ]


def test_flip_to_the_eraser():
    with Pen() as pen:
        settle()
        with DebugEvents(pen.devnode) as log:
            keep_hovering(pen, 0.4, 0.5, 0.2)
            keep_hovering(pen, 0.4, 0.5, 0.2, eraser=True)
            pen.press(0.5)
            pause()
            pen.lift()
            pen.leave()

    assert tablet_summary(log.events("TABLET_TOOL")) == [
        ("pen", "proximity-in"), ("pen", "proximity-out"),
        ("eraser", "proximity-in"), ("tip", "down"), ("tip", "up"), ("eraser", "proximity-out"),
    ]


def test_pen_held_still_stays_in_range():
    # the first time in range is the one libinput watches for silence
    with Pen() as pen:
        settle()
        with DebugEvents(pen.devnode) as log:
            keep_hovering(pen, 0.5, 0.5, 0.5)
            before_leave = tablet_summary(log.events("TABLET_TOOL"))
            pen.leave()

    assert before_leave == [("pen", "proximity-in")]
    assert tablet_summary(log.events("TABLET_TOOL")) == [("pen", "proximity-in"), ("pen", "proximity-out")]


def test_libinput_drops_a_silent_pen():
    """why a still pen has to keep reporting."""
    with Pen() as pen:
        settle()
        with DebugEvents(pen.devnode) as log:
            pen.hover(0.5, 0.5)
            pause()
            summary = tablet_summary(log.events("TABLET_TOOL"))

    assert summary == [("pen", "proximity-in"), ("pen", "proximity-out")]


@pytest.mark.parametrize("pen_first", [False, True], ids=["screen-first", "pen-first"])
def test_unpaired_touches_arrive_while_the_pen_is_in_range(pen_first):
    if pen_first:
        pen = Pen()
        screen = TouchScreen()
    else:
        screen = TouchScreen()
        pen = Pen()
    with screen, pen:
        settle()
        nodes = [screen.devnode, pen.devnode, pen.stand_in.devnode]
        with DebugEvents(*(nodes[1:] + nodes[:1] if pen_first else nodes)) as log:
            resting = screen.finger(major=200)
            resting.down(0.7, 0.7)
            pause()
            keep_hovering(pen, 0.5, 0.5, 0.2)
            pen.press(0.5)
            tapping = screen.finger()
            tapping.down(0.2, 0.2)
            pause()
            tapping.move(0.3, 0.2)
            pause()
            tapping.up()
            pause()
            during = log.names("TOUCH", screen.devnode)
            pen.lift()
            pen.leave()
            pause()
            resting.up()

    assert [n for n in during if n != "TOUCH_FRAME"] == ["TOUCH_DOWN", "TOUCH_DOWN", "TOUCH_MOTION", "TOUCH_UP"]
    assert log.names("TOUCH_CANCEL") == []
    assert ("tip", "down") in tablet_summary(log.events("TABLET_TOOL", pen.devnode))


def test_paired_pen_makes_libinput_reject_touches():
    with TouchScreen() as screen, Pen(paired_with=screen) as pen:
        settle()
        with DebugEvents(screen.devnode, pen.devnode) as log:
            resting = screen.finger(major=200)
            resting.down(0.7, 0.7)
            pause()
            keep_hovering(pen, 0.5, 0.5, 0.4)
            # the resting contact ends as soon as the pen is in range
            ended = [n for n in log.names("TOUCH") if n in ("TOUCH_UP", "TOUCH_CANCEL")]
            tapping = screen.finger()
            tapping.down(0.2, 0.2)
            keep_hovering(pen, 0.5, 0.5, 0.2)
            tapping.up()
            pause()
            pen.leave()
            pause()
            resting.up()

    assert len(ended) == 1
    assert log.names("TOUCH_DOWN") == ["TOUCH_DOWN"]
    assert ("pen", "proximity-in") in tablet_summary(log.events("TABLET_TOOL"))


@pytest.mark.parametrize("name", GESTURES)
def test_command_line_gestures_on_real_devices(name):
    assert cli.main([name, "--delay", "0"]) == 0


def test_isolated_devices_are_refused_without_the_rule(capsys):
    assert not isolation.rule_installed(), "these tests need the rule to be absent"
    settle()
    with KernelInputEvents() as kernel:
        for make in (TouchScreen, Pen):
            with pytest.raises(IsolationError, match="simtouch isolation"):
                make(identity="isolated")
        assert cli.main(["palm-rest", "--isolated", "--delay", "0"]) == 1
        time.sleep(0.5)
        refused = kernel.seen()
        # shows the monitor would have caught a device
        with TouchScreen():
            settle()
        created = kernel.seen()

    assert refused == []
    assert created
    assert "simtouch isolation" in capsys.readouterr().err


def test_a_device_udev_leaves_on_seat0_is_closed(monkeypatch):
    assert not isolation.rule_installed(), "these tests need the rule to be absent"
    # get past the first check, as with a rule that udevd has not loaded
    monkeypatch.setattr(isolation, "rule_installed", lambda: True)

    with pytest.raises(IsolationError, match="on seat0"):
        TouchScreen(identity="isolated")

    settle()
    assert "simtouch" not in Path("/proc/bus/input/devices").read_text()
