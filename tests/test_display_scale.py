import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / 'bin' / 'display-scale.py'
spec = importlib.util.spec_from_file_location('display_scale', SCRIPT)
scale = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scale)

LISTING = """Monitors: 2
 0: +DP-1 3840/700x2160/400+0+0  DP-1
 1: +*DP-2 1080/540x1920/300+3840+0  DP-2
"""
MONITORS = [{'name': 'DP-2', 'scale': 1}, {'name': 'DP-1', 'scale': 1.6}]


class Stop(Exception):
    pass


class DisplayScaleTests(unittest.TestCase):
    def test_joins_scales_and_positions_by_monitor_name(self):
        self.assertEqual(scale.dpi_arguments(MONITORS, LISTING), ['0,0=154', '3840,0=96'])
        self.assertEqual(scale.dpi_arguments(MONITORS[:1], LISTING), ['3840,0=96'])

    def test_tracks_only_spark_windows(self):
        clients = [{'address': '0x1', 'monitor': 1, 'xwayland': True, 'class': 'Spark Desktop.exe'},
                   {'address': '0x2', 'monitor': 0, 'xwayland': True, 'class': 'explorer.exe'},
                   {'address': '0x3', 'monitor': 0, 'xwayland': False, 'class': 'spark desktop.exe'}]
        self.assertEqual(scale.window_monitors(clients), {'0x1': 1})

    def run_watch(self, states, apply=None):
        """Run one loop for each monitor ID. None means that Spark has no window."""
        current = []

        def hyprctl(name):
            if name == 'monitors':
                return MONITORS
            return [] if current[0] is None else [
                {'address': '0x1', 'monitor': current[0], 'xwayland': True, 'class': 'spark desktop.exe'}]

        remaining = iter(states)
        clock = [0]

        def advance(_seconds=None):
            clock[0] += scale.REPEAT_DELAY
            try:
                current[:] = [next(remaining)]
            except StopIteration:
                raise Stop

        advance()
        with mock.patch.object(scale, 'hyprctl', hyprctl), \
                mock.patch.object(scale, 'apply_dpi', side_effect=apply) as applied, \
                mock.patch.object(scale.time, 'sleep', advance), \
                mock.patch.object(scale.time, 'monotonic', lambda: clock[0]), \
                self.assertRaises(Stop):
            scale.watch()
        return applied.call_count

    def test_applies_a_change_a_limited_number_of_times(self):
        self.assertEqual(self.run_watch([1] * 10), scale.REPEATS)
        self.assertEqual(self.run_watch([1] * 10 + [0] * 10), 2 * scale.REPEATS)

    def test_waits_for_a_window(self):
        self.assertEqual(self.run_watch([None] * 5), 0)

    def test_survives_a_failed_helper(self):
        failure = subprocess.TimeoutExpired('helper', 1)
        self.assertEqual(self.run_watch([1] * 10, apply=failure), scale.REPEATS)


if __name__ == '__main__':
    unittest.main()
