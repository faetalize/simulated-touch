import fcntl
from types import SimpleNamespace

from simtouch import Recorder, TouchScreen, device


def test_devnode_is_this_devices_node_not_a_namesakes(monkeypatch, tmp_path):
    # when python-evdev cannot open the new node, it searches by name and can settle on another device
    class Namesake(Recorder):
        fd = 7
        device = SimpleNamespace(path="/dev/input/event3")

    (tmp_path / "input42" / "event9").mkdir(parents=True)
    monkeypatch.setattr(fcntl, "ioctl", lambda fd, request, buffer: b"input42".ljust(len(buffer), b"\0"))
    monkeypatch.setattr(device, "SYSFS_INPUT", str(tmp_path), raising=False)

    with TouchScreen(opener=Namesake) as screen:
        assert screen.devnode == "/dev/input/event9"
