"""the simtouch command."""

from __future__ import annotations

import argparse
import math
import shutil
import subprocess
import sys
import time
from contextlib import ExitStack

from evdev import UInputError

from . import isolation
from .gestures import GESTURES
from .pairing import PairingError
from .pen import Pen
from .timing import Timeline
from .touch import TouchScreen

# time for the compositor to notice a new device, before the requested delay
DEVICE_SETTLE = 0.3
# time for the last events to arrive, before the device disappears
CLOSE_SETTLE = 0.2


def _delay(text: str) -> float:
    value = float(text)
    if not (value >= 0 and math.isfinite(value)):
        raise argparse.ArgumentTypeError("must be zero or more seconds")
    return value


def build_parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--isolated", action="store_true", help="keep the devices off the desktop, see simtouch isolation"
    )

    parser = argparse.ArgumentParser(prog="simtouch", description="Inject touch and pen input.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    for name, gesture in GESTURES.items():
        command = commands.add_parser(name, parents=[shared], help=gesture.description)
        command.add_argument(
            "--delay", type=_delay, default=2.0, metavar="SECONDS", help="wait before starting (default: 2)"
        )
        if gesture.touch and gesture.pen:
            command.add_argument(
                "--paired", action="store_true", help="let libinput reject touches while the pen is in range"
            )
    commands.add_parser("pad", parents=[shared], help="open a window that drives touch with the mouse")
    commands.add_parser("isolation", help="print the one-time setup for isolated devices")
    return parser


def run_gesture(name: str, identity: str, delay: float, paired: bool = False) -> None:
    gesture = GESTURES[name]
    with ExitStack() as stack:
        devices = []
        if gesture.touch:
            devices.append(stack.enter_context(TouchScreen(identity=identity)))
        if gesture.pen:
            screen = devices[0] if paired else None
            devices.append(stack.enter_context(Pen(identity=identity, paired_with=screen)))

        timeline = Timeline()
        gesture.run(timeline, *devices)
        time.sleep(DEVICE_SETTLE + delay)
        timeline.run()
        time.sleep(CLOSE_SETTLE)


def notify(action: str) -> None:
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "Simulated touch", f"{action} finished"], check=False)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "isolation":
        print(isolation.setup_instructions(), end="")
        return 0
    identity = "isolated" if args.isolated else "visible"

    try:
        if args.command == "pad":
            # imported here so that only the pad needs tkinter
            from .pad import run_pad

            return run_pad(identity)
        run_gesture(args.command, identity, args.delay, getattr(args, "paired", False))
    except (PermissionError, UInputError) as error:
        print(f"simtouch: cannot create the virtual device: {error}", file=sys.stderr)
        print("simtouch: /dev/uinput must be writable, see the permissions section of the README", file=sys.stderr)
        return 1
    except (isolation.IsolationError, PairingError) as error:
        print(f"simtouch: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130

    notify(args.command)
    return 0
