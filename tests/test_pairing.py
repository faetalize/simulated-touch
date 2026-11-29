import pytest
from fake_udev import libinput_group, rule_dirs, udev, uinput  # noqa: F401

from simtouch import PairingError, Pen, Recorder, TouchScreen, cli


def test_an_unpaired_pen_without_libinputs_groups_is_refused(uinput, udev):
    # without the groups, libinput pairs the pen with whichever touchscreen it saw first
    uinput.on_create = staticmethod(lambda made: udev.publish(made, group=None))
    with pytest.raises(PairingError, match="libinput's udev rules are missing.*libinput-bin"):
        Pen()
    assert [(made.closed, made.events) for made in uinput.created] == [(True, []), (True, [])]


def test_a_paired_pen_without_libinputs_groups_is_refused(uinput, udev):
    uinput.on_create = staticmethod(lambda made: udev.publish(made, group=None))
    with TouchScreen() as screen:
        with pytest.raises(PairingError, match="LIBINPUT_DEVICE_GROUP for the pen"):
            Pen(paired_with=screen)
        # only the pen goes
        assert [made.closed for made in uinput.created] == [False, True]


@pytest.mark.parametrize("paired", [False, True])
def test_matching_groups_are_accepted_at_once(uinput, udev, paired):
    with TouchScreen() as screen, Pen(paired_with=screen if paired else None) as pen:
        pen.hover(0, 0)
    assert udev.clock.sleeps == []


@pytest.mark.parametrize("missing", ["the pen", "its stand-in"])
def test_each_device_needs_a_group(uinput, udev, missing):
    def publish(made):
        without = ("stand-in" in made.name) == (missing == "its stand-in")
        udev.publish(made, **({"group": None} if without else {}))

    uinput.on_create = staticmethod(publish)
    with pytest.raises(PairingError, match=f"no LIBINPUT_DEVICE_GROUP for {missing}"):
        Pen()


def test_an_unpaired_pen_grouped_apart_from_its_stand_in(uinput, udev):
    def publish(made):
        udev.publish(made, group=libinput_group(made.phys) + ("/other" if "stand-in" in made.name else ""))

    uinput.on_create = staticmethod(publish)
    with pytest.raises(PairingError, match="its stand-in in "):
        Pen()


def test_a_paired_pen_grouped_apart_from_its_screen(uinput, udev):
    def publish(made):
        udev.publish(made, group=libinput_group(made.phys) + ("/other" if made.name.startswith("simtouch pen") else ""))

    uinput.on_create = staticmethod(publish)
    with TouchScreen() as screen:
        with pytest.raises(PairingError, match="the screen in "):
            Pen(paired_with=screen)


@pytest.mark.parametrize("paired", [False, True])
def test_a_group_that_lumps_devices_together(uinput, udev, paired):
    # as if the helper cut the phys short, which would put every screen in the pen's group
    uinput.on_create = staticmethod(
        lambda made: udev.publish(made, group=libinput_group(made.phys.rsplit("/", 1)[0]))
    )
    with TouchScreen() as screen:
        with pytest.raises(PairingError, match="other screens could share it"):
            Pen(paired_with=screen if paired else None)


def test_the_check_waits_for_udev(uinput, udev):
    def publish(made):
        # a record left by an earlier device with the same number, until udev catches up
        udev.publish(made, group="3/1234/5678:simtouch/visible/earlier")
        udev.later.append((udev.clock.time + 0.2, lambda: udev.publish(made)))

    uinput.on_create = staticmethod(publish)
    with Pen():
        pass
    assert udev.clock.time == pytest.approx(100.2, abs=0.05)


def test_udev_never_finishing(uinput, udev):
    uinput.on_create = staticmethod(lambda made: None)
    with pytest.raises(PairingError, match="did not finish setting up the pen"):
        Pen()
    assert all(made.closed for made in uinput.created)


def test_recording_devices_are_not_looked_up(udev):
    with TouchScreen(opener=Recorder) as screen, Pen(opener=Recorder), Pen(paired_with=screen, opener=Recorder):
        pass
    assert udev.clock.sleeps == []


def test_command_line_reports_missing_groups(uinput, udev, capsys):
    uinput.on_create = staticmethod(lambda made: udev.publish(made, group=None))
    assert cli.main(["pen-stroke", "--delay", "0"]) == 1
    assert "80-libinput-device-groups.rules" in capsys.readouterr().err
