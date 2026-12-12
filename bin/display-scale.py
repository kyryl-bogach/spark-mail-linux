#!/usr/bin/env python3
"""Select the Spark Desktop scale before Wine starts."""
import json
import math
import subprocess
import sys


def hyprctl(*args):
    return json.loads(subprocess.check_output(
        ['hyprctl', *args, '-j'], stderr=subprocess.DEVNULL, timeout=1))


def monitor_scale():
    try:
        option = hyprctl('getoption', 'xwayland:force_zero_scaling')
        # Older Hyprland versions report boolean options as integers.
        if option.get('bool', option.get('int')) != 1:
            return None
        for monitor in hyprctl('monitors'):
            if monitor.get('focused') is True:
                scale = monitor.get('scale')
                if isinstance(scale, (int, float)) and scale > 0 and scale != 1 and math.isfinite(scale):
                    return scale
    except (OSError, ValueError, TypeError, AttributeError, OverflowError, subprocess.SubprocessError):
        pass
    return None


if __name__ == '__main__':
    setting = sys.argv[1]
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
