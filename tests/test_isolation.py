import fcntl
import fnmatch
import os
import re
import shutil
import subprocess
from pathlib import Path

import evdev
import pytest
from conftest import FakeClock

from simtouch import IsolationError, Pen, Recorder, TouchScreen, cli, device, isolation

REPOSITORY = Path(__file__).parent.parent
RULE_FILE = REPOSITORY / "isolation" / "72-simtouch.rules"
RULE = next(line for line in RULE_FILE.read_text().splitlines() if line.startswith("SUBSYSTEM"))


@pytest.fixture
def rule_dirs(monkeypatch, tmp_path):
    """empty stand-ins for udev's rule directories, highest priority first."""
    dirs = [tmp_path / name for name in ("etc", "run", "usr-lib", "lib")]
    for directory in dirs:
        directory.mkdir()
    monkeypatch.setattr(isolation, "RULE_DIRS", tuple(str(d) for d in dirs))
    return dirs


@pytest.mark.parametrize("directory", range(4))
@pytest.mark.parametrize("name", ["72-simtouch.rules", "70-everything-local.rules"])
def test_rule_is_found_in_every_directory_under_any_name(rule_dirs, directory, name):
    assert not isolation.rule_installed()
    (rule_dirs[directory] / name).write_text(f"# something else\n{RULE}\n")
    assert isolation.rule_installed()


@pytest.mark.parametrize(
    "text",
    [
        "",
        f"# {RULE}\n",
        RULE.replace("seat-simtouch", "seat0"),
        RULE.replace("(isolated)", "(visible)"),
        RULE.replace('ENV{ID_SEAT}="', 'ENV{ID_SEAT}=="'),
    ],
    ids=["empty", "commented-out", "other-seat", "other-devices", "only-compares-the-seat"],
)
def test_other_rules_do_not_count(rule_dirs, text):
    (rule_dirs[0] / "72-simtouch.rules").write_text(text)
    assert not isolation.rule_installed()


def test_rule_split_over_lines(rule_dirs):
    (rule_dirs[0] / "72-simtouch.rules").write_text(RULE.replace(", ENV", ", \\\nENV"))
    assert isolation.rule_installed()


@pytest.mark.parametrize("mask", ["empty", "devnull"])
def test_a_masked_rule_is_not_installed(rule_dirs, mask):
    (rule_dirs[2] / "72-simtouch.rules").write_text(RULE)
    if mask == "empty":
        (rule_dirs[0] / "72-simtouch.rules").write_text("")
    else:
        (rule_dirs[0] / "72-simtouch.rules").symlink_to("/dev/null")
    assert not isolation.rule_installed()


def test_shipped_rule_matches_exactly_the_isolated_devices(rule_dirs):
    pattern = re.search(r'ATTRS\{name\}=="([^"]*)"', RULE)[1]

    def names(identity):
        with TouchScreen(identity=identity, opener=Recorder) as screen:
            with Pen(identity=identity, opener=Recorder) as pen, Pen(paired_with=screen, opener=Recorder) as paired:
                with TouchScreen(name="second screen", identity=identity, opener=Recorder) as second:
                    return [d.name for d in (screen, pen, pen.stand_in, paired, second)]

    assert all(fnmatch.fnmatchcase(name, pattern) for name in names("isolated"))
    assert not any(fnmatch.fnmatchcase(name, pattern) for name in names("visible"))
    # the check recognises the file this repository ships
    shutil.copy(RULE_FILE, rule_dirs[0])
    assert isolation.rule_installed()


def test_shipped_rule_leaves_removals_alone_and_sorts_before_seat_late():
    lines = [line for line in RULE_FILE.read_text().splitlines() if not line.startswith("#")]
    assert lines == ['ACTION=="remove", GOTO="simtouch_end"', RULE, 'LABEL="simtouch_end"']
    assert RULE_FILE.name < "73-seat-late.rules"
    assert f'ENV{{ID_SEAT}}="{isolation.SEAT}"' in RULE
    assert f'GROUP="{isolation.GROUP}", MODE="0660"' in RULE


