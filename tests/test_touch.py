import pytest
from conftest import ab, key
from evdev import ecodes as e

from simtouch import Recorder, TouchScreen


@pytest.fixture
def screen():
    screen = TouchScreen(opener=Recorder)
    yield screen
    screen.close()


def contact(slot, tracking_id, x, y, major=40, width=40):
    events = [ab("MT_SLOT", slot)]
    if tracking_id is not None:
        events.append(ab("MT_TRACKING_ID", tracking_id))
    return events + [
        ab("MT_POSITION_X", x),
        ab("MT_POSITION_Y", y),
        ab("MT_TOUCH_MAJOR", major),
        ab("MT_WIDTH_MAJOR", width),
    ]


def lifted(slot):
    return [ab("MT_SLOT", slot), ab("MT_TRACKING_ID", -1)]


def legacy(x, y):
    return [ab("X", x), ab("Y", y)]


def test_down_move_up(screen):
    finger = screen.finger()
    finger.down(0, 1)
    finger.move(0.5, 0.25)
    finger.up()

    assert screen.writer.frames() == [
        [*contact(0, 0, 0, 32767), *legacy(0, 32767), key("BTN_TOUCH", 1)],
        [*contact(0, None, 16384, 8192), *legacy(16384, 8192)],
        [*lifted(0), key("BTN_TOUCH", 0)],
    ]


def test_fingers_in_one_frame_share_one_report(screen):
    first, second = screen.finger(), screen.finger()
    with screen.frame():
        first.down(0, 0)
        second.down(1, 1)
    with screen.frame():
        first.move(0, 1)
        second.move(1, 0)
    with screen.frame():
        first.up()
        second.up()

    assert screen.writer.frames() == [
        [*contact(0, 0, 0, 0), *contact(1, 1, 32767, 32767), *legacy(0, 0), key("BTN_TOUCH", 1)],
        [*contact(0, None, 0, 32767), *contact(1, None, 32767, 0), *legacy(0, 32767)],
        [*lifted(0), *lifted(1), key("BTN_TOUCH", 0)],
    ]
    assert [event for event in screen.writer.events if event[0] == e.EV_SYN] == [(e.EV_SYN, e.SYN_REPORT, 0)] * 3


def test_nested_frames_report_once_and_empty_frames_not_at_all(screen):
    finger = screen.finger()
    with screen.frame():
        with screen.frame():
            finger.down(0, 0)
        assert screen.writer.events == []
        finger.move(1, 1)
    with screen.frame():
        pass

    assert screen.writer.frames() == [
        [*contact(0, 0, 32767, 32767), *legacy(32767, 32767), key("BTN_TOUCH", 1)],
    ]


def test_slots_are_reused_with_new_tracking_ids(screen):
    first, second, third = screen.finger(), screen.finger(), screen.finger()
    first.down(0, 0)
    second.down(1, 1)
    first.up()
    third.down(0, 1)

    assert screen.writer.frames()[2:] == [
        # the single-touch axes move on to the oldest contact left, which is still touching
        [*lifted(0), *legacy(32767, 32767)],
        [*contact(0, 2, 0, 32767), *legacy(32767, 32767)],
    ]


def test_slot_lifted_in_a_frame_is_not_reused_in_it(screen):
    first, second = screen.finger(), screen.finger()
    first.down(0, 0)
    screen.writer.clear()
    with screen.frame():
        first.up()
        second.down(1, 1)

    # the screen stays touched, so BTN_TOUCH does not toggle
    assert screen.writer.frames() == [[*lifted(0), *contact(1, 1, 32767, 32767), *legacy(32767, 32767)]]


def test_move_then_up_in_one_frame_sends_the_last_position(screen):
    finger = screen.finger()
    finger.down(0, 0)
    screen.writer.clear()
    with screen.frame():
        finger.move(1, 1)
        finger.up()

    assert screen.writer.frames() == [
        [*contact(0, None, 32767, 32767), ab("MT_TRACKING_ID", -1), key("BTN_TOUCH", 0)],
    ]


def test_down_and_up_in_one_frame_is_refused(screen):
    finger = screen.finger()
    with pytest.raises(RuntimeError, match="same frame"):
        with screen.frame():
            finger.down(0, 0)
            finger.up()
    assert finger.is_down


def test_palm_size_is_per_finger_and_can_change(screen):
    palm = screen.finger(major=200, width=230)
    finger = screen.finger()
    palm.down(0, 0)
    finger.down(1, 1)
    palm.move(0, 0, major=120)

    assert screen.writer.frames() == [
        [*contact(0, 0, 0, 0, 200, 230), *legacy(0, 0), key("BTN_TOUCH", 1)],
        [*contact(1, 1, 32767, 32767), *legacy(0, 0)],
        [*contact(0, None, 0, 0, 120, 120), *legacy(0, 0)],
    ]


def test_tracking_ids_wrap_around_ids_still_in_use(screen):
    held = screen.finger()
    held.down(0, 0)
    screen._next_tracking_id = 65535
    first, second = screen.finger(), screen.finger()
    first.down(0, 0)
    second.down(0, 0)

    assert (held.tracking_id, first.tracking_id, second.tracking_id) == (0, 65535, 1)


def test_running_out_of_slots():
    with TouchScreen(slots=1, opener=Recorder) as screen:
        screen.finger().down(0, 0)
        with pytest.raises(RuntimeError, match="slots"):
            screen.finger().down(1, 1)


@pytest.mark.parametrize("bad", [(-0.1, 0), (0, 1.1), (float("nan"), 0)])
def test_positions_outside_the_screen_change_nothing(screen, bad):
    finger = screen.finger()
    with pytest.raises(ValueError):
        finger.down(*bad)
    assert not finger.is_down
    assert screen.writer.events == []


def test_calls_out_of_order(screen):
    finger = screen.finger()
    with pytest.raises(RuntimeError):
        finger.move(0, 0)
    with pytest.raises(RuntimeError):
        finger.up()
    finger.down(0, 0)
    with pytest.raises(RuntimeError):
        finger.down(0, 0)


def test_close_lifts_every_finger():
    with TouchScreen(opener=Recorder) as screen:
        screen.finger().down(0, 0)
        screen.finger().down(1, 1)
        screen.writer.clear()

    assert screen.writer.frames() == [[*lifted(0), *lifted(1), key("BTN_TOUCH", 0)]]
    assert screen.writer.closed
    with pytest.raises(RuntimeError, match="closed"):
        screen.finger().down(0, 0)


def test_device_is_a_direct_multitouch_screen(screen):
    spec = screen.writer.spec
    assert spec.input_props == (e.INPUT_PROP_DIRECT,)
    # BTN_TOOL_FINGER and friends would mark a touchpad
    assert spec.capabilities[e.EV_KEY] == [e.BTN_TOUCH]
    axes = dict(spec.capabilities[e.EV_ABS])
    assert axes[e.ABS_MT_SLOT].max == 9
    assert axes[e.ABS_MT_TOUCH_MAJOR].max == 255
