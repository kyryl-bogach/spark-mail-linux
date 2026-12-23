#!/usr/bin/env python3
"""Select the Spark Desktop scale before Wine starts, or match each monitor while Spark runs."""
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / '.build/monitor-dpi.exe.so'
INTERVAL = 0.6
# Wine restores its own DPI when it handles a monitor change, so apply each change again.
REPEATS = 3
REPEAT_DELAY = 2


def hyprctl(*args):
    return json.loads(subprocess.check_output(
        ['hyprctl', *args, '-j'], stderr=subprocess.DEVNULL, timeout=1))


def unscaled_xwayland():
    option = hyprctl('getoption', 'xwayland:force_zero_scaling')
    # Older Hyprland versions report boolean options as integers.
    return option.get('bool', option.get('int')) == 1


def monitor_scale():
    try:
        if not unscaled_xwayland():
            return None
        for monitor in hyprctl('monitors'):
            if monitor.get('focused') is True:
                scale = monitor.get('scale')
                if isinstance(scale, (int, float)) and scale > 0 and scale != 1 and math.isfinite(scale):
                    return scale
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, subprocess.SubprocessError):
        pass
    return None


def window_monitors(clients):
    """Map each Spark window to its monitor."""
    return {c['address']: c['monitor'] for c in clients
            if c.get('xwayland') and c.get('class', '').lower() == 'spark desktop.exe'}


def dpi_arguments(monitors, listing):
    """Join Hyprland scales with X11 positions, because the two layouts differ."""
    scales = {m['name']: m['scale'] for m in monitors}
    positions = re.findall(r'^\s*\d+: \S+ \d+/\d+x\d+/\d+\+(\d+)\+(\d+)\s+(\S+)', listing, re.M)
    return [f'{x},{y}={round(96 * scales[name])}' for x, y, name in positions if name in scales]


def apply_dpi():
    listing = subprocess.check_output(['xrandr', '--listmonitors'], stderr=subprocess.DEVNULL,
                                      text=True, timeout=5)
    arguments = dpi_arguments(hyprctl('monitors'), listing)
    if arguments:
        env = dict(os.environ, SPARK_EXE=str(HELPER), SPARK_NOTIFY='0',
                   SPARK_CLOSE_TRAY='0', SPARK_IMAGE_BRIDGE='0')
        subprocess.run([str(ROOT / 'run-spark.sh'), *arguments], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)


def watch():
    """Apply the monitor scales after a Spark window or a monitor changes."""
    previous, repeats, due = None, 0, 0
    while True:
        try:
            windows = window_monitors(hyprctl('clients'))
            state = windows, sorted((m['name'], m['scale']) for m in hyprctl('monitors'))
            if state != previous:
                previous, repeats, due = state, REPEATS, 0
            if windows and repeats and time.monotonic() >= due:
                repeats, due = repeats - 1, time.monotonic() + REPEAT_DELAY
                apply_dpi()
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        time.sleep(INTERVAL)


if __name__ == '__main__':
    setting = sys.argv[1]
    if setting == 'watch':
        if unscaled_xwayland():
            watch()
        sys.exit()
    if setting == 'auto':
        scale = monitor_scale()
    else:
        try:
            scale = float(setting)
        except ValueError:
            scale = 0
        if not math.isfinite(scale) or scale <= 0:
            sys.exit('error: SPARK_SCALE must be auto, off, or a positive scale such as 1.6.')
    if scale is not None:
        print(scale)
