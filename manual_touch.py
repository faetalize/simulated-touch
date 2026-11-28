#!/usr/bin/env python3

import json
import math
import subprocess
import sys
import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk

from evdev import ecodes as e

from gesture_device import X_MAX, Y_MAX, build_device, set_slot, sync, update_legacy_axes


MAX_FINGERS = 5
DEFAULT_SPREAD = 140.0


@dataclass(frozen=True)
class OutputInfo:
    name: str
    x: float
    y: float
    width: float
    height: float
    transform: str


class ManualTouchApp:
    def __init__(self) -> None:
        self.helper = self._start_helper()
        self.root = tk.Tk()
        self.root.title("Manual Touch")
        self.root.geometry("620x520")

        self.outputs: list[OutputInfo] = []
        self.target_output: OutputInfo | None = None

        self.finger_count = tk.IntVar(value=2)
        self.output_name = tk.StringVar()
        self.spread = tk.DoubleVar(value=DEFAULT_SPREAD)
        self.angle = tk.DoubleVar(value=0.0)
        self.status_text = tk.StringVar(value="Select a target output, then drag in the pad.")

        self.active = False
        self.gesture_finger_count = 0
        self.center_x = 0.0
        self.center_y = 0.0
        self.active_points: list[tuple[int, int]] = []
        self.active_tracking_ids: list[int] = []
        self.finger_buttons: dict[int, tk.Button] = {}

        self._build_ui()
        self.refresh_outputs(select_focused=True)

        self.root.bind("<Escape>", self.cancel_gesture)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _start_helper(self) -> subprocess.Popen:
        try:
            return subprocess.Popen(
                ["sudo", "--preserve-env=DBUS_SESSION_BUS_ADDRESS,DISPLAY,WAYLAND_DISPLAY,XDG_RUNTIME_DIR,XAUTHORITY", "python3", __file__, "--helper"],
                stdin=subprocess.PIPE,
                text=True,
            )
        except FileNotFoundError:
            print("Could not start sudo helper process.", file=sys.stderr)
            raise SystemExit(1)

    def _send_helper(self, payload: dict) -> None:
        if self.helper.stdin is None:
            raise RuntimeError("Touch helper stdin is unavailable")

        self.helper.stdin.write(json.dumps(payload) + "\n")
        self.helper.stdin.flush()

    def _build_ui(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        controls = ttk.Frame(self.root, padding=12)
        controls.grid(row=0, column=0, sticky="ew")
        controls.columnconfigure(1, weight=1)

        ttk.Label(controls, text="Target output").grid(row=0, column=0, sticky="w")
        self.output_combo = ttk.Combobox(controls, textvariable=self.output_name, state="readonly")
        self.output_combo.grid(row=0, column=1, sticky="ew", padx=(10, 10))
        self.output_combo.bind("<<ComboboxSelected>>", self.on_output_selected)
        ttk.Button(controls, text="Focused", command=self.use_focused_output).grid(row=0, column=2, padx=(0, 8))
        ttk.Button(controls, text="Refresh", command=self.refresh_outputs).grid(row=0, column=3)

        ttk.Label(controls, text="Fingers").grid(row=1, column=0, sticky="w", pady=(10, 0))
        finger_row = ttk.Frame(controls)
        finger_row.grid(row=1, column=1, columnspan=3, sticky="w", padx=(10, 0), pady=(10, 0))
        for count in range(1, MAX_FINGERS + 1):
            button = tk.Button(
                finger_row,
                text=str(count),
                width=3,
                command=lambda value=count: self.set_finger_count(value),
                bg="#1a2129",
                fg="#d8e1ea",
                activebackground="#2b5f91",
                activeforeground="#ffffff",
                relief="raised",
                bd=1,
                highlightthickness=0,
            )
            button.grid(row=0, column=count - 1, padx=(0, 6))
            self.finger_buttons[count] = button

        ttk.Label(controls, text="Spread").grid(row=2, column=0, sticky="w", pady=(10, 0))
        spread_scale = ttk.Scale(controls, from_=0, to=600, orient="horizontal", variable=self.spread, command=self.on_spread_changed)
        spread_scale.grid(row=2, column=1, columnspan=3, sticky="ew", padx=(10, 0), pady=(10, 0))

        ttk.Label(controls, text="Angle").grid(row=3, column=0, sticky="w", pady=(10, 0))
        angle_scale = ttk.Scale(controls, from_=-180, to=180, orient="horizontal", variable=self.angle, command=self.on_angle_changed)
        angle_scale.grid(row=3, column=1, columnspan=3, sticky="ew", padx=(10, 0), pady=(10, 0))

        self.canvas = tk.Canvas(self.root, bg="#11161c", highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 0))
        self.canvas.bind("<Configure>", self.redraw)
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<MouseWheel>", self.on_wheel)
        self.canvas.bind("<Button-4>", self.on_wheel)
        self.canvas.bind("<Button-5>", self.on_wheel)

        self._refresh_finger_buttons()

        footer = ttk.Frame(self.root, padding=12)
        footer.grid(row=2, column=0, sticky="ew")
        footer.columnconfigure(0, weight=1)

        ttk.Label(footer, textvariable=self.status_text).grid(row=0, column=0, sticky="w")
        ttk.Label(
            footer,
            text="Left-drag moves the gesture. Mouse wheel changes pinch spread. Esc cancels an active touch.",
        ).grid(row=1, column=0, sticky="w", pady=(6, 0))

    def run(self) -> int:
        self.root.mainloop()
        return 0

    def refresh_outputs(self, select_focused: bool = False) -> None:
        outputs = self._load_outputs()
        if not outputs:
            self.status_text.set("No outputs found from niri.")
            return

        self.outputs = outputs
        self.output_combo["values"] = [output.name for output in outputs]

        selected_name = self.output_name.get()
        if select_focused:
            selected_name = self._focused_output_name() or selected_name

        names = {output.name for output in outputs}
        if selected_name not in names:
            selected_name = outputs[0].name

        self.output_name.set(selected_name)
        self.target_output = next((output for output in outputs if output.name == selected_name), None)
        self.redraw()

    def use_focused_output(self) -> None:
        focused = self._focused_output_name()
        if not focused:
            self.status_text.set("Could not determine the focused output.")
            return

        self.output_name.set(focused)
        self.on_output_selected()

    def on_output_selected(self, _event=None) -> None:
        self.target_output = next((output for output in self.outputs if output.name == self.output_name.get()), None)
        if self.target_output is None:
            self.status_text.set("Select a valid output.")
        else:
            self.status_text.set(f"Dragging in the pad injects touch into {self.target_output.name}.")
        self.redraw()

    def set_finger_count(self, count: int) -> None:
        self.finger_count.set(count)
        self._refresh_finger_buttons()
        self.redraw()

    def _refresh_finger_buttons(self) -> None:
        selected = self._finger_count()
        for count, button in self.finger_buttons.items():
            if count == selected:
                button.configure(relief="sunken", bg="#2b5f91")
            else:
                button.configure(relief="raised", bg="#1a2129")

    def on_spread_changed(self, _value=None) -> None:
        if self.active:
            self._update_active_touch()
        self.redraw()

    def on_angle_changed(self, _value=None) -> None:
        if self.active:
            self._update_active_touch()
        self.redraw()

    def on_press(self, event) -> None:
        if self.target_output is None:
            self.status_text.set("Select a target output first.")
            return

        self.center_x, self.center_y = self._canvas_to_target(event.x, event.y)
        self.gesture_finger_count = self._finger_count()
        self.active_tracking_ids = [1000 + index for index in range(self.gesture_finger_count)]
        self.active_points = self._finger_points(self.center_x, self.center_y, count=self.gesture_finger_count)
        self._touches_down(self.active_points, self.active_tracking_ids)
        self.active = True
        self.status_text.set(f"Injecting {len(self.active_points)} touch point(s) into {self.target_output.name}.")
        self.redraw()

    def on_drag(self, event) -> None:
        if not self.active:
            return

        self.center_x, self.center_y = self._canvas_to_target(event.x, event.y)
        self._update_active_touch()
        self.redraw()

    def on_release(self, _event) -> None:
        if not self.active:
            return

        self._touches_up(len(self.active_tracking_ids))
        self.active = False
        self.gesture_finger_count = 0
        self.active_points = []
        self.active_tracking_ids = []
        self.status_text.set("Gesture released.")
        self.redraw()

    def on_wheel(self, event) -> None:
        delta = 0
        if getattr(event, "delta", 0):
            delta = 1 if event.delta > 0 else -1
        elif getattr(event, "num", None) == 4:
            delta = 1
        elif getattr(event, "num", None) == 5:
            delta = -1

        if delta == 0:
            return

        next_spread = max(0.0, min(600.0, self.spread.get() + delta * 14.0))
        self.spread.set(next_spread)
        if self.active:
            self._update_active_touch()
        self.redraw()

    def cancel_gesture(self, _event=None) -> None:
        if not self.active:
            return

        self._touches_up(len(self.active_tracking_ids))
        self.active = False
        self.gesture_finger_count = 0
        self.active_points = []
        self.active_tracking_ids = []
        self.status_text.set("Gesture cancelled.")
        self.redraw()

    def on_close(self) -> None:
        self.cancel_gesture()
        try:
            self._send_helper({"type": "quit"})
        except Exception:
            pass
        if self.helper.stdin is not None:
            self.helper.stdin.close()
        self.helper.wait(timeout=2)
        self.root.destroy()

    def _load_outputs(self) -> list[OutputInfo]:
        try:
            result = subprocess.run(
                ["niri", "msg", "-j", "outputs"],
                check=True,
                capture_output=True,
                text=True,
            )
        except (FileNotFoundError, subprocess.CalledProcessError):
            return []

        payload = json.loads(result.stdout)
        outputs: list[OutputInfo] = []
        for name, info in payload.items():
            logical = info.get("logical") or {}
            outputs.append(
                OutputInfo(
                    name=name,
                    x=float(logical.get("x", 0.0)),
                    y=float(logical.get("y", 0.0)),
                    width=float(logical.get("width", 1.0)),
                    height=float(logical.get("height", 1.0)),
                    transform=str(logical.get("transform", "normal")),
                )
            )
        return outputs

    def _focused_output_name(self) -> str | None:
        try:
            result = subprocess.run(
                ["niri", "msg", "-j", "focused-output"],
                check=True,
                capture_output=True,
                text=True,
            )
        except (FileNotFoundError, subprocess.CalledProcessError):
            return None

        payload = json.loads(result.stdout)
        return payload.get("name")

    def _canvas_to_target(self, canvas_x: float, canvas_y: float) -> tuple[float, float]:
        output = self.target_output
        if output is None:
            return 0.0, 0.0

        left, top, width, height = self._preview_rect()
        rel_x = max(0.0, min(1.0, (canvas_x - left) / width))
        rel_y = max(0.0, min(1.0, (canvas_y - top) / height))
        rel_x, rel_y = self._apply_transform_to_target(rel_x, rel_y, output.transform)
        x = output.x + rel_x * output.width
        y = output.y + rel_y * output.height
        return x, y

    def _apply_transform_to_target(self, rel_x: float, rel_y: float, transform: str) -> tuple[float, float]:
        if transform == "normal":
            return rel_x, rel_y
        if transform == "90":
            return rel_y, 1.0 - rel_x
        if transform == "180":
            return 1.0 - rel_x, 1.0 - rel_y
        if transform == "270":
            return 1.0 - rel_y, rel_x
        if transform == "flipped":
            return 1.0 - rel_x, rel_y
        if transform == "flipped-90":
            return rel_y, rel_x
        if transform == "flipped-180":
            return rel_x, 1.0 - rel_y
        if transform == "flipped-270":
            return 1.0 - rel_y, 1.0 - rel_x
        return rel_x, rel_y

    def _undo_transform_from_target(self, rel_x: float, rel_y: float, transform: str) -> tuple[float, float]:
        if transform == "normal":
            return rel_x, rel_y
        if transform == "90":
            return 1.0 - rel_y, rel_x
        if transform == "180":
            return 1.0 - rel_x, 1.0 - rel_y
        if transform == "270":
            return rel_y, 1.0 - rel_x
        if transform == "flipped":
            return 1.0 - rel_x, rel_y
        if transform == "flipped-90":
            return rel_y, rel_x
        if transform == "flipped-180":
            return rel_x, 1.0 - rel_y
        if transform == "flipped-270":
            return 1.0 - rel_y, 1.0 - rel_x
        return rel_x, rel_y

    def _preview_rect(self) -> tuple[float, float, float, float]:
        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        inset = 20.0
        inner_width = max(1.0, width - inset * 2.0)
        inner_height = max(1.0, height - inset * 2.0)

        output = self.target_output
        if output is None or output.width <= 0 or output.height <= 0:
            return inset, inset, inner_width, inner_height

        scale = min(inner_width / output.width, inner_height / output.height)
        preview_width = max(1.0, output.width * scale)
        preview_height = max(1.0, output.height * scale)
        left = (width - preview_width) / 2.0
        top = (height - preview_height) / 2.0
        return left, top, preview_width, preview_height

    def _finger_count(self) -> int:
        return max(1, min(MAX_FINGERS, int(self.finger_count.get() or 1)))

    def _finger_points(self, center_x: float, center_y: float, *, count: int | None = None) -> list[tuple[int, int]]:
        output = self.target_output
        if output is None:
            return []

        count = self._finger_count() if count is None else max(1, min(MAX_FINGERS, count))
        radius = self.spread.get() / 2.0
        angle_offset = math.radians(self.angle.get())
        points: list[tuple[int, int]] = []

        if count == 1:
            raw_points = [(center_x, center_y)]
        elif count == 2:
            dx = math.cos(angle_offset) * radius
            dy = math.sin(angle_offset) * radius
            raw_points = [
                (center_x - dx, center_y - dy),
                (center_x + dx, center_y + dy),
            ]
        else:
            raw_points = []
            for index in range(count):
                angle = angle_offset - math.pi / 2.0 + (math.tau * index / count)
                raw_points.append(
                    (
                        center_x + math.cos(angle) * radius,
                        center_y + math.sin(angle) * radius,
                    )
                )

        for x, y in raw_points:
            clamped_x = min(max(x, output.x), output.x + output.width)
            clamped_y = min(max(y, output.y), output.y + output.height)
            points.append(self._output_to_abs(clamped_x, clamped_y))

        return points

    def _output_to_abs(self, x: float, y: float) -> tuple[int, int]:
        output = self.target_output
        if output is None:
            return 0, 0

        norm_x = (x - output.x) / max(1.0, output.width)
        norm_y = (y - output.y) / max(1.0, output.height)
        return (
            int(round(max(0.0, min(1.0, norm_x)) * X_MAX)),
            int(round(max(0.0, min(1.0, norm_y)) * Y_MAX)),
        )

    def _update_active_touch(self) -> None:
        self.active_points = self._finger_points(self.center_x, self.center_y, count=self.gesture_finger_count)
        self._touches_move(self.active_points)

    def _touches_down(self, points: list[tuple[int, int]], tracking_ids: list[int]) -> None:
        self._send_helper({"type": "down", "points": points, "tracking_ids": tracking_ids})

    def _touches_move(self, points: list[tuple[int, int]]) -> None:
        self._send_helper({"type": "move", "points": points})

    def _touches_up(self, count: int) -> None:
        self._send_helper({"type": "up", "count": count})

    def redraw(self, _event=None) -> None:
        self.canvas.delete("all")
        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        left, top, preview_width, preview_height = self._preview_rect()

        self.canvas.create_rectangle(20, 20, width - 20, height - 20, outline="#1f2832", width=1)
        self.canvas.create_rectangle(left, top, left + preview_width, top + preview_height, outline="#2d3742", width=2)

        if self.target_output is None:
            self.canvas.create_text(
                width / 2,
                height / 2,
                text="No output selected",
                fill="#d8e1ea",
                font=("Sans", 18, "bold"),
            )
            return

        self.canvas.create_text(
            width / 2,
            42,
            text=f"{self.target_output.name}  {int(self.target_output.width)}x{int(self.target_output.height)}",
            fill="#d8e1ea",
            font=("Sans", 16, "bold"),
        )
        self.canvas.create_text(
            width / 2,
            68,
            text=f"{self._finger_count()} finger(s), spread {int(self.spread.get())} px, angle {int(self.angle.get())} deg",
            fill="#93a4b7",
            font=("Sans", 11),
        )

        preview_points = self.active_points
        if not preview_points:
            preview_center_x, preview_center_y = self._canvas_to_target(width / 2, height / 2)
            preview_points = self._finger_points(preview_center_x, preview_center_y)

        rendered: list[tuple[float, float]] = []
        for point in preview_points:
            x, y = self._abs_to_canvas(*point)
            rendered.append((x, y))

        if len(rendered) >= 2:
            for first, second in zip(rendered, rendered[1:] + rendered[:1]):
                self.canvas.create_line(*first, *second, fill="#35506b", width=2)

        for index, (x, y) in enumerate(rendered, start=1):
            self.canvas.create_oval(x - 18, y - 18, x + 18, y + 18, fill="#5aa9ff", outline="")
            self.canvas.create_oval(x - 8, y - 8, x + 8, y + 8, fill="#0b0f13", outline="")
            self.canvas.create_text(x, y + 1, text=str(index), fill="#d8e1ea", font=("Sans", 9, "bold"))

    def _abs_to_canvas(self, abs_x: int, abs_y: int) -> tuple[float, float]:
        output = self.target_output
        if output is None:
            return 0.0, 0.0

        rel_x = abs_x / X_MAX
        rel_y = abs_y / Y_MAX
        rel_x, rel_y = self._undo_transform_from_target(rel_x, rel_y, output.transform)

        canvas_width = max(1, self.canvas.winfo_width())
        canvas_height = max(1, self.canvas.winfo_height())
        left, top, preview_width, preview_height = self._preview_rect()
        return left + rel_x * preview_width, top + rel_y * preview_height


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--helper":
        return run_helper()

    app = ManualTouchApp()
    return app.run()


