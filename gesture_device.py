#!/usr/bin/env python3

import argparse
import os
import subprocess
import sys
import time

from evdev import AbsInfo, UInput, ecodes as e


X_MAX = 32767
Y_MAX = 32767
FRAME_DT = 1.0 / 120.0


def ease_in_out(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def interpolate_points(start: tuple[int, ...], end: tuple[int, ...], steps: int) -> list[tuple[int, ...]]:
    points: list[tuple[int, ...]] = []

    for index in range(1, steps + 1):
        progress = ease_in_out(index / steps)
        points.append(tuple(int(round(a + (b - a) * progress)) for a, b in zip(start, end)))

    return points


def build_device() -> UInput:
    capabilities = {
        e.EV_KEY: [e.BTN_TOUCH],
        e.EV_ABS: [
            (e.ABS_X, AbsInfo(0, 0, X_MAX, 0, 0, 0)),
            (e.ABS_Y, AbsInfo(0, 0, Y_MAX, 0, 0, 0)),
            (e.ABS_MT_SLOT, AbsInfo(0, 0, 9, 0, 0, 0)),
            (e.ABS_MT_POSITION_X, AbsInfo(0, 0, X_MAX, 0, 0, 0)),
            (e.ABS_MT_POSITION_Y, AbsInfo(0, 0, Y_MAX, 0, 0, 0)),
            (e.ABS_MT_TRACKING_ID, AbsInfo(0, 0, 65535, 0, 0, 0)),
            (e.ABS_MT_TOUCH_MAJOR, AbsInfo(0, 0, 255, 0, 0, 0)),
            (e.ABS_MT_WIDTH_MAJOR, AbsInfo(0, 0, 255, 0, 0, 0)),
        ],
    }

    return UInput(
        capabilities,
        name="Simulated Multitouch Touchscreen",
        bustype=0x03,
        vendor=0x1234,
        product=0x5678,
        version=0x0001,
        input_props=[e.INPUT_PROP_DIRECT],
    )


def sync(ui: UInput) -> None:
    ui.syn()


def set_slot(ui: UInput, slot: int) -> None:
    ui.write(e.EV_ABS, e.ABS_MT_SLOT, slot)


def set_point(ui: UInput, slot: int, tracking_id: int, x: int, y: int) -> None:
    set_slot(ui, slot)
    ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, tracking_id)
    ui.write(e.EV_ABS, e.ABS_MT_POSITION_X, x)
    ui.write(e.EV_ABS, e.ABS_MT_POSITION_Y, y)
    ui.write(e.EV_ABS, e.ABS_MT_TOUCH_MAJOR, 40)
    ui.write(e.EV_ABS, e.ABS_MT_WIDTH_MAJOR, 40)


def move_point(ui: UInput, slot: int, x: int, y: int) -> None:
    set_slot(ui, slot)
    ui.write(e.EV_ABS, e.ABS_MT_POSITION_X, x)
    ui.write(e.EV_ABS, e.ABS_MT_POSITION_Y, y)
    ui.write(e.EV_ABS, e.ABS_MT_TOUCH_MAJOR, 40)
    ui.write(e.EV_ABS, e.ABS_MT_WIDTH_MAJOR, 40)


def lift_point(ui: UInput, slot: int) -> None:
    set_slot(ui, slot)
    ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)


def update_legacy_axes(ui: UInput, x: int, y: int) -> None:
    ui.write(e.EV_ABS, e.ABS_X, x)
    ui.write(e.EV_ABS, e.ABS_Y, y)


def touch_down_1(ui: UInput, tracking_id: int, x: int, y: int) -> None:
    set_point(ui, 0, tracking_id, x, y)
    update_legacy_axes(ui, x, y)
    ui.write(e.EV_KEY, e.BTN_TOUCH, 1)
    sync(ui)


def touch_move_1(ui: UInput, x: int, y: int) -> None:
    move_point(ui, 0, x, y)
    update_legacy_axes(ui, x, y)
    sync(ui)


