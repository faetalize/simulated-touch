import time

import pytest
from conftest import FakeClock, ab, key
from evdev import UInputError

from simtouch import Recorder, TouchScreen, cli, device, timing
from simtouch.gestures import GESTURES


@pytest.fixture
def devices(monkeypatch):
    """run the command line against recorders and a clock that does not wait."""
    opened = []
    clock = FakeClock()

    def opener(spec):
        opened.append(Recorder(spec))
        return opened[-1]

    monkeypatch.setattr(device, "open_uinput", opener)
    monkeypatch.setattr(timing, "MonotonicClock", lambda: clock)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    return opened


@pytest.mark.parametrize("name", GESTURES)
def test_every_gesture_runs_and_releases_everything(devices, name):
    assert cli.main([name]) == 0

    gesture = GESTURES[name]
    assert devices
    assert all(recorder.closed for recorder in devices)
    for recorder in devices:
        # nothing is left touching or in range when the gesture ends
        state = {}
        for etype, code, value in recorder.events:
            if etype == 1:
                state[code] = value
        assert not any(state.values())
    names = [recorder.spec.name for recorder in devices]
    assert ("simtouch touchscreen (visible)" in names) == gesture.touch
    assert ("simtouch pen (visible)" in names) == gesture.pen


def positions(recorder):
    return [value for etype, code, value in recorder.events if (etype, code) == ab("MT_POSITION_X", 0)[:2]]


@pytest.mark.parametrize(
    ("name", "first", "last", "reports"),
    [
        ("tap", [16000], [16000], 2),
        ("drag", [14000], [21000], 28),
        ("two-finger-pan", [16500, 17500], [20500, 21500], 31),
        ("pinch-in", [15939, 18061], [16717, 17283], 31),
        ("pinch-out", [16717, 17283], [15939, 18061], 31),
        ("pan-zoom", [16500, 17500], [19750, 22250], 60),
        ("zoom-pan", [16717, 17283], [19939, 22061], 60),
        ("zoom-dezoom", [16717, 17283], [16717, 17283], 60),
        ("zoom-dezoom-pan", [16717, 17283], [20717, 21283], 91),
    ],
)
def test_touch_gesture_coordinates(devices, name, first, last, reports):
    cli.main([name])
    xs = positions(devices[0])
    assert xs[: len(first)] == first
    assert xs[-len(last) :] == last
    assert len(devices[0].frames()) == reports


def test_drag_eases_in(devices):
    cli.main(["drag"])
    # first of 26 steps from x 14000 to 21000
    assert positions(devices[0])[1] == 14030


def test_pen_eraser_goes_from_tip_to_eraser(devices):
    cli.main(["pen-eraser"])
    pen = devices[-1]
    tools = [event for event in pen.events if event in (
        key("BTN_TOOL_PEN", 1), key("BTN_TOOL_PEN", 0),
        key("BTN_TOOL_RUBBER", 1), key("BTN_TOOL_RUBBER", 0), key("BTN_TOUCH", 1),
    )]
    assert tools == [
        key("BTN_TOOL_PEN", 1), key("BTN_TOOL_PEN", 0),
        key("BTN_TOOL_RUBBER", 1), key("BTN_TOUCH", 1), key("BTN_TOOL_RUBBER", 0),
    ]


def test_palm_rest_overlaps_a_palm_with_a_stroke(monkeypatch, devices):
    log = []

    class Logging(Recorder):
        def write(self, *event):
            log.append((self.spec.name.split()[1], event))
            super().write(*event)

    def opener(spec):
        devices.append(Logging(spec))
        return devices[-1]

    monkeypatch.setattr(device, "open_uinput", opener)
    cli.main(["palm-rest"])

    marks = [
        entry for entry in log
        if entry[1] in (key("BTN_TOUCH", 1), key("BTN_TOUCH", 0), key("BTN_TOOL_PEN", 1), key("BTN_TOOL_PEN", 0))
    ]
    assert marks == [
        ("touchscreen", key("BTN_TOUCH", 1)),
        ("pen", key("BTN_TOOL_PEN", 1)),
        ("pen", key("BTN_TOUCH", 1)),
        ("pen", key("BTN_TOUCH", 0)),
        ("pen", key("BTN_TOOL_PEN", 0)),
        ("touchscreen", key("BTN_TOUCH", 0)),
    ]
    assert ("touchscreen", ab("MT_TOUCH_MAJOR", 200)) in log