class FakeUdev:
    """sysfs and the udev database for one input device, with a clock that udev works against."""

    def __init__(self, monkeypatch, tmp_path):
        self.sysfs = tmp_path / "sys"
        self.data = tmp_path / "data"
        self.data.mkdir()
        self.device = self.sysfs / "input42"
        (self.device / "event9").mkdir(parents=True)
        (self.device / "event9" / "dev").write_text("13:73\n")

        self.clock = FakeClock()
        self.later = []
        sleep = self.clock.sleep

        def advance(seconds):
            sleep(seconds)
            for item in [item for item in self.later if item[0] <= self.clock.time]:
                self.later.remove(item)
                item[1]()

        monkeypatch.setattr(isolation.time, "monotonic", self.clock.now)
        monkeypatch.setattr(isolation.time, "sleep", advance)
        monkeypatch.setattr(isolation, "UDEV_DATA", str(self.data))
        monkeypatch.setattr(device, "SYSFS_INPUT", str(self.sysfs))
        monkeypatch.setattr(fcntl, "ioctl", lambda fd, request, buffer: b"input42".ljust(len(buffer), b"\0"))

    def record(self, key, seat, finished=True):
        lines = ["I:123", "G:seat"]
        if finished:
            lines.append("E:ID_INPUT=1")
        if seat is not None:
            lines.append(f"E:ID_SEAT={seat}")
        (self.data / key).write_text("\n".join(lines) + "\n")

    def records(self, seat, node_seat=...):
        self.record("+input:input42", seat)
        self.record("c13:73", seat if node_seat is ... else node_seat)


@pytest.fixture
def udev(monkeypatch, tmp_path):
    return FakeUdev(monkeypatch, tmp_path)


def test_verify_accepts_the_isolated_seat(udev):
    udev.records("seat-simtouch")
    isolation.verify(udev.device)
    assert udev.clock.sleeps == []


def test_verify_waits_for_udev(udev):
    udev.later.append((udev.clock.time + 0.1, lambda: udev.record("+input:input42", "seat-simtouch")))
    udev.later.append((udev.clock.time + 0.3, lambda: udev.record("c13:73", "seat-simtouch")))
    isolation.verify(udev.device)
    assert udev.clock.time == pytest.approx(100.3, abs=0.05)


def test_verify_outlasts_a_record_left_by_an_earlier_device_with_the_same_number(udev):
    udev.record("+input:input42", "seat-simtouch")
    udev.record("c13:73", None)
    udev.later.append((udev.clock.time + 0.2, lambda: udev.record("c13:73", "seat-simtouch")))
    isolation.verify(udev.device)


@pytest.mark.parametrize(
    ("own", "node", "message"),
    [
        (None, None, "input42 on seat0, event9 on seat0"),
        ("seat-other", "seat-other", "event9 on seat-other"),
        # the node's record can be stale, so it is not enough on its own
        (None, "seat-simtouch", "input42 on seat0"),
        ("seat-simtouch", None, "event9 on seat0"),
    ],
    ids=["no-seat", "other-seat", "stale-node-record", "node-on-seat0"],
)
def test_verify_refuses_other_seats(udev, own, node, message):
    udev.records(own, node)
    with pytest.raises(IsolationError, match=message):
        isolation.verify(udev.device)
    assert udev.clock.time >= 105


def test_verify_refuses_when_udev_never_finishes(udev):
    udev.record("+input:input42", "seat-simtouch", finished=False)
    with pytest.raises(IsolationError, match="unknown seat"):
        isolation.verify(udev.device, timeout=1)


def test_verify_refuses_a_device_without_an_event_node(udev):
    shutil.rmtree(udev.device / "event9")
    udev.record("+input:input42", "seat-simtouch")
    with pytest.raises(IsolationError):
        isolation.verify(udev.device, timeout=1)


@pytest.fixture
def uinput(monkeypatch, udev, rule_dirs):
    """the real opener, with a fake in place of evdev.UInput."""

    class FakeUInput(Recorder):
        fd = 7
        created = []
        # called with each new device, to play udev's part
        on_create = staticmethod(lambda: udev.records("seat-simtouch"))

        def __init__(self, capabilities, **kwargs):
            super().__init__()
            self.kwargs = kwargs
            self.created.append(self)
            self.on_create()

    monkeypatch.setattr(evdev, "UInput", FakeUInput)
    return FakeUInput


def install_rule(rule_dirs):
    shutil.copy(RULE_FILE, rule_dirs[0])


@pytest.mark.parametrize("make", [TouchScreen, Pen])
def test_without_the_rule_no_isolated_device_is_created(uinput, make):
    with pytest.raises(IsolationError, match="simtouch isolation"):
        make(identity="isolated")
    assert uinput.created == []