def touch_up_1(ui: UInput) -> None:
    lift_point(ui, 0)
    ui.write(e.EV_KEY, e.BTN_TOUCH, 0)
    sync(ui)


def touches_down_2(ui: UInput, first: tuple[int, int, int], second: tuple[int, int, int]) -> None:
    first_id, first_x, first_y = first
    second_id, second_x, second_y = second
    set_point(ui, 0, first_id, first_x, first_y)
    set_point(ui, 1, second_id, second_x, second_y)
    update_legacy_axes(ui, first_x, first_y)
    ui.write(e.EV_KEY, e.BTN_TOUCH, 1)
    sync(ui)


def touches_move_2(ui: UInput, first: tuple[int, int], second: tuple[int, int]) -> None:
    first_x, first_y = first
    second_x, second_y = second
    move_point(ui, 0, first_x, first_y)
    move_point(ui, 1, second_x, second_y)
    update_legacy_axes(ui, first_x, first_y)
    sync(ui)


def touches_up_2(ui: UInput) -> None:
    lift_point(ui, 0)
    lift_point(ui, 1)
    ui.write(e.EV_KEY, e.BTN_TOUCH, 0)
    sync(ui)


def animate_dual_path(ui: UInput,
                      start_first: tuple[int, int],
                      start_second: tuple[int, int],
                      segments: list[tuple[tuple[int, int], tuple[int, int], float]],
                      *,
                      first_tracking_id: int,
                      second_tracking_id: int,
                      settle: float = 0.05,
                      segment_pause: float = 0.04) -> None:
    current_first = start_first
    current_second = start_second

    touches_down_2(ui,
                   (first_tracking_id, *current_first),
                   (second_tracking_id, *current_second))
    time.sleep(settle)

    for end_first, end_second, duration in segments:
      steps = max(1, round(duration / FRAME_DT))
      first_points = interpolate_points(current_first, end_first, steps)
      second_points = interpolate_points(current_second, end_second, steps)

      for (x1, y1), (x2, y2) in zip(first_points, second_points):
          touches_move_2(ui, (x1, y1), (x2, y2))
          time.sleep(FRAME_DT)

      current_first = end_first
      current_second = end_second
      time.sleep(segment_pause)

    touches_up_2(ui)


def animate_single(ui: UInput,
                   start: tuple[int, int],
                   end: tuple[int, int],
                   *,
                   tracking_id: int,
                   duration: float = 0.22,
                   settle: float = 0.05) -> None:
    touch_down_1(ui, tracking_id, *start)
    time.sleep(settle)

    steps = max(1, round(duration / FRAME_DT))
    for x, y in interpolate_points(start, end, steps):
        touch_move_1(ui, x, y)
        time.sleep(FRAME_DT)

    touch_up_1(ui)


def animate_dual(ui: UInput,
                 start_first: tuple[int, int],
                 start_second: tuple[int, int],
                 end_first: tuple[int, int],
                 end_second: tuple[int, int],
                 *,
                 first_tracking_id: int,
                 second_tracking_id: int,
                 duration: float = 0.24,
                 settle: float = 0.05) -> None:
    touches_down_2(ui,
                   (first_tracking_id, *start_first),
                   (second_tracking_id, *start_second))
    time.sleep(settle)

    steps = max(1, round(duration / FRAME_DT))
    first_points = interpolate_points(start_first, end_first, steps)
    second_points = interpolate_points(start_second, end_second, steps)

    for (x1, y1), (x2, y2) in zip(first_points, second_points):
        touches_move_2(ui, (x1, y1), (x2, y2))
        time.sleep(FRAME_DT)

    touches_up_2(ui)


def run_tap(ui: UInput) -> None:
    touch_down_1(ui, 100, 16000, 16000)
    time.sleep(0.12)
    touch_up_1(ui)


def run_drag(ui: UInput) -> None:
    animate_single(ui, (14000, 14000), (21000, 16500), tracking_id=101)


