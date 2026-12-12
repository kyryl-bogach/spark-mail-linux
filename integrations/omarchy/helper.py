#!/usr/bin/env python3
"""Read the Spark inbox without persistent email data."""
import fcntl
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
PAGE_SIZE = 5
MAX_EVENTS = 200


def update_busy():
    try:
        with (ROOT / 'tmp/update.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def open_update():
    # Pass the repository path as an argument, never as shell source.
    # Close the terminal on success. Keep it open on failure so the error stays visible.
    subprocess.run(['xdg-terminal-exec', '--title=Spark update', '-e', 'bash', '-c',
                    '"$1" && exit; result=$?; printf "\nPress Enter to close.\n"; read -r; exit "$result"',
                    'spark-update', str(ROOT / 'update-spark.sh')], check=True)


def spark_running():
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            command = path.read_bytes().split(b'\0')
            if (command[0].replace(b'\\', b'/').split(b'/')[-1].lower() != b'spark desktop.exe'
                    or any(arg.startswith(b'--type=') for arg in command)):
                continue
            environment = (path.parent / 'environ').read_bytes().split(b'\0')
            if os.fsencode('SPARK_ROOT=' + str(ROOT)) in environment:
                return True
        except OSError:
            continue
    return False


def json_rows(output, key):
    try:
        rows = (json.loads(output) if isinstance(output, str) else output)[key]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError('Unsupported rows')
        return rows
    except (KeyError, TypeError, ValueError):
        raise ValueError('Unsupported CLI output') from None


def parse_emails(output):
    """Read full email metadata without fixed-column truncation."""
    try:
        emails = []
        for row in json_rows(output, 'emails'):
            if type(row['id']) is not int or not 1 <= row['id'] < 2**63:
                raise ValueError('Unsupported message ID')
            sender = ', '.join(person.get('name') or person['email'] for person in row['from'])
            flags = row.get('flags', [])
            subject = row.get('subject') or ''
            if not isinstance(flags, list) or not isinstance(subject, str):
                raise ValueError('Unsupported email metadata')
            emails.append({'id': str(row['id']), 'sender': sender[:256], 'subject': subject[:512],
                           'unread': 'unread' in flags,
                           'date_ms': int(datetime.fromisoformat(row['date']).timestamp() * 1000)})
        return emails
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        raise ValueError('Unsupported email output') from None


def event_location(row):
    """Show the stated location or the conference provider."""
    location = row.get('location')
    location = location.strip() if isinstance(location, str) else ''
    conference = row.get('conference_url')
    candidate = location or (conference.strip() if isinstance(conference, str) else '')
    try:
        url = urlsplit(candidate)
        host = url.hostname if url.scheme in {'http', 'https'} else None
    except ValueError:
        host = None
    if host:
        for domain, label in (('meet.google.com', 'Google Meet'), ('zoom.us', 'Zoom'),
                              ('teams.microsoft.com', 'Microsoft Teams'), ('teams.live.com', 'Microsoft Teams')):
            if host == domain or host.endswith('.' + domain):
                return label
        return None
    return location[:256]


def parse_events(output):
    """Use one calendar model for the popup and indicator."""
    try:
        events = []
        for row in json_rows(output, 'events'):
            if not isinstance(row['all_day'], bool) or not isinstance(row['id'], str) or not row['id']:
                raise ValueError('Unsupported event')
            if not isinstance(row['title'], str):
                raise ValueError('Unsupported title')
            if row.get('attending_status') in {'declined', 'no'}:
                continue
            start = datetime.fromisoformat(row['start'])
            if row['all_day']:
                day = start.astimezone().date() if start.tzinfo is not None else start.date()
                start_ms = end_ms = None
            else:
                end = datetime.fromisoformat(row['end'])
                if start.tzinfo is None or end.tzinfo is None:
                    raise ValueError('Calendar times need an offset')
                start, end = start.astimezone(), end.astimezone()
                day = start.date()
                start_ms = int(start.timestamp() * 1000)
                end_ms = int(end.timestamp() * 1000)
            location = event_location(row)
            events.append({'title': row['title'][:256], 'day': day.isoformat(),
                           'online': location is None, 'start_ms': start_ms, 'end_ms': end_ms,
                           'location': location or ''})
        return sorted(events, key=lambda event: (event['day'], event['start_ms'] or 0))
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        raise ValueError('Unsupported calendar output') from None


def run_cli(*arguments):
    process = subprocess.Popen([str(ROOT / 'bin/spark'), *arguments], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True, start_new_session=True)
    try:
        output, _ = process.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
        return 'timeout', ''
    if process.returncode or len(output) > 8 * 1024 * 1024:
        return 'error', ''
    return 'ok', output


def inbox(page=1, unread=False):
    args = ['emails', '--json', '--page-size', str(PAGE_SIZE), '--page', str(page)]
    if unread:
        args += ['--filter', 'is:unread']
    status, output = run_cli(*args)
    if status != 'ok':
        return {'status': status, 'emails': []}
    try:
        data = json.loads(output)
        rows = parse_emails(data)
        more = data.get('page', {}).get('has_more', False)
        if not isinstance(more, bool) or len(rows) > PAGE_SIZE or (more and not rows):
            raise ValueError('Unsupported page')
    except (AttributeError, ValueError):
        return {'status': 'invalidMail', 'emails': []}
    if not rows:
        status, output = run_cli('accounts', '--json')
        if status != 'ok':
            return {'status': 'timeout' if status == 'timeout' else 'accountError', 'emails': []}
        try:
            if not json_rows(output, 'accounts'):
                return {'status': 'noAccounts', 'emails': []}
        except ValueError:
            return {'status': 'accountError', 'emails': []}
    return {'status': 'ok' if rows else 'emptyMail', 'emails': rows, 'has_more': more}


def read_calendar(now):
    # Include the next day across the week boundary for the calendar indicator.
    today = now.date()
    end = today + timedelta(days=max(7 - today.weekday(), 2))
    status, output = run_cli('events', '--start', now.strftime('%Y-%m-%dT%H:%M'), '--end', end.isoformat(), '--json')
    if status != 'ok':
        return status, []
    try:
        return 'ok', parse_events(output)
    except ValueError:
        return 'invalid', []


def overview(now=None, page=1, unread=False, mail_only=False):
    if update_busy():
        state = 'updating'
    elif not spark_running():
        state = 'closed'
    else:
        state = None
    if state:
        return {'status': state, 'emails': [], 'events_status': state, 'events': []}

    result = inbox(page, unread)
    if result['status'] in ('noAccounts', 'accountError', 'error'):
        result.update(events_status=result['status'], events=[])
    elif not mail_only:
        status, rows = read_calendar((now or datetime.now()).astimezone())
        if status == 'ok':
            result.update(events_status='ok' if rows else 'emptyCalendar', events=rows[:MAX_EVENTS])
        else:
            result.update(events_status='timeout' if status == 'timeout' else 'invalidCalendar', events=[])
    return result


def forward_desktop(*arguments):
    """Forward a desktop action without additional background helpers."""
    env = dict(os.environ, SPARK_ROOT=str(ROOT), SPARK_DEBUG='-all',
               SPARK_NOTIFY='0', SPARK_CLOSE_TRAY='0', SPARK_IMAGE_BRIDGE='0')
    subprocess.run([str(ROOT / 'run-spark.sh'), *arguments], env=env,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True, timeout=30)


def open_email(message_id):
    """Open a thread in the running app through its Spark deep link."""
    if not re.fullmatch(r'[1-9][0-9]{0,18}', message_id):
        raise ValueError('Unsupported message ID')
    status, output = run_cli('thread', message_id, '--json')
    if status != 'ok':
        raise subprocess.SubprocessError('Spark did not return the thread')
    thread = json.loads(output)
    link = thread.get('link') if isinstance(thread, dict) else None
    if not isinstance(link, str) or len(link) > 8192 or not re.fullmatch(
            r'https://sparkmailapp\.com/dpl/bl\?[^\s#\x00-\x1f]+', link):
        raise ValueError('Unsupported Spark link')
    forward_desktop('--win-open-url', link)
    for _ in range(20):
        client = spark_window()
        if client:
            focus_window(client['address'], client.get('workspace', {}).get('name') == 'spark-background')
            return
        time.sleep(0.25)
    raise subprocess.SubprocessError('Spark window did not appear')


def focus_window(address, from_background=False):
    """Focus a window, and move it from the startup workspace when needed."""
    if not re.fullmatch(r'0x[0-9a-fA-F]+', address):
        raise ValueError('Unsupported Hyprland window address')
    options = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'timeout': 5}
    if from_background:
        active = json.loads(subprocess.check_output(['hyprctl', 'activeworkspace', '-j'], timeout=5))
        workspace = active['id']
        if not isinstance(workspace, int) or workspace < 1:
            raise ValueError('No active regular workspace')
        move = (f'hl.dsp.window.move({{ workspace = "{workspace}", follow = false, '
                f'window = "address:{address}" }})')
        subprocess.run(['hyprctl', 'dispatch', move], check=True, **options)
    lua = f'hl.dsp.focus({{ window = "address:{address}" }})'
    process = subprocess.run(['hyprctl', 'dispatch', lua], **options)
    if process.returncode:
        subprocess.run(['hyprctl', 'dispatch', 'focuswindow', 'address:' + address],
                       check=True, **options)

    for _ in range(10):
        active = json.loads(subprocess.check_output(['hyprctl', 'activewindow', '-j'], timeout=2))
        if active.get('address') == address:
            return
        time.sleep(0.1)
    raise subprocess.SubprocessError('Spark did not receive focus')


