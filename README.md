# Simulated Touch

Each script creates a temporary virtual multitouch touchscreen with `python-evdev`, waits 2 seconds, injects a denser interpolated gesture path, then sends a desktop notification when finished.

There is also an interactive controller for Wayland that keeps the virtual touchscreen open and lets you drive touch with the mouse.

Usage:

```bash
./tap.sh
./drag.sh
./two-finger-pan.sh
./pinch-in.sh
./pinch-out.sh
./pan-zoom.sh
./zoom-pan.sh
./zoom-dezoom.sh
./zoom-dezoom-pan.sh
./manual-touch.sh
```

The gesture scripts use `sudo` to create a temporary `uinput` device. Put the target window where the injected coordinates will land, ideally full-screen.

`manual-touch.sh` opens a control pad window:

- Select the target `niri` output.
- Choose how many fingers to simulate.
- Left-drag inside the pad to move the touch points.
- Use the mouse wheel to spread fingers apart or bring them together.

The manual controller keeps the GUI in your normal desktop session and starts a separate `sudo` helper only for the virtual touch device.

This first version targets an entire output instead of a specific window, which avoids the usual Wayland input/focus restrictions.

For a browser-based visualizer, open `debug-touch.html` in a browser and then run the scripts while that page is focused. It draws active pointers, trails, midpoint, distance, and scale live.