@pytest.mark.parametrize(("flags", "paired"), [([], False), (["--paired"], True)])
def test_palm_rest_pairing(devices, flags, paired):
    cli.main(["palm-rest", *flags])
    screen = devices[0].spec
    pen = next(r.spec for r in devices if r.spec.name == "simtouch pen (visible)")
    assert (pen.phys == screen.phys) == paired


def test_isolated_identity(devices):
    cli.main(["tap", "--isolated"])
    assert devices[0].spec.name == "simtouch touchscreen (isolated)"


@pytest.mark.parametrize(("flags", "waited"), [([], 2.0), (["--delay", "0"], 0.0), (["--delay", "5"], 5.0)])
def test_delay(devices, monkeypatch, flags, waited):
    slept = []
    sleep = time.sleep
    monkeypatch.setattr(time, "sleep", lambda s: (slept.append(s), sleep(s)))
    cli.main(["tap", *flags])
    assert slept[0] == pytest.approx(0.3 + waited)


@pytest.mark.parametrize("delay", ["-1", "nan", "inf", "soon"])
def test_bad_delay(delay):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["tap", "--delay", delay])


@pytest.mark.parametrize("installed", [True, False])
def test_notifies_only_with_notify_send(devices, monkeypatch, installed):
    ran = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/notify-send" if installed else None)
    monkeypatch.setattr(cli.subprocess, "run", lambda command, **kwargs: ran.append(command))
    cli.main(["tap"])
    assert ran == ([["notify-send", "Simulated touch", "tap finished"]] if installed else [])


@pytest.mark.parametrize("error", [PermissionError("denied"), UInputError("cannot be opened for writing")])
def test_no_access_to_uinput(monkeypatch, capsys, error):
    def opener(spec):
        raise error

    monkeypatch.setattr(device, "open_uinput", opener)
    assert cli.main(["tap"]) == 1
    assert "/dev/uinput must be writable" in capsys.readouterr().err


def test_pad_moves_its_fingers_in_single_reports():
    pytest.importorskip("tkinter")
    from simtouch.pad import ManualTouchApp

    with TouchScreen(slots=5, opener=Recorder) as screen:
        # the touch side of the pad, without opening its window
        app = object.__new__(ManualTouchApp)
        app.screen, app.fingers = screen, []
        for _ in range(2):
            app._touches_down([(0, 0), (1, 1)])
            app._touches_move([(0, 1), (1, 0)])
            app._touches_up()
        frames = screen.writer.frames()

    assert len(frames) == 6
    for down, move, up in (frames[:3], frames[3:]):
        assert [v for t, c, v in down if (t, c) == ab("MT_SLOT", 0)[:2]] == [0, 1]
        assert down[-1] == key("BTN_TOUCH", 1)
        assert [v for t, c, v in move if (t, c) == ab("MT_SLOT", 0)[:2]] == [0, 1]
        assert up[-1] == key("BTN_TOUCH", 0)


@pytest.mark.parametrize("name", [name for name, gesture in GESTURES.items() if gesture.pen])
def test_pen_gestures_never_go_silent_long_enough_to_be_dropped(monkeypatch, devices, name):
    reports = []
    clock = timing.MonotonicClock()

    class Timed(Recorder):
        def syn(self):
            super().syn()
            if self.spec.name == "simtouch pen (visible)":
                reports.append((clock.now(), self.frames()[-1]))

    def opener(spec):
        devices.append(Timed(spec))
        return devices[-1]

    monkeypatch.setattr(device, "open_uinput", opener)
    cli.main([name])

    # libinput drops a pen that is out of contact and silent for 50 ms,
    # until it has left once. stay well clear of that
    touching = False
    for (before, frame), (after, _) in zip(reports, reports[1:]):
        if key("BTN_TOOL_PEN", 0) in frame:
            break
        touching = key("BTN_TOUCH", 1) in frame or (touching and key("BTN_TOUCH", 0) not in frame)
        if not touching:
            assert after - before <= 0.03, f"silent for {after - before:.3f}s"
