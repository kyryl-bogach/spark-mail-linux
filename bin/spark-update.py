#!/usr/bin/env python3
"""Read release metadata and validate an extracted Spark update."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET

FEED = 'https://downloads.sparkmailapp.com/Spark3/win/dist/appcast.xml'
NOTES = 'https://sparkmailapp.com/spark3/win/changelog'
NS = '{http://www.andymatuschak.org/xml-namespaces/sparkle}'
PACKAGE = 'resources/app.asar.unpacked/node_modules/@readdle/sparkcore-win'
CORE = f'{PACKAGE}/bin/Release/SparkCore.bundle'
APP_FILES = ('Spark Desktop.exe', 'resources.pak', 'snapshot_blob.bin', 'v8_context_snapshot.bin')
# Match only the directories that update-spark.sh creates with mktemp.
UPDATER_DIRS = {kind: re.compile(kind + r'-\d+\.\d+\.\d+\.\d+-[A-Za-z0-9]{6}')
                for kind in ('pre-update', 'update')}


def version_key(version):
    if not re.fullmatch(r'\d+\.\d+\.\d+\.\d+', version):
        raise ValueError('Unsupported Spark version')
    return tuple(map(int, version.split('.')))


def installed_version(app):
    with (Path(app) / 'resources/app.asar').open('rb') as stream:
        header = struct.unpack('<4I', stream.read(16))
        if not 0 < header[3] < 32 * 1024 * 1024:
            raise ValueError('Unsupported ASAR header')
        tree = json.loads(stream.read(header[3]))
        entry = tree['files']['dist']['files']['config']['files']['default.json']
        if entry.get('unpacked') or not 0 < entry['size'] < 1024 * 1024:
            raise ValueError('Unsupported Spark configuration')
        stream.seek(8 + header[1] + int(entry['offset']))
        version = json.loads(stream.read(entry['size']))['fullVersion']
        version_key(version)
        return version


def fetch(url):
    with urllib.request.urlopen(url, timeout=20) as response:
        if not response.url.startswith('https://'):
            raise ValueError('Insecure release redirect')
        data = response.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError('Release metadata is too large')
        return data


def release(data):
    candidates = []
    for item in ET.fromstring(data).findall('./channel/item'):
        enclosure = item.find('enclosure')
        if enclosure is None:
            continue
        version = enclosure.get(NS + 'version', '')
        key = version_key(version)
        url = f'https://downloads.sparkmailapp.com/Spark3/win/dist/{version}/Spark.exe'
        if enclosure.get('url') != url:
            raise ValueError('Unexpected installer URL')
        size = int(enclosure.get('length', '0'))
        if size <= 0:
            raise ValueError('Missing installer size')
        candidates.append((key, dict(version=version, url=url, size=size,
                                     date=item.findtext('pubDate', ''))))
    if not candidates:
        raise ValueError('No Windows release in the update feed')
    return max(candidates, key=lambda row: row[0])[1]


def check(app):
    current = installed_version(app)
    latest = release(fetch(FEED))
    # The release page currently has a DMG typo. The Windows feed supplies the URL.
    # Readdle can ship a rebuild without an update to the notes, so ignore the build number.
    release_version = latest['version'].rsplit('.', 1)[0]
    notes = fetch(NOTES).decode('utf-8')
    if not re.search(r'Version\s+' + re.escape(release_version) + r'(?!\d)', notes):
        raise ValueError('The release notes do not confirm the feed version')
    return dict(latest, installed=current,
                available=version_key(latest['version']) > version_key(current))


def installer_entries(installer):
    with Path(installer).open('rb') as stream:
        if stream.read(2) != b'MZ':
            raise ValueError('The installer is not a Windows executable')
    manifest = subprocess.check_output(['bsdtar', '-tf', str(installer)], text=True)
    entries = []
    for entry in manifest.splitlines():
        name = entry.replace('\\', '/').removeprefix('./').rstrip('/')
        path = PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts or ':' in name:
            raise ValueError('Unsafe installer entry')
        if name:
            entries.append((entry, name))
    if not entries:
        raise ValueError('Empty installer manifest')
    return entries


def extract(installer, app):
    entries = installer_entries(installer)
    app = Path(app)
    app.mkdir(parents=True, exist_ok=True)
    if any(app.iterdir()):
        raise ValueError('Extract Spark into an empty directory')
    command = ['bsdtar', '-xf', str(installer), '-C', str(app)]
    subprocess.run(command, check=True)
    # libarchive can report success after it extracts only part of an NSIS archive.
    missing = [entry for entry, name in entries if not (app / name).exists()]
    if missing:
        print(f'Extraction missed {len(missing)} entries. Retrying once.', file=sys.stderr)
        with tempfile.NamedTemporaryFile(mode='w') as retry:
            retry.write('\n'.join(missing) + '\n')
            retry.flush()
            subprocess.run([*command, '-T', retry.name], check=True)
        if any(not (app / name).exists() for _, name in entries):
            raise ValueError('Extraction is incomplete after one recovery pass')
    require_files(app, *APP_FILES, f'{PACKAGE}/package.json')


def require_files(app, *names):
    for name in names:
        if not (app / name).is_file():
            raise ValueError(f'Missing application file: {name}')


def verify_imports(app):
    output = subprocess.check_output(['objdump', '-p', str(Path(app) / CORE / 'Foundation.dll')], text=True, stderr=subprocess.DEVNULL)
    for dll, expected in (('sprkenv.dll', {'GetProfilesDirectoryW', 'GetAllUsersProfileDirectoryW'}),
                          ('sprkiphl.dll', {'GetAdaptersAddresses'})):
        blocks = re.findall(r'DLL Name: ([^\n]+)\n(.*?)(?=DLL Name:|The Function Table|$)', output, re.S)
        block = next((body for name, body in blocks if name.strip() == dll), '')
        functions = set(re.findall(r'^\s+[0-9a-f]+\s+(?:<none>\s+)?[0-9a-f]+\s+(\w+)\s*$', block, re.M))
        if functions != expected:
            raise ValueError(f'Unexpected Foundation imports for {dll}')
        if not (Path(app) / dll).is_file():
            raise ValueError(f'Missing {dll}')
    if re.search(r'DLL Name: (?:USERENV|IPHLPAPI)\.dll', output, re.I):
        raise ValueError('Foundation still has unpatched imports')
    require_files(Path(app), *APP_FILES, f'{CORE}/spark.exe')


def is_helper(root, command):
    # The launcher runs python3 with the script as its first argument.
    return (len(command) > 1 and os.path.basename(command[0]) == b'python3' and
            command[1] in {os.fsencode(Path(root) / 'bin' / name) for name in
                           ('mail-notify.py', 'clipboard-image-watch.py', 'close-tray.py', 'display-scale.py')})


def is_main(command):
    return (command[0].replace(b'\\', b'/').split(b'/')[-1].lower() == b'spark desktop.exe'
            and not any(arg.startswith(b'--type=') for arg in command))


def owned_processes(root, prefix, proc=Path('/proc')):
    result = []
    for path in proc.glob('[0-9]*/environ'):
        try:
            env = path.read_bytes().split(b'\0')
            command = (path.parent / 'cmdline').read_bytes().split(b'\0')
            wine = (os.fsencode(f'SPARK_ROOT={root}') in env and
                    os.fsencode(f'WINEPREFIX={prefix}') in env)
            if wine or is_helper(root, command):
                result.append(int(path.parent.name))
        except (OSError, ValueError):
            continue
    return result


def stop_helpers(root, prefix):
    # The prefix server stops Wine. Stop only the host helpers here.
    for pid in owned_processes(root, prefix):
        try:
            command = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
            if is_helper(root, command):
                os.kill(pid, signal.SIGTERM)
        except (FileNotFoundError, ProcessLookupError):
            pass


def stop_main(root, prefix):
    for pid in owned_processes(root, prefix):
        try:
            command = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
            if is_main(command):
                os.kill(pid, signal.SIGTERM)
        except (FileNotFoundError, ProcessLookupError):
            pass
    for _ in range(100):
        active = False
        for pid in owned_processes(root, prefix):
            try:
                command = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
                active |= is_main(command)
            except FileNotFoundError:
                pass
        if not active:
            return
        time.sleep(0.1)
    raise ValueError('Spark did not stop. The application was not replaced.')


def wait_stopped(root, prefix):
    for attempt in range(100):
        remaining = owned_processes(root, prefix)
        if not remaining:
            return
        if attempt == 50:
            # Wine can leave a disconnected device process after its server exits.
            # Give only this installation's remaining processes a normal termination signal.
            for pid in remaining:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        time.sleep(0.1)
    raise ValueError('Spark processes remain active. The application was not replaced.')


def visible_desktops(root, prefix, proc=Path('/proc')):
    owned = set(owned_processes(root, prefix, proc))
    windows = json.loads(subprocess.check_output(['hyprctl', 'clients', '-j'], timeout=5))
    visible = set()
    for window in windows:
        pid = window.get('pid')
        if (pid not in owned or window.get('class', '').lower() != 'spark desktop.exe'
                or window.get('hidden') or not window.get('mapped')):
            continue
        process = proc / str(pid)
        try:
            command = (process / 'cmdline').read_bytes().split(b'\0')
            if is_main(command) and '/Foundation.dll' in (process / 'maps').read_text():
                visible.add(pid)
        except OSError:
            continue
    return visible


def startup(root, prefix, version, log=None):
    if installed_version(Path(root) / 'app') != version:
        raise ValueError('Installed version does not match the update')
    for _ in range(60):
        desktops = visible_desktops(root, prefix)
        runtime_version = log is None or (Path(log).is_file() and version in Path(log).read_text(errors='replace'))
        if desktops and runtime_version:
            time.sleep(2)
            if desktops & visible_desktops(root, prefix):
                return
        time.sleep(1)
    raise ValueError('Startup was not confirmed. Check the saved launch log.')


def complete_backup(path):
    # The updater moves the app last. A failed copy or a rollback leaves no app.
    return ((path / 'app/Spark Desktop.exe').is_file() and (path / 'prefix').is_dir()
            and (path / 'test-home').is_dir())


def prune(archive, backup, stage, keep):
    """Keep the current backup and update directory and the newest older ones, up to keep each."""
    if not (complete_backup(Path(backup)) and Path(stage).is_dir()):
        raise ValueError('The current backup or update directory is incomplete. No backups were removed.')
    removed = 0
    for kind, current in (('pre-update', Path(backup)), ('update', Path(stage))):
        # Never follow a symbolic link out of the archive.
        older = [path for path in Path(archive).iterdir()
                 if path != current and UPDATER_DIRS[kind].fullmatch(path.name)
                 and path.is_dir() and not path.is_symlink()]
        older.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        slots = int(keep) - 1
        for path in older:
            if slots and (kind == 'update' or complete_backup(path)):
                slots -= 1
                continue
            shutil.rmtree(path)
            removed += 1
    return removed


def doctor(root, app, prefix, wine):
    """Report only fixed labels, verified versions and check results."""
    failed = False

    def report(label, ok):
        nonlocal failed
        failed |= not ok
        print(f'{"OK" if ok else "FAIL"}  {label}')

    report('Wine executable', Path(wine).is_file() and os.access(wine, os.X_OK))
    report('Wine prefix', (Path(prefix) / 'system.reg').is_file())
    try:
        version = installed_version(app)
    except (OSError, ValueError, TypeError, KeyError, struct.error):
        report('Spark version', False)
    else:
        report(f'Spark {version}', True)
    try:
        verify_imports(app)
    except (OSError, ValueError, subprocess.SubprocessError):
        report('Application files and Foundation imports', False)
    else:
        report('Application files and Foundation imports', True)

    running = False
    for pid in owned_processes(root, prefix):
        try:
            if is_main(Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')):
                running = True
                break
        except OSError:
            continue
    report('Spark Desktop running in this prefix', running)
    if not running or failed:
        print('SKIP  Start a working Spark Desktop before the CLI checks.')
        return False

    if os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        try:
            visible = bool(visible_desktops(root, prefix))
        except (OSError, ValueError, subprocess.SubprocessError):
            visible = False
        report('Visible Spark window with Foundation loaded', visible)

    def cli(*args):
        try:
            return subprocess.check_output([str(Path(root) / 'bin/spark'), *args],
                                           timeout=20, text=True, stderr=subprocess.DEVNULL).strip()
        except (OSError, UnicodeError, subprocess.SubprocessError):
            return ''

    version = cli('--version')
    if re.fullmatch(r'\d+\.\d+\.\d+', version):
        report(f'Spark CLI {version}', True)
    else:
        report('Spark CLI version', False)
    try:
        accounts = json.loads(cli('accounts', '--json'))['accounts']
        shared = isinstance(accounts, list) and bool(accounts) and all(isinstance(row, dict) for row in accounts)
    except (KeyError, TypeError, ValueError):
        shared = False
    report('CLI access to a shared account', shared)
    return not failed


def main():
    command, *args = sys.argv[1:]
    if command == 'doctor':
        sys.exit(0 if doctor(*args) else 1)
    elif command == 'check':
        print(json.dumps(check(args[0])))
    elif command == 'version':
        print(installed_version(args[0]))
    elif command == 'extract':
        extract(*args)
    elif command == 'verify':
        verify_imports(args[0])
    elif command == 'startup':
        startup(*args)
    elif command == 'stop-helpers':
        stop_helpers(*args)
    elif command == 'stop-main':
        stop_main(*args)
    elif command == 'wait-stopped':
        wait_stopped(*args)
    elif command == 'prune':
        removed = prune(*args)
        if removed:
            print(f'Removed {removed} older backups and update directories from archive/.')
    else:
        raise ValueError('Unsupported update command')


if __name__ == '__main__':
    try:
        main()
    except ValueError as error:
        sys.exit(f'error: {error}')
    except (OSError, KeyError, TypeError, struct.error, ET.ParseError, subprocess.SubprocessError):
        sys.exit(f'error: Spark {sys.argv[1]} failed. No account data was printed.')