def spark_window():
    clients = json.loads(subprocess.check_output(['hyprctl', 'clients', '-j'], timeout=5))
    for client in clients:
        if (client.get('class', '').lower() != 'spark desktop.exe' or not client.get('mapped')
                or client.get('hidden')):
            continue
        try:
            environment = Path('/proc', str(client['pid']), 'environ').read_bytes().split(b'\0')
        except OSError:
            continue
        if os.fsencode('SPARK_ROOT=' + str(ROOT)) not in environment:
            continue
        return client
    return None


def open_spark():
    client = spark_window()
    if client is None:
        subprocess.Popen([str(ROOT / 'run-spark.sh')], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        for _ in range(120):
            time.sleep(0.5)
            client = spark_window()
            if client is not None:
                break
        else:
            raise subprocess.SubprocessError('Spark window did not appear')
    focus_window(client['address'],
                 client.get('workspace', {}).get('name') == 'spark-background')


def open_calendar():
    """Open the calendar through Spark's Windows task action."""
    open_spark()
    forward_desktop('--dock-task-id=OPEN_CALENDAR_ACTION')


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['update']:
            open_update()
        elif sys.argv[1:] == ['open']:
            open_spark()
        elif sys.argv[1:] == ['open-calendar']:
            open_calendar()
        elif len(sys.argv) == 3 and sys.argv[1] == 'open-email':
            open_email(sys.argv[2])
        elif sys.argv[1:2] in (['list'], ['mail']):
            page, mode = sys.argv[2:] or ('1', 'all')
            if not re.fullmatch(r'[1-9][0-9]{0,5}', page) or mode not in ('all', 'unread'):
                raise ValueError('Invalid page')
            print(json.dumps(overview(page=int(page), unread=mode == 'unread', mail_only=sys.argv[1] == 'mail')))
        else:
            sys.exit('usage: helper.py list|open|open-calendar|open-email <id>|update')
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        if sys.argv[1:2] in (['list'], ['mail']):
            print(json.dumps({'status': 'invalidMail', 'emails': [], 'events_status': 'invalidCalendar', 'events': []}))
        else:
            sys.exit(1)
