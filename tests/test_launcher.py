import os
import fcntl
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class LauncherTests(unittest.TestCase):
    def run_with_scale(self, directory, *args, **overrides):
        root = self.make_root(directory)
        (root / 'bin/display-scale.py').write_bytes((ROOT / 'bin/display-scale.py').read_bytes())
        fake_wine = root / 'wine'
        fake_wine.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        fake_wine.chmod(0o755)
        hyprctl = root / 'hyprctl'
        hyprctl.write_text(
            '#!/bin/sh\n'
            'case "$*" in\n'
            '  "getoption xwayland:force_zero_scaling -j") echo "$OPTION" ;;\n'
            '  "monitors -j") echo "$MONITORS" ;;\n'
            '  *) exit 1 ;;\n'
            'esac\n')
        hyprctl.chmod(0o755)
        next(root.glob('app/**/Foundation.dll')).with_name('spark.exe').touch()
        env = dict(os.environ, SPARK_ROOT=str(root), SPARK_WINE=str(fake_wine),
                   SPARK_CONTAINER='0', SPARK_SCALE='auto', PATH=f'{root}:{os.environ["PATH"]}',
                   HYPRLAND_INSTANCE_SIGNATURE='test', OPTION='{"bool":true}',
                   MONITORS='[{"focused":false,"scale":2},{"focused":true,"scale":1.6}]')
        env.update(overrides)
        return subprocess.run([ROOT / 'run-spark.sh', *args], env=env, text=True,
                              capture_output=True, timeout=5)

    def test_desktop_uses_the_focused_monitor_scale_and_preserves_arguments(self):
        for option in ('{"bool":true}', '{"int":1}'):
            with self.subTest(option=option), tempfile.TemporaryDirectory() as directory:
                args = ['--win-open-url', 'readdlespark://example']
                result = self.run_with_scale(directory, *args, OPTION=option)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[1:], ['--force-device-scale-factor=1.6', *args])

    def test_scale_is_optional_and_never_applies_twice(self):
        for overrides in ({'OPTION': '{"bool":false}'}, {'OPTION': 'unknown'},
                          {'MONITORS': '[]'}, {'MONITORS': 'invalid'},
                          {'MONITORS': '[{"focused":true,"scale":1}]'},
                          {'SPARK_SCALE': 'off'}, {'HYPRLAND_INSTANCE_SIGNATURE': ''},
                          {'SPARK_CLI': '1'}, {'SPARK_EXE': 'C:\\windows\\system32\\reg.exe'},
                          {'SPARK_WINESERVER': '1', 'SPARK_UPDATE_CONTROL': '1'}):
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                if 'SPARK_WINESERVER' in overrides:
                    (Path(directory) / 'wineserver').symlink_to('wine')
                result = self.run_with_scale(directory, 'original', **overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[-1], 'original')
                self.assertNotIn('scale-factor', result.stdout)

    def test_explicit_scale_takes_precedence(self):
        for args, expected in [([], ['--force-device-scale-factor=1.25']),
                               (['--force-device-scale-factor=2'], ['--force-device-scale-factor=2'])]:
            with self.subTest(args=args), tempfile.TemporaryDirectory() as directory:
                result = self.run_with_scale(directory, *args, SPARK_SCALE='1.25')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[1:], expected)

    def test_monitor_watcher_replaces_the_forced_scale(self):
        for overrides, forced in [({}, []), ({'SPARK_SCALE': '1.25'}, ['--force-device-scale-factor=1.25'])]:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / '.build').mkdir()
                (root / '.build/monitor-dpi.exe.so').touch()
                calls = root / 'calls'
                for name, script in (('xrandr', 'exit 1'),
                                     ('python3', 'case "$*" in *" watch") echo watch > "$CALLS"; exit ;; esac\n'
                                                 f'exec {sys.executable} "$@"')):
                    (root / name).write_text(f'#!/bin/sh\n{script}\n')
                    (root / name).chmod(0o755)
                result = self.run_with_scale(directory, 'original', CALLS=str(calls), SPARK_NOTIFY='0',
                                             SPARK_IMAGE_BRIDGE='0', SPARK_CLOSE_TRAY='0', **overrides)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines()[1:], [*forced, 'original'])
                self.assertEqual(calls.exists(), not forced)

    def test_invalid_scale_fails_before_wine(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_with_scale(directory, SPARK_SCALE='nan')
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('SPARK_SCALE', result.stderr)
            self.assertEqual(result.stdout, '')

    def test_update_lock_blocks_new_calls_and_releases_cleanly(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            (root / 'tmp').mkdir(exist_ok=True)
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_CONTAINER='0',
                               SPARK_NOTIFY='0', SPARK_CLOSE_TRAY='0', SPARK_WINE='/bin/true')
            with (root / 'tmp/update.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                result = subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('stopped for an update', result.stderr)
            result = subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_wine_server_control_uses_launcher_mounts_and_selected_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            fake_bin = root / 'fake-bin'
            fake_bin.mkdir()
            args = root / 'arguments'
            for name in ('wine', 'wineserver'):
                path = fake_bin / name
                path.touch()
                path.chmod(0o755)
            bwrap = fake_bin / 'bwrap'
            bwrap.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGUMENTS"\n')
            bwrap.chmod(0o755)
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_NOTIFY='0',
                               SPARK_CLOSE_TRAY='0', SPARK_IMAGE_BRIDGE='0', SPARK_UPDATE_CONTROL='1',
                               SPARK_WINESERVER='1', SPARK_WINE=str(fake_bin / 'wine'),
                               PATH=str(fake_bin) + ':' + os.environ['PATH'], ARGUMENTS=str(args))
            result = subprocess.run([ROOT / 'run-spark.sh', '-k'], env=environment,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            values = args.read_text().splitlines()
            self.assertEqual(values[-2:], [str(fake_bin / 'wineserver'), '-k'])
            self.assertIn(str(root / 'tmp'), values)
            self.assertEqual(values[values.index('WINEPREFIX') + 1], str(root / 'prefix'))

    def test_passes_prefix_tool_paths_to_wine(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            fake_wine = root / 'fake-wine'
            fake_wine.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            fake_wine.chmod(0o755)
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_CONTAINER='0',
                               SPARK_NOTIFY='0', SPARK_CLOSE_TRAY='0', SPARK_WINE=str(fake_wine),
                               SPARK_EXE='C:\\windows\\system32\\reg.exe')
            result = subprocess.run([ROOT / 'run-spark.sh', 'query', 'HKCR\\.xlsx'],
                                    env=environment, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(),
                             ['C:\\windows\\system32\\reg.exe', 'query', 'HKCR\\.xlsx'])

    def test_starts_wine_once_and_limits_the_browser_wrapper_to_the_desktop(self):
        with tempfile.TemporaryDirectory(prefix='spark test ') as temporary:
            root = self.make_root(temporary)
            fake_wine = root / 'fake-wine'
            calls = root / 'calls'
            wine_path = root / 'wine-path'
            fake_wine.write_text(
                '#!/bin/sh\n'
                'printf "%s\\n" "$@" >> "$CALLS"\n'
                'printf "%s" "$PATH" > "$WINE_PATH"\n')
            fake_wine.chmod(0o755)
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_CONTAINER='0',
                               SPARK_NOTIFY='0', SPARK_WINE=str(fake_wine), CALLS=str(calls),
                               WINE_PATH=str(wine_path))
            subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                           check=True, capture_output=True)
            self.assertEqual(calls.read_text().splitlines(),
                             [str(root / 'app' / 'Spark Desktop.exe')])
            self.assertEqual(wine_path.read_text(), f'{root}/bin/host-tools:{os.environ["PATH"]}')

            calls.unlink()
            cli = next(root.glob('app/**/Foundation.dll')).with_name('spark.exe')
            cli.touch()
            subprocess.run([ROOT / 'run-spark.sh', '--help'],
                           env=dict(environment, SPARK_CLI='1'), check=True, capture_output=True)
            self.assertEqual(calls.read_text().splitlines(), [str(cli), '--help'])
            self.assertEqual(wine_path.read_text(), os.environ['PATH'])

    def test_missing_browser_helper_does_not_block_desktop_startup(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            (root / 'bin' / 'open-host-url.py').unlink()
            fake_wine = root / 'fake-wine'
            calls = root / 'calls'
            fake_wine.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$1" >> "$CALLS"\n')
            fake_wine.chmod(0o755)
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_CONTAINER='0',
                               SPARK_NOTIFY='0', SPARK_WINE=str(fake_wine), CALLS=str(calls))
            result = subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(calls.read_text().splitlines(),
                             [str(root / 'app' / 'Spark Desktop.exe')])

    def test_rescues_windows_only_when_this_installation_runs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            rescue = root / '.build' / 'window-rescue.exe.so'
            rescue.parent.mkdir()
            rescue.touch()
            fake_wine = root / 'fake-wine'
            calls = root / 'calls'
            fake_wine.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$CALLS"\n')
            fake_wine.chmod(0o755)
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_CONTAINER='0',
                               SPARK_NOTIFY='0', SPARK_WINE=str(fake_wine), CALLS=str(calls))
            desktop = str(root / 'app' / 'Spark Desktop.exe')
            for owner, expected in ((str(root / 'other'), [desktop]),
                                    (str(root), [str(rescue), desktop])):
                with self.subTest(owner=owner):
                    # A process named like Spark stands in for the running instance.
                    running = subprocess.Popen(
                        ['bash', '-c', 'exec -a "Spark Desktop.exe" sleep 30'],
                        env=dict(os.environ, SPARK_ROOT=owner))
                    try:
                        subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                                       check=True, capture_output=True)
                    finally:
                        running.kill()
                        running.wait()
                    self.assertEqual(calls.read_text().splitlines(), expected)
                    calls.unlink()

    def make_root(self, temporary):
        root = Path(temporary)
        app = root / 'app'
        foundation = (app / 'resources' / 'app.asar.unpacked' / 'node_modules' /
                      '@readdle' / 'sparkcore-win' / 'bin' / 'Release' /
                      'SparkCore.bundle' / 'Foundation.dll')
        foundation.parent.mkdir(parents=True)
        foundation.write_bytes(b'sprkenv.dll\0sprkiphl.dll\0')
        (app / 'Spark Desktop.exe').touch()
        (app / 'sprkenv.dll').touch()
        (app / 'sprkiphl.dll').touch()
        (root / 'bin').mkdir()
        (root / 'bin' / 'open-host-url.py').write_bytes(
            (ROOT / 'bin' / 'open-host-url.py').read_bytes())
        return root

    def test_fresh_install_has_every_bind_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            fake_bin = root / 'fake-bin'
            fake_bin.mkdir()
            # Like the real bwrap, reject a writable bind whose source path is missing.
            bwrap = fake_bin / 'bwrap'
            bwrap.write_text(
                '#!/bin/sh\n'
                'while [ $# -gt 0 ]; do\n'
                '  case $1 in --bind)\n'
                '    [ -e "$2" ] || { echo "missing $2" >&2; exit 1; }; shift 2 ;;\n'
                '  *) shift ;; esac\n'
                'done\n')
            bwrap.chmod(0o755)
            environment = dict(os.environ, PATH=f'{fake_bin}:{os.environ["PATH"]}',
                               SPARK_DOWNLOADS='', SPARK_NOTIFY='0', SPARK_ROOT=str(root),
                               SPARK_WINE='/bin/true')
            result = subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / 'prefix').is_dir())

    def test_default_overrides_disable_powershell_probes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            fake_bin = root / 'fake-bin'
            fake_bin.mkdir()
            arguments = root / 'bwrap-arguments'
            bwrap = fake_bin / 'bwrap'
            bwrap.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$@" > "$BWRAP_ARGUMENTS"\n')
            bwrap.chmod(0o755)
            environment = dict(
                os.environ,
                BWRAP_ARGUMENTS=str(arguments),
                PATH=f'{fake_bin}:{os.environ["PATH"]}',
                SPARK_NOTIFY='0',
                SPARK_ROOT=str(root),
                SPARK_WINE='/bin/true',
            )

            subprocess.run(
                [ROOT / 'run-spark.sh'], env=environment,
                check=True, capture_output=True, text=True)

            values = arguments.read_text().splitlines()
            override_index = values.index('WINEDLLOVERRIDES')
            overrides = values[override_index + 1]
            self.assertIn('powershell.exe,pwsh.exe=d', overrides)
            path_index = values.index('PATH')
            self.assertEqual(values[path_index + 1], f'{root}/bin/host-tools:{environment["PATH"]}')
            self.assertEqual(values[-1], str(root / 'app' / 'Spark Desktop.exe'))
            self.assertEqual(values[values.index('SPARK_APP') + 1], str(root / 'app'))

    def test_mounts_the_host_download_directory_in_the_home_overlay(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            fake_bin = root / 'fake-bin'
            fake_bin.mkdir()
            arguments = root / 'bwrap-arguments'
            bwrap = fake_bin / 'bwrap'
            bwrap.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$@" > "$BWRAP_ARGUMENTS"\n')
            bwrap.chmod(0o755)
            downloads = root / 'host-downloads'
            downloads.mkdir()
            home = os.environ['HOME']
            for setting, expected in ((str(downloads), [str(downloads), f'{home}/Downloads']),
                                      ('', None), (str(root / 'missing'), [str(root / 'missing'), f'{home}/Downloads'])):
                with self.subTest(setting=setting):
                    environment = dict(
                        os.environ,
                        BWRAP_ARGUMENTS=str(arguments),
                        PATH=f'{fake_bin}:{os.environ["PATH"]}',
                        SPARK_DOWNLOADS=setting,
                        SPARK_NOTIFY='0',
                        SPARK_ROOT=str(root),
                        SPARK_WINE='/bin/true',
                    )
                    subprocess.run(
                        [ROOT / 'run-spark.sh'], env=environment,
                        check=True, capture_output=True, text=True)
                    values = arguments.read_text().splitlines()
                    overlay = values.index(str(root / 'test-home'))
                    self.assertEqual(values[overlay - 1:overlay + 2],
                                     ['--bind', str(root / 'test-home'), home])
                    binds = [values[index + 1:index + 3] for index, value in enumerate(values)
                             if value == '--bind' and values[index + 2] == f'{home}/Downloads']
                    self.assertEqual(binds, [expected] if expected else [])
                    if expected:
                        self.assertTrue(Path(expected[0]).is_dir())
                        self.assertEqual(values[overlay + 2:overlay + 5], ['--bind'] + expected)

    def test_rejects_a_relative_download_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_WINE='/bin/true',
                               SPARK_DOWNLOADS='relative-downloads', SPARK_NOTIFY='0',
                               SPARK_CLOSE_TRAY='0', SPARK_IMAGE_BRIDGE='0')
            result = subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('absolute directory', result.stderr)

    def test_direct_wine_does_not_create_a_download_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            downloads = root / 'absent-downloads'
            environment = dict(os.environ, SPARK_ROOT=str(root), SPARK_WINE='/bin/true',
                               SPARK_DOWNLOADS=str(downloads), SPARK_CONTAINER='0',
                               SPARK_NOTIFY='0', SPARK_CLOSE_TRAY='0', SPARK_IMAGE_BRIDGE='0')
            result = subprocess.run([ROOT / 'run-spark.sh'], env=environment,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(downloads.exists())

    def test_desktop_launch_moves_socket_stdio_to_a_log_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            next(root.glob('app/**/Foundation.dll')).with_name('spark.exe').touch()
            fake_wine = root / 'fake-wine'
            fake_wine.write_text(
                '#!/bin/sh\n'
                'stdout=$(readlink /proc/$$/fd/1)\nstderr=$(readlink /proc/$$/fd/2)\n'
                'printf "%s\\n" "$stdout" "$stderr" > "$RESULT_FILE"\n'
                'echo wine-output\necho wine-error >&2\n')
            fake_wine.chmod(0o755)
            result_file = root / 'stdout-target'
            environment = dict(os.environ, RESULT_FILE=str(result_file), SPARK_CONTAINER='0',
                               SPARK_NOTIFY='0', SPARK_CLOSE_TRAY='0', SPARK_IMAGE_BRIDGE='0',
                               SPARK_ROOT=str(root), SPARK_WINE=str(fake_wine))
            for name, overrides, socket_fds in (
                    ('desktop-stdout', {}, (1,)),
                    ('desktop-stderr', {}, (2,)),
                    ('desktop-both', {}, (1, 2)),
                    ('cli', {'SPARK_CLI': '1'}, (1, 2)),
                    ('wine-tool', {'SPARK_EXE': 'C:\\windows\\system32\\reg.exe'}, (1, 2)),
                    ('desktop-pipe', {}, ())):
                with self.subTest(name=name):
                    ours, theirs = socket.socketpair()
                    with ours, theirs:
                        ours.settimeout(5)
                        completed = subprocess.run(
                            [ROOT / 'run-spark.sh'], env=dict(environment, **overrides),
                            stdin=subprocess.DEVNULL,
                            stdout=theirs if 1 in socket_fds else subprocess.PIPE,
                            stderr=theirs if 2 in socket_fds else subprocess.PIPE,
                            text=True, timeout=10)
                        theirs.close()
                        with ours.makefile('r') as stream:
                            received = stream.read()
                    self.assertEqual(completed.returncode, 0, completed.stderr)
                    targets = result_file.read_text().splitlines()
                    self.assertEqual(len(targets), 2)
                    if not overrides and socket_fds:
                        log = root / 'tmp' / 'launch.log'
                        self.assertEqual(targets, [str(log), str(log)])
                        self.assertEqual(received, '')
                        self.assertIn('wine-output', log.read_text())
                        self.assertIn('wine-error', log.read_text())
                    else:
                        for fd, target in enumerate(targets, start=1):
                            expected = 'socket:' if fd in socket_fds else 'pipe:'
                            self.assertTrue(target.startswith(expected), target)
                        self.assertIn('wine-output', received if 1 in socket_fds else completed.stdout)
                        self.assertIn('wine-error', received if 2 in socket_fds else completed.stderr)

    def test_editor_terminal_does_not_run_desktop_as_node(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            wine = root / 'wine'
            wine.write_text('#!/bin/sh\ntest -z "$ELECTRON_RUN_AS_NODE"\n')
            wine.chmod(0o755)
            subprocess.run([ROOT / 'run-spark.sh'], check=True, capture_output=True,
                           env=dict(os.environ, SPARK_ROOT=str(root), SPARK_WINE=str(wine),
                                    SPARK_CONTAINER='0', ELECTRON_RUN_AS_NODE='1'))

    def test_direct_wine_fallback_keeps_launcher_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            fake_wine = root / 'fake-wine'
            result_file = root / 'wine-environment'
            fake_wine.write_text(
                '#!/bin/sh\nprintf "%s\\n%s\\n" "$WINEPREFIX" '
                '"$WINEDLLOVERRIDES" > "$RESULT_FILE"\n')
            fake_wine.chmod(0o755)
            environment = dict(
                os.environ,
                RESULT_FILE=str(result_file),
                SPARK_CONTAINER='0',
                SPARK_NOTIFY='0',
                SPARK_ROOT=str(root),
                SPARK_WINE=str(fake_wine),
            )

            subprocess.run(
                [ROOT / 'run-spark.sh'], env=environment,
                check=True, capture_output=True, text=True)

            values = result_file.read_text().splitlines()
            self.assertEqual(values[0], str(root / 'prefix'))
            self.assertIn('powershell.exe,pwsh.exe=d', values[1])

    def test_launcher_rejects_an_unpatched_foundation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            foundation = next(root.glob('app/**/Foundation.dll'))
            foundation.write_bytes(b'USERENV.dll\0IPHLPAPI.DLL\0')
            environment = dict(
                os.environ,
                SPARK_NOTIFY='0',
                SPARK_ROOT=str(root),
                SPARK_WINE='/bin/true',
            )

            result = subprocess.run(
                [ROOT / 'run-spark.sh'], env=environment,
                capture_output=True, text=True)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Foundation.dll still imports', result.stderr)

    def test_launcher_accepts_an_older_foundation_without_userenv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            foundation = next(root.glob('app/**/Foundation.dll'))
            foundation.write_bytes(b'IPHLPAPI.DLL\0')
            environment = dict(
                os.environ,
                PATH=f'{root / "fake-bin"}:{os.environ["PATH"]}',
                SPARK_NOTIFY='0',
                SPARK_ROOT=str(root),
                SPARK_WINE='/bin/true',
            )
            fake_bin = root / 'fake-bin'
            fake_bin.mkdir()
            bwrap = fake_bin / 'bwrap'
            bwrap.write_text('#!/bin/sh\nexit 0\n')
            bwrap.chmod(0o755)

            result = subprocess.run(
                [ROOT / 'run-spark.sh'], env=environment,
                capture_output=True, text=True)

            self.assertEqual(result.returncode, 0, result.stderr)

    def test_cli_disables_desktop_background_helpers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            (root / 'bin' / 'spark').write_bytes(
                (ROOT / 'bin' / 'spark').read_bytes())
            (root / 'bin' / 'spark').chmod(0o755)
            (root / 'run-spark.sh').write_bytes(
                (ROOT / 'run-spark.sh').read_bytes())
            (root / 'run-spark.sh').chmod(0o755)

            spark_cli = (root / 'app' / 'resources' / 'app.asar.unpacked' /
                         'node_modules' / '@readdle' / 'sparkcore-win' / 'bin' /
                         'Release' / 'SparkCore.bundle' / 'spark.exe')
            spark_cli.parent.mkdir(parents=True, exist_ok=True)
            spark_cli.touch()
            (root / 'spark.local.env').write_text(
                'SPARK_EXE="/missing/Spark Desktop.exe"\n')

            fake_wine = root / 'fake-wine'
            result_file = root / 'wine-environment'
            fake_wine.write_text(
                '#!/bin/sh\nprintf "%s\\n%s\\n" "$SPARK_NOTIFY" '
                '"$SPARK_CLOSE_TRAY" > "$RESULT_FILE"\n')
            fake_wine.chmod(0o755)
            environment = dict(
                os.environ,
                RESULT_FILE=str(result_file),
                SPARK_CONTAINER='0',
                SPARK_WINE=str(fake_wine),
            )

            subprocess.run(
                [root / 'bin' / 'spark', '--version'], env=environment,
                check=True, capture_output=True, text=True)

            self.assertEqual(result_file.read_text().splitlines(), ['0', '0'])

    def test_launcher_stops_tray_helper_when_wine_exits(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.make_root(temporary)
            bin_dir = root / 'bin'
            tray_state = root / 'tray-state'
            tray_helper = bin_dir / 'close-tray.py'
            tray_helper.write_text(
                'import os\n'
                'from pathlib import Path\n'
                'import signal\n'
                'import sys\n'
                'import time\n'
                'state = Path(os.environ["TRAY_STATE"])\n'
                'def stop(*_):\n'
                '    state.write_text("stopped")\n'
                '    sys.exit(0)\n'
                'signal.signal(signal.SIGTERM, stop)\n'
                'state.write_text("ready")\n'
                'while True:\n'
                '    time.sleep(1)\n')
            fake_wine = root / 'fake-wine'
            fake_wine.write_text(
                '#!/bin/sh\n'
                'while [ "$(cat "$TRAY_STATE" 2>/dev/null)" != ready ]; do '
                'sleep 0.01; done\n')
            fake_wine.chmod(0o755)
            environment = dict(
                os.environ,
                SPARK_CONTAINER='0',
                SPARK_NOTIFY='0',
                SPARK_ROOT=str(root),
                SPARK_WINE=str(fake_wine),
                TRAY_STATE=str(tray_state),
            )

            subprocess.run(
                [ROOT / 'run-spark.sh'], env=environment,
                check=True, capture_output=True, text=True)

            self.assertEqual(tray_state.read_text(), 'stopped')


if __name__ == '__main__':
    unittest.main()
