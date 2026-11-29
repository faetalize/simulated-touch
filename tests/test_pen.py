import pytest
from conftest import ab, key
from evdev import ecodes as e

from simtouch import Pen, Recorder, TouchScreen


@pytest.fixture
def pen():
    pen = Pen(opener=Recorder)
    yield pen
    pen.close()


def motion(x, y, tilt=(0, 0)):
    return [ab("X", x), ab("Y", y), ab("TILT_X", tilt[0]), ab("TILT_Y", tilt[1])]


def entering(tool, x, y, tilt=(0, 0)):
    return [key(tool, 1), *motion(x, y, tilt), ab("PRESSURE", 0), ab("DISTANCE", 20)]


def leaving(tool):
    return [ab("DISTANCE", 0), key(tool, 0)]


LIFT = [ab("PRESSURE", 0), key("BTN_TOUCH", 0), ab("DISTANCE", 20)]


def press(pressure):
    return [ab("DISTANCE", 0), ab("PRESSURE", pressure), key("BTN_TOUCH", 1)]


def test_hover_press_move_lift_leave(pen):
    pen.hover(0, 0)
    pen.hover(0.5, 0.25)
    pen.press(0.5)
    pen.move(1, 1)
    pen.move(1, 0, pressure=1, tilt=(30, -15))
    pen.lift()
    pen.leave()

    assert pen.writer.frames() == [
        entering("BTN_TOOL_PEN", 0, 0),
        [*motion(16384, 8192), ab("DISTANCE", 21)],
        press(2048),
        [*motion(32767, 32767), ab("PRESSURE", 2048)],
        [*motion(32767, 0, (30, -15)), ab("PRESSURE", 4095)],
        LIFT,
        leaving("BTN_TOOL_PEN"),
    ]


def test_every_report_of_a_still_pen_changes_something(pen):
    for _ in range(4):
        pen.hover(0.5, 0.5)

    # the kernel would drop a report that repeats the previous values
    assert [frame[-1] for frame in pen.writer.frames()] == [ab("DISTANCE", d) for d in (20, 21, 20, 21)]


def test_flipping_to_the_eraser_leaves_range_in_its_own_report(pen):
    pen.hover(0, 0)
    pen.hover(1, 1, eraser=True)
    assert pen.is_eraser
    pen.press(0.5)
    pen.lift()
    pen.hover(0, 0)

    assert pen.writer.frames() == [
        entering("BTN_TOOL_PEN", 0, 0),
        leaving("BTN_TOOL_PEN"),
        entering("BTN_TOOL_RUBBER", 32767, 32767),
        press(2048),
        LIFT,
        leaving("BTN_TOOL_RUBBER"),
        entering("BTN_TOOL_PEN", 0, 0),
    ]


def test_buttons(pen):
    pen.hover(0, 0)
    pen.writer.clear()
    pen.button(1, True)
    pen.button(1, True)
    pen.button(2, True)
    pen.button(1, False)

    assert pen.writer.frames() == [
        [key("BTN_STYLUS", 1)],
        [key("BTN_STYLUS2", 1)],
        [key("BTN_STYLUS", 0)],
    ]
    pen.writer.clear()
    pen.leave()
    # a button still held is released on the way out
    assert pen.writer.frames() == [[key("BTN_STYLUS2", 0), *leaving("BTN_TOOL_PEN")]]


def test_leave_and_close_lift_first():
    with Pen(opener=Recorder) as pen:
        pen.hover(0, 0)
        pen.press(1)
        pen.writer.clear()

    assert pen.writer.frames() == [LIFT, leaving("BTN_TOOL_PEN")]
    assert pen.writer.closed
    assert pen.stand_in.writer.closed
    assert pen.stand_in.writer.events == []


def test_lightest_press_still_has_pressure(pen):
    pen.hover(0, 0)
    pen.press(0.0000001)
    assert ab("PRESSURE", 1) in pen.writer.frames()[-1]