def test_isolated_devices_on_their_seat_work(uinput, rule_dirs):
    install_rule(rule_dirs)
    with TouchScreen(identity="isolated") as screen, Pen(paired_with=screen) as pen:
        assert screen.devnode == "/dev/input/event9"
        screen.finger().down(0, 0)
        pen.hover(0, 0)
    assert len(uinput.created) == 2
    assert all(created.events and created.closed for created in uinput.created)


@pytest.mark.parametrize("make", [TouchScreen, Pen])
def test_a_device_on_the_wrong_seat_is_closed_before_any_event(uinput, rule_dirs, udev, make):
    install_rule(rule_dirs)
    uinput.on_create = staticmethod(lambda: udev.records(None))
    with pytest.raises(IsolationError, match="seat0"):
        make(identity="isolated")
    assert len(uinput.created) == 1
    assert uinput.created[0].closed
    assert uinput.created[0].events == []


def test_a_pen_on_the_wrong_seat_takes_its_stand_in_down_too(uinput, rule_dirs, udev):
    install_rule(rule_dirs)
    # the stand-in lands on the right seat, the pen after it does not
    uinput.on_create = staticmethod(lambda: udev.records("seat-simtouch" if len(uinput.created) == 1 else None))
    with pytest.raises(IsolationError):
        Pen(identity="isolated")
    assert [(created.closed, created.events) for created in uinput.created] == [(True, []), (True, [])]


def test_visible_devices_skip_both_checks(uinput, monkeypatch):
    def unexpected(*args):
        raise AssertionError("visible devices are not checked")

    monkeypatch.setattr(isolation, "rule_installed", unexpected)
    monkeypatch.setattr(isolation, "verify", unexpected)
    with TouchScreen(), Pen():
        pass
    assert len(uinput.created) == 3


@pytest.mark.parametrize("command", ["tap", "pen-stroke", "palm-rest"])
def test_command_line_refuses_without_the_rule(uinput, capsys, command):
    assert cli.main([command, "--isolated", "--delay", "0"]) == 1
    assert "simtouch isolation" in capsys.readouterr().err
    assert uinput.created == []


def test_isolation_command_prints_the_setup_without_running_it(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        raise AssertionError("the command only prints")

    monkeypatch.setattr(subprocess, "run", unexpected)
    monkeypatch.setattr(subprocess, "Popen", unexpected)
    monkeypatch.setattr(os, "system", unexpected)
    monkeypatch.setattr(isolation.getpass, "getuser", lambda: "someone")

    assert cli.main(["isolation"]) == 0
    output = capsys.readouterr().out
    commands = [line for line in output.splitlines() if not line.startswith("#")]
    rule = isolation.rules_path()
    assert commands == [
        "sudo groupadd --force --system simtouch",
        "sudo usermod -aG simtouch someone",
        f"sudo install -Dm644 {rule} /etc/udev/rules.d/72-simtouch.rules",
        # after the group exists, since udev resolves group names as it loads rules
        "sudo udevadm control --reload",
    ]
    assert "sg simtouch" in output and "log in again" in output
    assert Path(rule).read_text() == RULE_FILE.read_text()


@pytest.mark.skipif(shutil.which("cc") is None, reason="needs a C compiler")
def test_seat_shim_overrides_the_seat_name_only_when_asked(tmp_path):
    (tmp_path / "libseat.c").write_text('const char *libseat_seat_name(void *seat) { return "seat0"; }\n')
    (tmp_path / "main.c").write_text(
        "#include <stdio.h>\nconst char *libseat_seat_name(void *seat);\n"
        "int main(void) { puts(libseat_seat_name(0)); return 0; }\n"
    )

    def cc(*args):
        subprocess.run(["cc", "-Wall", "-Werror", "-Wno-unused-parameter", *map(str, args)], check=True)

    cc("-shared", "-fPIC", "-o", tmp_path / "libseat.so", tmp_path / "libseat.c")
    cc("-o", tmp_path / "main", tmp_path / "main.c", tmp_path / "libseat.so", f"-Wl,-rpath,{tmp_path}")
    shim = tmp_path / "shim.so"
    cc("-shared", "-fPIC", "-o", shim, REPOSITORY / "isolation" / "seatshim.c", "-ldl")

    def seat_name(**env):
        environment = {"LD_PRELOAD": str(shim), **env}
        return subprocess.run([tmp_path / "main"], env=environment, capture_output=True, text=True, check=True).stdout

    assert seat_name(SIMTOUCH_SEAT="seat-simtouch") == "seat-simtouch\n"
    assert seat_name(SIMTOUCH_SEAT="") == "seat0\n"
    assert seat_name() == "seat0\n"
