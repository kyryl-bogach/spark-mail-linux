"""Exercise update checks and failures without Wine, network, or mailbox writes."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('spark_update', ROOT / 'bin/spark-update.py')
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def asar(app, version='3.32.2.141404'):
    content = json.dumps({'fullVersion': version}).encode()
    tree = {'files': {'dist': {'files': {'config': {'files': {
        'default.json': {'offset': '0', 'size': len(content)}}}}}}}
    header = json.dumps(tree).encode()
    path = Path(app) / 'resources/app.asar'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack('<4I', 4, len(header) + 8, len(header) + 4, len(header)) + header + content)


def feed(version='3.32.2.141404', url=None):
    url = url or f'https://downloads.sparkmailapp.com/Spark3/win/dist/{version}/Spark.exe'
    return f'''<rss xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle"><channel><item>
    <enclosure url="{url}" sparkle:version="{version}" length="123" />
    </item></channel></rss>'''.encode()


class MetadataTests(unittest.TestCase):
    def test_numeric_versions_and_strict_format(self):
        self.assertGreater(update.version_key('3.32.10.1'), update.version_key('3.32.9.2'))
        for version in ('3.32.2', '../bad', '3.2.1.1;command'):
            with self.assertRaises(ValueError):
                update.version_key(version)

    def test_reads_full_version_from_asar(self):
        with tempfile.TemporaryDirectory() as app:
            asar(app)
            self.assertEqual(update.installed_version(app), '3.32.2.141404')

    def test_rejects_wrong_download_and_empty_feed(self):
        for data in (feed(url='https://example.test/Spark.exe'),
                     feed(url='https://downloads.sparkmailapp.com/Spark.dmg'), b'<rss/>'):
            with self.assertRaises(ValueError):
                update.release(data)

    @mock.patch.object(update, 'fetch')
    def test_current_newer_and_older_releases(self, fetch):
        with tempfile.TemporaryDirectory() as app:
            asar(app)
            for version, expected in [('3.32.2.141404', False), ('3.32.3.141500', True), ('3.32.1.141358', False)]:
                fetch.side_effect = [feed(version), f'Version {version}'.encode()]
                self.assertEqual(update.check(app)['available'], expected)
            fetch.side_effect = [feed(), b'Version 3.32.1.141358']
            with self.assertRaises(ValueError):
                update.check(app)

    @mock.patch.object(update, 'fetch')
    def test_notes_confirm_release_without_build_number(self, fetch):
        with tempfile.TemporaryDirectory() as app:
            asar(app)
            fetch.side_effect = [feed('3.32.3.141509'), b'Version 3.32.3.141489']
            self.assertTrue(update.check(app)['available'])
            for notes in (b'Version 3.32.30.141489', b'Version 3.32.2.141509'):
                fetch.side_effect = [feed('3.32.3.141509'), notes]
                with self.assertRaises(ValueError):
                    update.check(app)

    @mock.patch.object(update.subprocess, 'check_output')
    def test_manifest_normalizes_windows_paths_and_rejects_escape(self, output):
        with tempfile.TemporaryDirectory() as directory:
            installer = Path(directory) / 'Spark.exe'
            installer.write_bytes(b'MZ')
            output.return_value = './present\nresources\\missing\n'
            self.assertEqual(update.installer_entries(installer), [
                ('./present', 'present'), ('resources\\missing', 'resources/missing')])
            for entry in ('../outside', '/outside', 'C:\\outside', ''):
                output.return_value = entry
                with self.assertRaises(ValueError):
                    update.extract(installer, installer.parent / 'app')
                self.assertFalse((installer.parent / 'app').exists())
            installer.write_bytes(b'bad')
            with self.assertRaisesRegex(ValueError, 'Windows executable'):
                update.installer_entries(installer)

    @mock.patch.object(update.subprocess, 'run')
    @mock.patch.object(update.subprocess, 'check_output')
    def test_extraction_recovers_only_missing_entries_once(self, output, run):
        with tempfile.TemporaryDirectory() as directory:
            installer = Path(directory) / 'Spark.exe'
            installer.write_bytes(b'MZ')
            app = Path(directory) / 'app'
            package = f'{update.PACKAGE}/package.json'
            output.return_value = '\n'.join([*update.APP_FILES, package])

            def unpack(command, **kwargs):
                if '-T' in command:
                    self.assertEqual(command[-2], '-T')
                    self.assertEqual(Path(command[-1]).read_text(), package + '\n')
                    (app / package).parent.mkdir(parents=True)
                    (app / package).touch()
                else:
                    for name in update.APP_FILES:
                        (app / name).touch()

            run.side_effect = unpack
            with mock.patch.object(update.sys, 'stderr'):
                update.extract(installer, app)
            self.assertEqual(run.call_count, 2)
            with self.assertRaisesRegex(ValueError, 'empty directory'):
                update.extract(installer, app)

    @mock.patch.object(update.subprocess, 'run')
    @mock.patch.object(update.subprocess, 'check_output', return_value='missing')
    def test_failed_recovery_aborts_after_one_retry(self, output, run):
        with tempfile.TemporaryDirectory() as directory:
            installer = Path(directory) / 'Spark.exe'
            installer.write_bytes(b'MZ')
            with mock.patch.object(update.sys, 'stderr'), self.assertRaisesRegex(ValueError, 'incomplete'):
                update.extract(installer, Path(directory) / 'app')
            self.assertEqual(run.call_count, 2)

    @mock.patch.object(update.subprocess, 'check_output')
    def test_imports_require_exact_known_functions(self, output):
        with tempfile.TemporaryDirectory() as app:
            app = Path(app)
            for name in ('sprkenv.dll', 'sprkiphl.dll', 'Spark Desktop.exe', f'{update.CORE}/spark.exe',
                         'resources.pak', 'snapshot_blob.bin', 'v8_context_snapshot.bin'):
                p = app / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.touch()
            imports = '''DLL Name: sprkenv.dll
 0041d1b0 <none> 0024 GetProfilesDirectoryW
 0041d1b8 <none> 0017 GetAllUsersProfileDirectoryW
DLL Name: sprkiphl.dll
 0041d080 <none> 0043 GetAdaptersAddresses
'''
            output.return_value = imports
            update.verify_imports(app)
            for bad in (imports.replace('GetAdaptersAddresses', 'OtherFunction'),
                        imports + ' 0041d088 <none> 0044 OtherFunction\n',
                        imports + 'DLL Name: USERENV.dll\n'):
                output.return_value = bad
                with self.assertRaises(ValueError):
                    update.verify_imports(app)

    @mock.patch.object(update.time, 'sleep')
    @mock.patch.object(update.os, 'kill')
    @mock.patch.object(update, 'owned_processes')
    def test_disconnected_prefix_process_gets_sigterm_after_grace_period(self, processes, kill, sleep):
        processes.side_effect = [[123]] * 51 + [[]]
        update.wait_stopped('/spark', '/spark/prefix')
        kill.assert_called_once_with(123, update.signal.SIGTERM)

    @mock.patch.object(update.time, 'sleep')
    @mock.patch.object(update.os, 'kill')
    @mock.patch.object(update, 'owned_processes', return_value=[123])
    def test_persistent_process_aborts_before_backup(self, processes, kill, sleep):
        with self.assertRaises(ValueError):
            update.wait_stopped('/spark', '/spark/prefix')
        kill.assert_called_once_with(123, update.signal.SIGTERM)

    def test_process_scope_excludes_other_prefixes(self):
        with tempfile.TemporaryDirectory() as temporary:
            proc = Path(temporary)
            for pid, root, prefix in [(1, '/spark', '/spark/prefix'), (2, '/other', '/other/prefix'),
                                      (3, '/spark', '/other/prefix')]:
                directory = proc / str(pid)
                directory.mkdir()
                (directory / 'environ').write_bytes(f'SPARK_ROOT={root}\0WINEPREFIX={prefix}\0'.encode())
                (directory / 'cmdline').write_bytes(b'Spark Desktop.exe\0')
            self.assertEqual(update.owned_processes('/spark', '/spark/prefix', proc), [1])

    def test_only_launcher_helper_commands_belong_to_this_installation(self):
        with tempfile.TemporaryDirectory() as temporary:
            proc = Path(temporary)
            script = b'/spark/bin/mail-notify.py'
            commands = [
                [b'python3', script], [b'/usr/bin/python3', b'/spark/bin/close-tray.py', b'/spark/prefix'],
                [b'python3', b'/spark/bin/clipboard-image-watch.py'],
                [b'python3', b'/spark/bin/display-scale.py', b'watch'],
                [b'editor', script], [b'python3', b'other.py', script],
                [b'python3', b'/other/bin/mail-notify.py'],
            ]
            for pid, command in enumerate(commands, 1):
                directory = proc / str(pid)
                directory.mkdir()
                (directory / 'environ').write_bytes(b'')
                (directory / 'cmdline').write_bytes(b'\0'.join(command))
            self.assertCountEqual(update.owned_processes('/spark', '/spark/prefix', proc), [1, 2, 3, 4])

    @mock.patch.object(update.os, 'kill')
    @mock.patch.object(update, 'owned_processes', return_value=[1, 2])
    def test_helper_stop_rechecks_the_command_before_signalling(self, processes, kill):
        with mock.patch.object(Path, 'read_bytes', side_effect=[
                b'editor\0/spark/bin/mail-notify.py', b'python3\0/spark/bin/mail-notify.py']):
            update.stop_helpers('/spark', '/spark/prefix')
        kill.assert_called_once_with(2, update.signal.SIGTERM)

    @mock.patch.object(update.subprocess, 'check_output')
    def test_window_must_belong_to_the_main_process_with_foundation(self, output):
        with tempfile.TemporaryDirectory() as temporary:
            proc = Path(temporary)
            main = proc / '1'
            main.mkdir()
            (main / 'environ').write_bytes(b'SPARK_ROOT=/spark\0WINEPREFIX=/spark/prefix')
            window = {'class': 'Spark Desktop.exe', 'pid': 1, 'mapped': True}

            def visible(**changes):
                output.return_value = json.dumps([dict(window, **changes)])
                return update.visible_desktops('/spark', '/spark/prefix', proc)

            (main / 'cmdline').write_bytes(b'C:\\app\\Spark Desktop.exe\0')
            (main / 'maps').write_text('/app/Foundation.dll')
            self.assertEqual(visible(), {1})
            self.assertFalse(visible(hidden=True))
            self.assertFalse(visible(mapped=False))
            self.assertFalse(visible(pid=2))
            (main / 'maps').write_text('')
            self.assertFalse(visible())
            (main / 'maps').write_text('/app/Foundation.dll')
            (main / 'cmdline').write_bytes(b'Spark Desktop.exe\0--type=renderer')
            self.assertFalse(visible())

    @mock.patch.object(update.time, 'sleep')
    @mock.patch.object(update, 'installed_version', return_value='3.32.3.141500')
    def test_startup_requires_the_same_desktop_after_the_delay(self, version, sleep):
        with mock.patch.object(update, 'visible_desktops', side_effect=[{1}, {1}]):
            update.startup('/spark', '/spark/prefix', version.return_value)
        sleep.assert_called_once_with(2)
        for second in (set(), {2}):
            with self.subTest(second=second), mock.patch.object(
                    update, 'visible_desktops', side_effect=[{1}, second] + [set()] * 59):
                with self.assertRaisesRegex(ValueError, 'Startup was not confirmed'):
                    update.startup('/spark', '/spark/prefix', version.return_value)

    def archive_fixture(self, directory):
        archive = Path(directory) / 'archive'
        outside = Path(directory) / 'outside'
        outside.mkdir()
        (outside / 'keep').touch()
        names = ['pre-update-3.32.1.141358-oldest', 'pre-update-3.32.2.141404-olderA',
                 'update-3.32.1.141358-oldest', 'update-3.32.2.141404-olderA',
                 'pre-update-3.32.3.141500-currnt', 'update-3.32.3.141500-currnt',
                 'update-ui-check', 'update-e2e-kw95a2bo', 'prefix-backup', 'pre-update']
        for age, name in enumerate(reversed(names)):
            path = archive / name
            path.mkdir(parents=True)
            if name.startswith('pre-update-'):
                for component in ('app', 'prefix', 'test-home'):
                    (path / component).mkdir()
                (path / 'app/Spark Desktop.exe').touch()
            else:
                (path / 'data').touch()
            os.utime(path, (1000 - age, 1000 - age))
        (archive / 'pre-update-3.31.0.140987-isfile').touch()
        (archive / 'pre-update-3.30.0.140000-linked').symlink_to(outside)
        return archive, outside

    def prune(self, archive, keep):
        return update.prune(str(archive), str(archive / 'pre-update-3.32.3.141500-currnt'),
                            str(archive / 'update-3.32.3.141500-currnt'), keep)

    def test_prune_keeps_current_and_unrelated_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            archive, outside = self.archive_fixture(directory)
            self.assertEqual(self.prune(archive, '1'), 4)
            self.assertEqual(sorted(path.name for path in archive.iterdir()), [
                'pre-update', 'pre-update-3.30.0.140000-linked', 'pre-update-3.31.0.140987-isfile',
                'pre-update-3.32.3.141500-currnt', 'prefix-backup', 'update-3.32.3.141500-currnt',
                'update-e2e-kw95a2bo', 'update-ui-check'])
            self.assertTrue((outside / 'keep').exists())

    def test_prune_keeps_newest_complete_backup_over_newer_empty_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            archive, _ = self.archive_fixture(directory)
            empty = archive / 'pre-update-3.32.3.141500-failed'
            empty.mkdir()
            self.assertEqual(self.prune(archive, '2'), 3)
            self.assertTrue((archive / 'pre-update-3.32.2.141404-olderA').exists())
            self.assertTrue((archive / 'update-3.32.2.141404-olderA').exists())
            self.assertFalse(empty.exists())
            self.assertFalse((archive / 'pre-update-3.32.1.141358-oldest').exists())

    def test_partial_copy_does_not_replace_an_older_complete_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            archive, _ = self.archive_fixture(directory)
            partial = archive / 'pre-update-3.32.3.141500-copied'
            (partial / 'prefix').mkdir(parents=True)
            (partial / 'test-home').mkdir()
            self.prune(archive, '2')
            self.assertTrue((archive / 'pre-update-3.32.2.141404-olderA').exists())
            self.assertFalse(partial.exists())

    def test_incomplete_current_backup_blocks_pruning(self):
        with tempfile.TemporaryDirectory() as directory:
            archive, _ = self.archive_fixture(directory)
            (archive / 'pre-update-3.32.3.141500-currnt/app/Spark Desktop.exe').unlink()
            before = set(archive.iterdir())
            with self.assertRaises(ValueError):
                self.prune(archive, '1')
            self.assertEqual(set(archive.iterdir()), before)


class DoctorTests(unittest.TestCase):
    @mock.patch.object(update, 'verify_imports')
    @mock.patch.object(update, 'owned_processes', return_value=[])
    @mock.patch.object(update.subprocess, 'check_output')
    def test_closed_desktop_skips_cli(self, command, processes, imports):
        with tempfile.TemporaryDirectory() as root, mock.patch('builtins.print'):
            asar(root)
            (Path(root) / 'system.reg').touch()
            self.assertFalse(update.doctor(root, root, root, '/bin/true'))
            command.assert_not_called()

    @mock.patch.object(update, 'verify_imports')
    @mock.patch.object(update, 'owned_processes', return_value=[123])
    @mock.patch.object(Path, 'read_bytes', return_value=b'Spark Desktop.exe')
    @mock.patch.object(update.subprocess, 'check_output')
    def test_diagnostics_never_display_cli_data(self, command, read, processes, imports):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, HYPRLAND_INSTANCE_SIGNATURE=''):
            asar(root)
            (Path(root) / 'system.reg').touch()
            for version, accounts, expected in [
                    ('1.4.4', '{"accounts":[{"name":"private"}]}', True),
                    ('1.4.4', '{"accounts":[]}', False),
                    ('1.4.4', '{"accounts":[null]}', False),
                    ('private', 'private', False)]:
                with self.subTest(expected=expected), mock.patch('builtins.print') as output:
                    command.side_effect = [version, accounts]
                    self.assertEqual(update.doctor(root, root, root, '/bin/true'), expected)
                    self.assertNotIn('private', str(output.call_args_list))


class UpdaterShellTests(unittest.TestCase):
    def fixture(self, directory, available=True):
        root = Path(directory)
        (root / 'update-spark.sh').write_bytes((ROOT / 'update-spark.sh').read_bytes())
        (root / 'bin').mkdir()
        (root / 'app').mkdir()
        (root / 'prefix').mkdir()
        (root / 'app/original').write_text('keep')
        result = dict(available=available, installed='3.32.2.141404', version='3.32.3.141500',
                      url='https://downloads.sparkmailapp.com/Spark3/win/dist/3.32.3.141500/Spark.exe', size=2)
        (root / 'bin/spark-update.py').write_text('import json\nprint(' + repr(json.dumps(result)) + ')\n')
        fakebin = root / 'fakebin'
        fakebin.mkdir()
        for name in ('clang', 'objdump', 'systemd-run', 'hyprctl', 'bsdtar', 'wine', 'wineserver'):
            p = fakebin / name
            p.write_text('#!/bin/sh\nexit 99\n')
            p.chmod(0o755)
        return root, dict(os.environ, PATH=str(fakebin) + ':' + os.environ['PATH'])

    def run_script(self, root, env, *args):
        return subprocess.run(['bash', str(root / 'update-spark.sh'), *args], env=env,
                              capture_output=True, text=True, timeout=10)

    def prepared_fixture(self, directory):
        root, env = self.fixture(directory)
        (root / 'test-home').mkdir()
        (root / 'prefix/state').write_text('original state')
        (root / 'Foundation.original.dll').write_text('old foundation')
        (root / 'bin/spark-update.py').write_text(
            'import json, os, pathlib, sys\n'
            'cmd, *args = sys.argv[1:]\n'
            'if cmd == "check": print(' + repr(json.dumps(dict(available=True,
                installed='3.32.2.141404', version='3.32.3.141500',
                url='https://downloads.sparkmailapp.com/Spark3/win/dist/3.32.3.141500/Spark.exe', size=2))) + ')\n'
            'elif cmd == "extract":\n'
            ' if os.getenv("FAIL_EXTRACT"): sys.exit(1)\n'
            ' app = pathlib.Path(args[1]); app.mkdir(); (app / "new").touch()\n'
            'elif cmd == "version": print("3.32.3.141500")\n'
            'elif cmd == "startup" and os.getenv("FAIL_STARTUP"): sys.exit(1)\n'
            'elif cmd == "prune": (pathlib.Path(__file__).resolve().parents[1] / "prune.args").write_text(" ".join(args))\n'
            'elif cmd == "verify" and args[0] == str(pathlib.Path(__file__).resolve().parents[1] / "app") and os.getenv("FAIL_VERIFY"):\n'
            ' sys.exit(1)\n')
        scripts = {
            'curl': '#!/bin/bash\nprintf MZ > "${@: -1}"\n',
            'systemctl': '#!/bin/sh\nexit 0\n',
            'systemd-run': '#!/bin/sh\nprintf "%s\\n" "$@" > "$(dirname "$0")/../service-args"\n',
            'sleep': '#!/bin/sh\nexit 0\n',
            'mv': '#!/bin/bash\nif [ "${FAIL_PROMOTE:-}" = 1 ] && [[ "$1" == */archive/update-*/app ]]; then exit 1; fi\nexec /usr/bin/mv "$@"\n',
        }
        for name, content in scripts.items():
            path = root / 'fakebin' / name
            path.write_text(content)
            path.chmod(0o755)
        (root / 'shims').mkdir()
        (root / 'shims/build.sh').write_text('#!/bin/sh\ntouch "$OUT_DIR/sprkenv.dll" "$OUT_DIR/sprkiphl.dll"\n')
        (root / 'shims/build.sh').chmod(0o755)
        (root / 'shims/patch-foundation.py').write_text(
            'import os, pathlib\n'
            'if "SPARK_ROOT" in os.environ: (pathlib.Path(os.environ["SPARK_ROOT"]) / "Foundation.original.dll").write_text("new foundation")\n')
        (root / 'shims/patch-iphlpapi.py').write_text('')
        (root / 'run-spark.sh').write_text('#!/bin/sh\nif [ "${SPARK_WINESERVER:-}" = 1 ] && [ "$1" = -k ]; then exit 1; fi\nexit 0\n')
        (root / 'run-spark.sh').chmod(0o755)
        (root / 'bin/spark').write_text('#!/bin/sh\nprintf \'{"accounts": []}\\n\'\n')
        (root / 'bin/spark').chmod(0o755)
        return root, env

    def test_success_preserves_state_and_previous_app(self):
        with tempfile.TemporaryDirectory() as directory:
            root, env = self.prepared_fixture(directory)
            result = self.run_script(root, env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / 'app/new').exists())
            backup = next((root / 'archive').glob('pre-update-*'))
            self.assertEqual((backup / 'app/original').read_text(), 'keep')
            self.assertEqual((root / 'prefix/state').read_text(), 'original state')
            self.assertEqual((backup / 'prefix/state').read_text(), 'original state')
            self.assertEqual((root / 'Foundation.original.dll').read_text(), 'new foundation')
            stage = next((root / 'archive').glob('update-*'))
            self.assertEqual((root / 'prune.args').read_text(), f'{root}/archive {backup} {stage} 1')

    def test_restart_passes_display_settings_to_the_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root, env = self.prepared_fixture(directory)
            result = self.run_script(root, dict(env, SPARK_SCALE='1.25', HYPRLAND_INSTANCE_SIGNATURE='test'))
            self.assertEqual(result.returncode, 0, result.stderr)
            args = (root / 'service-args').read_text().splitlines()
            self.assertIn('--setenv=SPARK_SCALE=1.25', args)
            self.assertIn('--setenv=HYPRLAND_INSTANCE_SIGNATURE=test', args)

    def test_extraction_failure_stops_before_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            root, env = self.prepared_fixture(directory)
            result = self.run_script(root, dict(env, FAIL_EXTRACT='1'))
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('Spark will stop', result.stdout)
            self.assertTrue((root / 'app/original').exists())

    def test_failed_startup_keeps_all_backups(self):
        with tempfile.TemporaryDirectory() as directory:
            root, env = self.prepared_fixture(directory)
            result = self.run_script(root, dict(env, FAIL_STARTUP='1'))
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / 'prune.args').exists())
            self.assertTrue((root / 'app/new').exists())

    def test_invalid_keep_setting_is_rejected_before_download(self):
        for keep in ('0', 'two', '-1', '01'):
            with self.subTest(keep=keep), tempfile.TemporaryDirectory() as directory:
                root, env = self.fixture(directory)
                (root / 'spark.local.env').write_text(f'SPARK_KEEP_BACKUPS={keep!r}\n')
                result = self.run_script(root, env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('SPARK_KEEP_BACKUPS', result.stderr)
                self.assertFalse((root / 'archive').exists())

    def test_failed_promotion_and_live_check_restore_previous_app(self):
        for failure in ('FAIL_PROMOTE', 'FAIL_VERIFY'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root, env = self.prepared_fixture(directory)
                result = self.run_script(root, dict(env, **{failure: '1'}))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((root / 'app/original').read_text(), 'keep')
                self.assertEqual((root / 'Foundation.original.dll').read_text(), 'old foundation')
                self.assertEqual((root / 'prefix/state').read_text(), 'original state')
                self.assertIn('previous application was restored', result.stderr)

    def test_current_version_does_not_download_or_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            root, env = self.fixture(directory, available=False)
            result = self.run_script(root, env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('is current', result.stdout)
            self.assertEqual(list((root / 'archive').iterdir()), [])

    def test_download_failure_preserves_app(self):
        with tempfile.TemporaryDirectory() as directory:
            root, env = self.fixture(directory)
            curl = root / 'fakebin/curl'
            curl.write_text('#!/bin/sh\nexit 22\n')
            curl.chmod(0o755)
            result = self.run_script(root, env)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((root / 'app/original').read_text(), 'keep')
            self.assertNotIn('Spark will stop', result.stdout)

    def test_custom_app_is_rejected_before_download(self):
        with tempfile.TemporaryDirectory() as directory:
            root, env = self.fixture(directory)
            (root / 'spark.local.env').write_text('SPARK_APP=/different/app\n')
            result = self.run_script(root, env)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('repository app and prefix', result.stderr)
            self.assertFalse((root / 'archive').exists())