def run_two_finger_pan(ui: UInput) -> None:
    animate_dual(ui,
                 (16500, 15000),
                 (17500, 15000),
                 (20500, 19500),
                 (21500, 19500),
                 first_tracking_id=201,
                 second_tracking_id=202)


def run_pinch_in(ui: UInput) -> None:
    animate_dual(ui,
                 (15939, 15939),
                 (18061, 18061),
                 (16717, 16717),
                 (17283, 17283),
                 first_tracking_id=301,
                 second_tracking_id=302)


def run_pinch_out(ui: UInput) -> None:
    animate_dual(ui,
                 (16717, 16717),
                 (17283, 17283),
                 (15939, 15939),
                 (18061, 18061),
                 first_tracking_id=401,
                 second_tracking_id=402)


def run_zoom_dezoom_pan(ui: UInput) -> None:
    animate_dual_path(ui,
                      (16717, 16717),
                      (17283, 17283),
                      [
                          ((15939, 15939), (18061, 18061), 0.24),
                          ((16717, 16717), (17283, 17283), 0.24),
                          ((20717, 18717), (21283, 19283), 0.26),
                      ],
                      first_tracking_id=501,
                      second_tracking_id=502)


def run_pan_zoom(ui: UInput) -> None:
    animate_dual_path(ui,
                      (16500, 15000),
                      (17500, 15000),
                      [
                          ((20500, 19500), (21500, 19500), 0.24),
                          ((19750, 18250), (22250, 20750), 0.24),
                      ],
                      first_tracking_id=701,
                      second_tracking_id=702)


def run_zoom_pan(ui: UInput) -> None:
    animate_dual_path(ui,
                      (16717, 16717),
                      (17283, 17283),
                      [
                          ((15939, 15939), (18061, 18061), 0.24),
                          ((19939, 18439), (22061, 20561), 0.24),
                      ],
                      first_tracking_id=801,
                      second_tracking_id=802)


def run_zoom_dezoom(ui: UInput) -> None:
    animate_dual_path(ui,
                      (16717, 16717),
                      (17283, 17283),
                      [
                          ((15939, 15939), (18061, 18061), 0.24),
                          ((16717, 16717), (17283, 17283), 0.24),
                      ],
                      first_tracking_id=601,
                      second_tracking_id=602)


def notify(action: str) -> None:
    message = ["notify-send", "Simulated touch", f"{action} finished"]
    sudo_user = os.environ.get("SUDO_USER")
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    session_bus = os.environ.get("DBUS_SESSION_BUS_ADDRESS")

    if sudo_user and runtime_dir:
        env_prefix = [f"XDG_RUNTIME_DIR={runtime_dir}"]
        if session_bus:
            env_prefix.append(f"DBUS_SESSION_BUS_ADDRESS={session_bus}")
        subprocess.run(["sudo", "-u", sudo_user, *env_prefix, *message], check=False)
        return

    subprocess.run(message, check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["tap", "drag", "two-finger-pan", "pinch-in", "pinch-out", "pan-zoom", "zoom-pan", "zoom-dezoom", "zoom-dezoom-pan"])
    args = parser.parse_args()

    actions = {
        "tap": run_tap,
        "drag": run_drag,
        "two-finger-pan": run_two_finger_pan,
        "pinch-in": run_pinch_in,
        "pinch-out": run_pinch_out,
        "pan-zoom": run_pan_zoom,
        "zoom-pan": run_zoom_pan,
        "zoom-dezoom": run_zoom_dezoom,
        "zoom-dezoom-pan": run_zoom_dezoom_pan,
    }

    try:
        ui = build_device()
    except PermissionError:
        print("Need root privileges to create the virtual touchscreen.", file=sys.stderr)
        return 1

    # Give the compositor a moment to notice the new device before the requested delay starts.
    time.sleep(0.3)

    try:
        time.sleep(2.0)
        actions[args.action](ui)
        time.sleep(0.2)
    finally:
        ui.close()

    notify(args.action)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