@pytest.mark.parametrize("pressure", [0, -1, 1.5])
def test_pressure_out_of_range(pen, pressure):
    pen.hover(0, 0)
    pen.writer.clear()
    with pytest.raises(ValueError):
        pen.press(pressure)
    assert not pen.in_contact
    assert pen.writer.events == []


def test_calls_out_of_order(pen):
    for call in (lambda: pen.press(1), lambda: pen.move(0, 0), pen.lift, pen.leave, lambda: pen.button(1, True)):
        with pytest.raises(RuntimeError):
            call()
    pen.hover(0, 0)
    with pytest.raises(RuntimeError):
        pen.move(0, 0)
    pen.press(1)
    with pytest.raises(RuntimeError):
        pen.press(1)
    with pytest.raises(RuntimeError):
        pen.hover(0, 0, eraser=True)
    with pytest.raises(ValueError):
        pen.button(3, True)


def test_device_is_a_direct_tablet_with_a_size(pen):
    spec = pen.writer.spec
    assert spec.input_props == (e.INPUT_PROP_DIRECT,)
    assert set(spec.capabilities[e.EV_KEY]) == {
        e.BTN_TOOL_PEN, e.BTN_TOOL_RUBBER, e.BTN_TOUCH, e.BTN_STYLUS, e.BTN_STYLUS2
    }
    axes = dict(spec.capabilities[e.EV_ABS])
    assert set(axes) == {e.ABS_X, e.ABS_Y, e.ABS_PRESSURE, e.ABS_DISTANCE, e.ABS_TILT_X, e.ABS_TILT_Y}
    assert axes[e.ABS_X].resolution and axes[e.ABS_Y].resolution


def libinput_group(spec):
    # every device has the same ids, so phys is all that separates libinput's groups
    return spec.phys


@pytest.mark.parametrize("identity", ["visible", "isolated"])
def test_identity_is_in_the_name_and_phys(identity):
    with TouchScreen(identity=identity, opener=Recorder) as screen, Pen(identity=identity, opener=Recorder) as pen:
        for device in (screen, pen, pen.stand_in):
            assert device.name.startswith("simtouch ")
            assert device.name.endswith(f"({identity})")
            assert device.spec.phys.startswith(f"simtouch/{identity}/")
            assert "." not in device.spec.phys and "/input" not in device.spec.phys


def test_unpaired_pen_groups_with_its_stand_in_only():
    with TouchScreen(opener=Recorder) as screen, TouchScreen(opener=Recorder) as other:
        with Pen(opener=Recorder) as pen:
            assert libinput_group(pen.spec) == libinput_group(pen.stand_in.spec)
            assert len({libinput_group(d.spec) for d in (screen, other, pen)}) == 3
            assert pen.stand_in.spec.capabilities[e.EV_KEY] == [e.BTN_TOUCH]


def test_paired_pen_joins_its_screens_group():
    with TouchScreen(identity="isolated", opener=Recorder) as screen:
        with Pen(paired_with=screen, opener=Recorder) as pen:
            assert libinput_group(pen.spec) == libinput_group(screen.spec)
            assert pen.stand_in is None
            assert pen.name == "simtouch pen (isolated)"


def test_paired_pen_cannot_change_identity_or_use_a_closed_screen():
    with TouchScreen(opener=Recorder) as screen:
        with pytest.raises(ValueError, match="identity"):
            Pen(identity="isolated", paired_with=screen, opener=Recorder)
    with pytest.raises(RuntimeError, match="closed"):
        Pen(paired_with=screen, opener=Recorder)


def test_stand_in_is_closed_if_the_pen_cannot_be_created():
    opened = []

    def opener(spec):
        if opened:
            raise PermissionError
        opened.append(Recorder(spec))
        return opened[0]

    with pytest.raises(PermissionError):
        Pen(opener=opener)
    assert opened[0].closed


def test_unknown_identity():
    with pytest.raises(ValueError, match="identity"):
        TouchScreen(identity="hidden", opener=Recorder)


def test_name_too_long_for_uinput():
    with pytest.raises(ValueError, match="too long"):
        TouchScreen(name="x" * 80, opener=Recorder)