def run_helper() -> int:
    try:
        ui = build_device()
    except PermissionError:
        print("Need root privileges to create the virtual touchscreen.", file=sys.stderr)
        return 1

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue

            message = json.loads(line)
            message_type = message.get("type")

            if message_type == "down":
                points = [tuple(point) for point in message["points"]]
                tracking_ids = message["tracking_ids"]
                for slot, ((x, y), tracking_id) in enumerate(zip(points, tracking_ids)):
                    set_slot(ui, slot)
                    ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, tracking_id)
                    ui.write(e.EV_ABS, e.ABS_MT_POSITION_X, x)
                    ui.write(e.EV_ABS, e.ABS_MT_POSITION_Y, y)
                    ui.write(e.EV_ABS, e.ABS_MT_TOUCH_MAJOR, 40)
                    ui.write(e.EV_ABS, e.ABS_MT_WIDTH_MAJOR, 40)

                if points:
                    update_legacy_axes(ui, *points[0])
                ui.write(e.EV_KEY, e.BTN_TOUCH, 1)
                sync(ui)
            elif message_type == "move":
                points = [tuple(point) for point in message["points"]]
                for slot, (x, y) in enumerate(points):
                    set_slot(ui, slot)
                    ui.write(e.EV_ABS, e.ABS_MT_POSITION_X, x)
                    ui.write(e.EV_ABS, e.ABS_MT_POSITION_Y, y)
                    ui.write(e.EV_ABS, e.ABS_MT_TOUCH_MAJOR, 40)
                    ui.write(e.EV_ABS, e.ABS_MT_WIDTH_MAJOR, 40)

                if points:
                    update_legacy_axes(ui, *points[0])
                sync(ui)
            elif message_type == "up":
                for slot in range(int(message["count"])):
                    set_slot(ui, slot)
                    ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)

                ui.write(e.EV_KEY, e.BTN_TOUCH, 0)
                sync(ui)
            elif message_type == "quit":
                break
    finally:
        ui.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
