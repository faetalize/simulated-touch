# Simulated Touch

A virtual touchscreen and pen for Linux, to drive gestures, pen strokes and palm rejection from a script or the command line.

The devices are real input devices: **unless [isolated](#isolated-or-visible), their touches and strokes land on whatever is on your screen.** They cover a whole output, so put the target window under them, ideally full screen.

## Install

Needs Linux and Python 3.11 or newer.

```bash
pip install git+https://github.com/faetalize/simulated-touch
```

`pipx install` with the same address gives you just the command.

## Command line

```bash
simtouch tap
simtouch pinch-out --delay 5
simtouch palm-rest --paired
```

| Command | What it does |
| --- | --- |
| `tap`, `drag` | One finger |
| `two-finger-pan`, `pinch-in`, `pinch-out` | Two fingers |
| `pan-zoom`, `zoom-pan`, `zoom-dezoom`, `zoom-dezoom-pan` | Two fingers, several moves in one touch |
| `pen-stroke`, `pen-hover`, `pen-eraser` | The pen draws, circles above the screen, or flips over and erases |
| `palm-rest` | The pen draws while a palm rests next to it |
| `pad` | A window that drives touch with the mouse |

Gestures wait 2 seconds before starting (`--delay SECONDS`), and send a desktop notification when done if `notify-send` is installed.

## Library

A palm lands, and the pen comes into range exactly 50 ms later:

```python
import time

from simtouch import Pen, Timeline, TouchScreen, path

with TouchScreen() as screen, Pen() as pen:
    time.sleep(0.5)  # let the compositor notice the devices

    palm = screen.finger(major=200)
    timeline = Timeline()
    timeline.at(0.00, lambda: palm.down(0.65, 0.65))
    timeline.at(0.05, lambda: pen.hover(0.40, 0.50))
    timeline.at(0.06, lambda: pen.press(0.4))
    end = timeline.follow(0.08, path([(0.40, 0.50), (0.60, 0.50)], 0.5), lambda p: pen.move(*p))
    timeline.at(end, pen.lift)
    timeline.at(end + 0.02, pen.leave)
    timeline.at(end + 0.07, palm.up)
    timeline.run()
```

Coordinates run from 0 to 1 across the output.

Fingers changed inside `screen.frame()` arrive together:

```python
left, right = screen.finger(), screen.finger()
with screen.frame():
    left.down(0.45, 0.5)
    right.down(0.55, 0.5)
```

- **Fingers:** `down`, `move`, `up`. `major` and `width` (0 to 255) set the contact size. libinput does not pass size on to applications, so only programs reading evdev see it.
- **Pen:** `hover(x, y, eraser=False)`, `press(pressure)`, `move(x, y, pressure=None)`, `lift`, `leave`, `button(1 or 2, down)`. `hover` and `move` also take `tilt=(x, y)` in degrees. libinput reports contact from pressure 0.05.
- **Holding the pen still:** until its first `leave()`, libinput drops a pen that is silent for 50 ms. To keep it in range, call `hover` repeatedly, for example `timeline.follow(0, path([(x, y), (x, y)], 1.0), lambda p: pen.hover(*p))`.
- **Without a device:** `TouchScreen(opener=Recorder)` and `Pen(opener=Recorder)` record events in `.writer` instead.

## Palm rejection

- **Unpaired (default):** touches keep arriving while the pen is in range, so your app's own palm rejection can be tested. To achieve this, the pen adds a silent "stand-in" touchscreen for libinput to pair with.
- **Paired:** with `Pen(paired_with=screen)` or `palm-rest --paired`, libinput itself rejects that screen's touches while the pen is in range, like pen hardware it knows is one unit.
- **Retrying taps when paired:** libinput drops the position of touches it rejects, so a later touch at the same spot can be reported at an old position. Move each retry slightly.

Pens need libinput's udev rules, from the `libinput` package (`libinput-bin` on Debian and Ubuntu). Without them, creating a pen fails.

## Control pad

`simtouch pad` opens a window that injects touch into a [niri](https://github.com/YaLTeR/niri) output. It needs Tkinter.

- Select the target output.
- Choose how many fingers to simulate.
- Left-drag inside the pad to move the touch points.
- Use the mouse wheel to spread fingers apart or bring them together, and Esc to cancel a touch.

## Visualiser

Open [debug-touch.html](debug-touch.html) in a browser and run gestures while it has focus. It draws touch, pen and mouse pointers live, with pressure, pen hover, the eraser, trails, midpoint, distance and scale.

## Permissions

Your user needs write access to `/dev/uinput`. simtouch never calls `sudo` itself. If `/dev/uinput` is missing, run `sudo modprobe uinput`.

Pick one:

- **Logged-in user (udev ACL):** save this as `/etc/udev/rules.d/60-uinput.rules`:
  ```
  KERNEL=="uinput", SUBSYSTEM=="misc", TAG+="uaccess", OPTIONS+="static_node=uinput"
  ```
- **The `input` group:** use this line in that file instead, then add yourself with `sudo usermod -aG input "$USER"`:
  ```
  KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"
  ```
- **sudo, per run:** `sudo "$(command -v simtouch)" tap`

After adding a rule, reboot, or log in again after `sudo udevadm control --reload && sudo udevadm trigger`. Any program with this access can type and click as you.

## Isolated or visible

- **Visible (default):** the devices drive your desktop.
- **Isolated:** with `--isolated` or `identity="isolated"`, your desktop never sees them. They sit on their own udev seat, `seat-simtouch`, for a test compositor. simtouch creates them only if its udev rule is installed, and checks each one's seat before it can send anything.

For the one-time setup, run `simtouch isolation` and then the commands it prints.

Compositors read `seat0` or your login seat. To point a wlroots compositor at the isolated one, preload the seat shim, here with a headless sway:

```bash
shim=$(nix-build --no-out-link -A seatshim)/lib/simtouch-seatshim.so  # in a checkout
LD_PRELOAD="$shim" SIMTOUCH_SEAT=seat-simtouch \
  WLR_BACKENDS=headless,libinput LIBSEAT_BACKEND=noop sway
```

Without Nix, build it with `cc -shared -fPIC -o simtouch-seatshim.so isolation/seatshim.c -ldl`. `default.nix` and the flake provide `simtouch` and `seatshim`.

## Development

```bash
pip install -e ".[test]"
pytest
```

`SIMTOUCH_UINPUT_TESTS=1 pytest -m "uinput and not isolation"` also creates real devices and checks them with `libinput`, and `-m isolation` does so once the isolation rule is installed. Those tests control any running desktop, so run them only on a disposable machine without one.

## License

[MIT](LICENSE)
