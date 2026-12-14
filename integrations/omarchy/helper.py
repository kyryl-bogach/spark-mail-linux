#!/usr/bin/env python3
"""Read the Spark inbox without persistent email data."""
from contextlib import closing
import fcntl
import hashlib
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import re
import signal
import sqlite3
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


def update_available():
    result = subprocess.check_output([str(ROOT / 'update-spark.sh'), '--check'],
                                     stderr=subprocess.DEVNULL, timeout=50)
    return json.loads(result)['available'] is True


def open_update():
    # Pass the repository path as an argument, never as shell source.
    # Close the terminal on success. Keep it open on failure so the error stays visible.
    subprocess.run(['xdg-terminal-exec', '--title=Spark update', '-e', 'bash', '-c',
                    '"$1" && exit; result=$?; printf "\nPress Enter to close.\n"; read -r; exit "$result"',
                    'spark-update', str(ROOT / 'update-spark.sh')], check=True)


def spark_prefix():
    """Find this installation even when Spark has closed its window to the tray."""
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            command = path.read_bytes().split(b'\0')
            if (command[0].replace(b'\\', b'/').split(b'/')[-1].lower() != b'spark desktop.exe'
                    or any(arg.startswith(b'--type=') for arg in command)):
                continue
            environment = (path.parent / 'environ').read_bytes().split(b'\0')
            if os.fsencode('SPARK_ROOT=' + str(ROOT)) not in environment:
                continue
            for item in environment:
                if item.startswith(b'WINEPREFIX=/'):
                    return Path(os.fsdecode(item.removeprefix(b'WINEPREFIX=')))
        except OSError:
            continue
    return None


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


def meeting_link(value):
    """Accept an entire HTTPS URL with a DNS host, never a link embedded in prose."""
    if not isinstance(value, str) or len(value) > 8192 or re.search(r'[\s\\\x00-\x1f\x7f]', value):
        return '', ''
    try:
        url = urlsplit(value)
    except ValueError:
        return '', ''
    if url.scheme != 'https' or not re.fullmatch(
            r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?::443)?',
            url.netloc, re.ASCII | re.IGNORECASE):
        return '', ''
    host = url.hostname
    for domain, label in (('meet.google.com', 'Google Meet'), ('zoom.us', 'Zoom'),
                          ('teams.microsoft.com', 'Microsoft Teams'), ('teams.live.com', 'Microsoft Teams')):
        if host == domain or host.endswith('.' + domain):
            return value, label
    return value, host


def event_location(row):
    location = row.get('location')
    location = location.strip() if isinstance(location, str) else ''
    link, provider = meeting_link(row.get('conference_url'))
    if not link:
        link, provider = meeting_link(location)
    if re.match(r'[a-z][a-z0-9+.-]*://', location, re.IGNORECASE) or location == provider:
        location = ''
    return location[:256], link, provider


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
            location, link, provider = event_location(row)
            events.append({'title': row['title'][:256], 'day': day.isoformat(),
                           'start_ms': start_ms, 'end_ms': end_ms, 'location': location,
                           'meeting_url': link, 'provider': provider})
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


def inbox_members(db, account, conversation):
    return dict(db.execute(
        'SELECT pk, unseen FROM messages WHERE accountPk=? AND conversationPk=? AND inInbox=1',
        (account, conversation)))


def snapshot(ids):
    return hashlib.sha256(','.join(map(str, sorted(ids))).encode()).hexdigest()


def group_rows(db, rows, groups):
    for row in rows:
        key = db.execute('SELECT accountPk, conversationPk FROM messages WHERE pk=? AND inInbox=1',
                         (int(row['id']),)).fetchone() if db else None
        if not key or not all(type(value) is int and value > 0 for value in key):
            groups.setdefault(row['id'], row)
            continue
        if key in groups:
            groups[key]['unread'] |= row['unread']
            continue
        members = inbox_members(db, *key)
        if int(row['id']) in members:
            row.update(count=len(members), snapshot=snapshot(members))
            row['unread'] = row.get('unread', False) or any(members.values())
        groups[key] = row


def inbox(page=1, unread=False):
    # Spark pages messages. Count distinct conversations before slicing the requested page.
    groups = {}
    limit = page * PAGE_SIZE
    batch = 25
    number = 1
    page_starts = set()
    prefix = spark_prefix()
    try:
        db = message_database(prefix) if prefix else None
    except (OSError, sqlite3.Error, ValueError):
        db = None
    try:
        while len(groups) <= limit:
            args = ['emails', '--json', '--page-size', str(batch), '--page', str(number)]
            if unread:
                args += ['--filter', 'is:unread']
            status, output = run_cli(*args)
            if status != 'ok':
                return {'status': status, 'emails': []}
            data = json.loads(output)
            rows = parse_emails(data)
            more = data.get('page', {}).get('has_more', False)
            if not isinstance(more, bool) or len(rows) > batch or (more and not rows):
                raise ValueError('Unsupported page')
            if rows and rows[0]['id'] in page_starts:
                raise ValueError('Repeated page')
            group_rows(db, rows, groups)
            if not more:
                break
            page_starts.add(rows[0]['id'])
            number += 1
    except (AttributeError, ValueError, sqlite3.Error):
        return {'status': 'invalidMail', 'emails': []}
    finally:
        if db is not None:
            db.close()
    rows = list(groups.values())[limit - PAGE_SIZE:limit]
    more = len(groups) > limit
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
    elif not spark_prefix():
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


def helper_environment():
    return dict(os.environ, SPARK_ROOT=str(ROOT), SPARK_DEBUG='-all',
                SPARK_NOTIFY='0', SPARK_CLOSE_TRAY='0', SPARK_IMAGE_BRIDGE='0')


