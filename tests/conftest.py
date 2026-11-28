import os

import evdev
import pytest
from evdev import ecodes as e

UINPUT_ENABLED = os.environ.get("SIMTOUCH_UINPUT_TESTS") == "1"


@pytest.fixture(autouse=True)
def no_real_devices(request, monkeypatch):
    """real devices type into whatever desktop is running, so only opted-in tests may create them."""
    if UINPUT_ENABLED and request.node.get_closest_marker("uinput"):
        return

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to create a real input device")

    monkeypatch.setattr(evdev, "UInput", refuse)


def key(name, value):
    return (e.EV_KEY, getattr(e, name), value)


def ab(name, value):
    return (e.EV_ABS, getattr(e, f"ABS_{name}"), value)


class FakeClock:
    def __init__(self):
        self.time = 100.0
        self.sleeps = []

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.time += seconds
