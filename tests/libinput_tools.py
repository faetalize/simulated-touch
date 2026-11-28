"""watching real devices through udev and libinput."""

import re
import signal
import subprocess
import threading
import time

import pytest

EVENT_LINE = re.compile(r"(event\d+)\s+([A-Z][A-Z_]+)\s(.*)")


def settle():
    """wait for udev to describe new devices to libinput."""
    subprocess.run(["udevadm", "settle"], check=True)
    time.sleep(0.3)


def pause():
    """leave room between steps, past libinput's 90 ms arbitration timeout."""
    time.sleep(0.2)


class Watcher:
    """a command whose output is collected while the block runs."""

    def __init__(self, *command):
        self.command = ["stdbuf", "-oL", *command]
        self.lines = []

    def __enter__(self):
        self.process = subprocess.Popen(self.command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.reader = threading.Thread(target=lambda: self.lines.extend(self.process.stdout), daemon=True)
        self.reader.start()
        deadline = time.monotonic() + 10
        while not self.ready():
            if time.monotonic() > deadline or self.process.poll() is not None:
                self.process.kill()
                pytest.fail(f"{' '.join(self.command)} did not get ready:\n{self.output}")
            time.sleep(0.05)
        return self

    def ready(self):
        raise NotImplementedError

    def __exit__(self, *exc_info):
        time.sleep(0.5)
        self.process.send_signal(signal.SIGINT)
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.reader.join(timeout=5)
        # shown by pytest when a test fails
        print(self.output)

    @property
    def output(self):
        return "".join(self.lines)


class DebugEvents(Watcher):
    """libinput debug-events, either on the given devices or on all of a udev seat.

    devices given by node share one seat, as in a compositor. for a udev seat,
    expect names the devices to wait for.
    """

    def __init__(self, *nodes, seat=None, expect=()):
        self.nodes = nodes
        self.expect = expect
        source = ["--udev", seat] if seat else [arg for node in nodes for arg in ("--device", node)]
        super().__init__("libinput", "debug-events", *source)

    def ready(self):
        added = self.added()
        if self.nodes:
            return len(added) >= len(self.nodes)
        return all(any(name in line for line in added) for name in self.expect)

    def added(self):
        return [rest for _, rest in self.events("DEVICE_ADDED")]

    def events(self, prefix="", node=None):
        """(event name, rest of the line), optionally for one device."""
        sysname = None if node is None else node.rsplit("/", 1)[-1]
        return [
            (match[2], match[3])
            for line in list(self.lines)
            if (match := EVENT_LINE.search(line))
            and match[2].startswith(prefix)
            and sysname in (None, match[1])
        ]

    def names(self, prefix="", node=None):
        return [name for name, _ in self.events(prefix, node)]


class KernelInputEvents(Watcher):
    """every input device the kernel adds or removes."""

    def __init__(self):
        super().__init__("udevadm", "monitor", "--kernel", "--subsystem-match=input")

    def ready(self):
        return "KERNEL - the kernel uevent" in self.output

    def seen(self):
        return [line for line in list(self.lines) if line.startswith("KERNEL[")]