def forward_desktop(*arguments):
    """Forward a desktop action without additional background helpers."""
    env = helper_environment()
    subprocess.run([str(ROOT / 'run-spark.sh'), *arguments], env=env,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True, timeout=30)


def validate_message_id(message_id):
    if not re.fullmatch(r'[1-9][0-9]{0,18}', message_id) or int(message_id) >= 2**63:
        raise ValueError('Unsupported message ID')


def read_thread(message_id):
    validate_message_id(message_id)
    status, output = run_cli('thread', message_id, '--json')
    if status != 'ok':
        raise subprocess.SubprocessError('Spark did not return the thread')
    thread = json.loads(output)
    link = thread.get('link') if isinstance(thread, dict) else None
    if not isinstance(link, str) or len(link) > 8192 or not re.fullmatch(
            r'https://sparkmailapp\.com/dpl/bl\?[^\s#\x00-\x1f]+', link):
        raise ValueError('Unsupported Spark link')
    return thread


def open_email(message_id):
    thread = read_thread(message_id)
    forward_desktop('--win-open-url', thread['link'])
    for _ in range(20):
        client = spark_window()
        if client:
            focus_window(client['address'], client.get('workspace', {}).get('name') == 'spark-background')
            return
        time.sleep(0.25)
    raise subprocess.SubprocessError('Spark window did not appear')


def message_database(prefix):
    database, = prefix.glob('drive_c/users/*/AppData/Local/Spark Desktop/core-data/databases/messages.sqlite')
    return sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=1)


class ThreadNotReady(Exception):
    """The native helper stopped before invoking Done."""


def mark_done(message_id, expected=None):
    """Use Spark's desktop action. Never retry a click with an uncertain result."""
    validate_message_id(message_id)
    exe = ROOT / '.build/thread-done.exe.so'
    prefix = spark_prefix()
    if update_busy() or not prefix or not exe.is_file():
        raise subprocess.SubprocessError('Desktop action unavailable')
    thread = read_thread(message_id)
    messages = json_rows(thread, 'messages')
    thread_ids = {m['id'] for m in messages if type(m.get('id')) is int}
    if len(thread_ids) != len(messages):
        raise ValueError('Invalid thread IDs')
    message, = [m for m in messages if m['id'] == int(message_id)]
    person, = json_rows(message, 'from')
    subject = thread['subject']
    sender = person.get('name') or person['email']
    for value in (subject, sender):
        if not isinstance(value, str) or not value.strip() or len(value) > 1023 or re.search(r'[\r\n\x00]', value):
            raise ValueError('Missing or ambiguous header')
    with closing(message_database(prefix)) as db:
        # A reply can have a different subject from the title in the thread toolbar.
        selected = db.execute('SELECT subject, accountPk, conversationPk FROM messages WHERE pk=? AND inInbox=1',
                              (int(message_id),)).fetchone()
        if not selected or selected[0] != message['subject'] or not all(selected[1:]):
            raise ValueError('Stale message or missing conversation')
        account, conversation = selected[1:]
        members = set(inbox_members(db, account, conversation))
        if (int(message_id) not in members or not members <= thread_ids or
                (expected is not None and snapshot(members) != expected)):
            raise ValueError('Conversation changed')
        matches = db.execute('SELECT pk FROM messages WHERE inInbox=1 AND subject IN (?, ?)',
                             (subject, message['subject']))
        if any(pk not in members for pk, in matches):
            raise ValueError('Another inbox thread has the same subject')
        # Leave Spark on its workspace. Only an explicit Open should move or focus it.
        forward_desktop('--win-open-url', thread['link'])
        env = helper_environment()
        env['SPARK_EXE'] = str(exe)
        result = subprocess.run([str(ROOT / 'run-spark.sh'), '--click'], env=env,
                                input=f'{subject}\n{sender}\n'.encode(), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=12)
        if result.returncode == 3:
            raise ThreadNotReady()
        result.check_returncode()
        for _ in range(20):
            if not inbox_members(db, account, conversation) and all(
                    db.execute('SELECT inInbox FROM messages WHERE pk=?', (pk,)).fetchone() == (0,)
                    for pk in members):
                return
            time.sleep(0.2)
        raise subprocess.SubprocessError('Cannot confirm Done')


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
        if sys.argv[1:] == ['check-update']:
            print(json.dumps(update_available()))
        elif sys.argv[1:] == ['update']:
            open_update()
        elif sys.argv[1:] == ['open']:
            open_spark()
        elif sys.argv[1:] == ['open-calendar']:
            open_calendar()
        elif len(sys.argv) == 4 and sys.argv[1] == 'done':
            try:
                with (ROOT / 'tmp/thread-done.lock').open('a') as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    mark_done(sys.argv[2], sys.argv[3])
            except (BlockingIOError, ValueError):
                sys.exit(4)
        elif len(sys.argv) == 3 and sys.argv[1] == 'open-email':
            open_email(sys.argv[2])
        elif sys.argv[1:2] in (['list'], ['mail']):
            page, mode = sys.argv[2:] or ('1', 'all')
            if not re.fullmatch(r'[1-9][0-9]{0,5}', page) or mode not in ('all', 'unread'):
                raise ValueError('Invalid page')
            print(json.dumps(overview(page=int(page), unread=mode == 'unread', mail_only=sys.argv[1] == 'mail')))
        else:
            sys.exit('usage: helper.py list|open|open-calendar|open-email <id>|done <id> <snapshot>|check-update|update')
    except ThreadNotReady:
        sys.exit(3)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError):
        if sys.argv[1:2] in (['list'], ['mail']):
            print(json.dumps({'status': 'invalidMail', 'emails': [], 'events_status': 'invalidCalendar', 'events': []}))
        else:
            sys.exit(1)
