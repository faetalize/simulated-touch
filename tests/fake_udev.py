"""stand-ins for sysfs, the udev database and evdev.UInput."""

import fcntl

import evdev
import pytest
from conftest import FakeClock

from simtouch import SEAT, Recorder, device, isolation
from simtouch import udev as udev_records


class FakeUdev:
    """sysfs and the udev database, with a clock that udev works against.

    it starts with one input device, for tests of the records alone.
    """

    def __init__(self, monkeypatch, tmp_path):
        self.sysfs = tmp_path / "sys"
        self.data = tmp_path / "data"
        self.data.mkdir()
        self.device = self.add(42, node=9)

        self.clock = FakeClock()
        self.later = []
        sleep = self.clock.sleep

        def advance(seconds):
            sleep(seconds)
            for item in [item for item in self.later if item[0] <= self.clock.time]:
                self.later.remove(item)
                item[1]()

        monkeypatch.setattr(udev_records.time, "monotonic", self.clock.now)
        monkeypatch.setattr(udev_records.time, "sleep", advance)
        monkeypatch.setattr(udev_records, "UDEV_DATA", str(self.data))
        monkeypatch.setattr(device, "SYSFS_INPUT", str(self.sysfs))
        monkeypatch.setattr(fcntl, "ioctl", lambda fd, request, buffer: f"input{fd}".encode().ljust(len(buffer), b"\0"))

    def add(self, number, node=None):
        node = number if node is None else node
        directory = self.sysfs / f"input{number}"
        (directory / f"event{node}").mkdir(parents=True)
        (directory / f"event{node}" / "dev").write_text(f"13:{64 + node}\n")
        return directory

    def record(self, key, seat=None, group=None, finished=True):
        lines = ["I:123", "G:seat"]
        if finished:
            lines.append("E:ID_INPUT=1")
        if seat is not None:
            lines.append(f"E:ID_SEAT={seat}")
        if group is not None:
            lines.append(f"E:LIBINPUT_DEVICE_GROUP={group}")
        (self.data / key).write_text("\n".join(lines) + "\n")

    def records(self, seat, node_seat=...):
        """both records of the first device."""
        self.record("+input:input42", seat)
        self.record("c13:73", seat if node_seat is ... else node_seat)

    def publish(self, made, **overrides):
        """what udev records for a new device, with the seat and libinput rules installed."""
        seat = overrides.get("seat", SEAT if made.name.endswith("(isolated)") else None)
        group = overrides.get("group", libinput_group(made.phys))
        self.record(f"+input:input{made.fd}", seat)
        # libinput's rule only describes event nodes
        self.record(f"c13:{64 + made.fd}", seat, group)


def libinput_group(phys):
    return f"3/1234/5678:{phys}"


@pytest.fixture
def udev(monkeypatch, tmp_path):
    return FakeUdev(monkeypatch, tmp_path)


@pytest.fixture
def rule_dirs(monkeypatch, tmp_path):
    """empty stand-ins for udev's rule directories, highest priority first."""
    dirs = [tmp_path / name for name in ("etc", "run", "usr-lib", "lib")]
    for directory in dirs:
        directory.mkdir()
    monkeypatch.setattr(isolation, "RULE_DIRS", tuple(str(d) for d in dirs))
    return dirs


@pytest.fixture
def uinput(monkeypatch, udev, rule_dirs):
    """the real opener, with a fake in place of evdev.UInput."""

    class FakeUInput(Recorder):
        created = []
        # called with each new device, to play udev's part
        on_create = staticmethod(udev.publish)

        def __init__(self, capabilities, *, name, phys, **kwargs):
            super().__init__()
            self.name, self.phys = name, phys
            self.fd = 100 + len(self.created)
            self.created.append(self)
            udev.add(self.fd)
            self.on_create(self)

    monkeypatch.setattr(evdev, "UInput", FakeUInput)
    return FakeUInput
