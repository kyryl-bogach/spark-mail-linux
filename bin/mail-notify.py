#!/usr/bin/env python3
"""Bridge Spark's incoming mail to native Linux notifications.

Wine does not display Windows toast notifications, so Spark's new-mail alerts
vanish silently. Spark still writes every synced message to a local SQLite
database, so this watcher polls that database and calls notify-send.

run-spark.sh starts this watcher. A flock guard keeps the OAuth callback path,
which also runs run-spark.sh, from starting a second copy.
"""
from collections import deque
import fcntl
import glob
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time

ROOT = os.environ.get('SPARK_ROOT') or os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))
PREFIX = os.environ.get('SPARK_PREFIX') or os.path.join(ROOT, 'prefix')
STATE = os.path.join(ROOT, 'mail-notify.state')
LOCK = os.path.join(ROOT, 'mail-notify.lock')
POLL_SECONDS = int(os.environ.get('SPARK_POLL_SECONDS', '15'))

# Spark stores the database under the Wine user's AppData. The prefix user name
# follows the host user, so find it instead of hard-coding a name.
DB_GLOB = os.path.join(
    PREFIX, 'drive_c/users/*/AppData/Local/Spark Desktop'
            '/core-data/databases/messages.sqlite')

MATCH = 'unseen = 1 AND inInbox = 1 AND inSent = 0'
# Spark can set the inbox and unseen flags several polls after insertion.
RECHECK_POLLS = 4
MAX_PENDING = 128
MAX_PK = 'SELECT COALESCE(MAX(pk), 0) FROM messages'


def find_db():
    for path in sorted(glob.glob(DB_GLOB)):
        if os.sep + 'Public' + os.sep not in path:
            return 'file:' + path + '?mode=ro'
    return None


def read_state(database):
    try:
        with open(STATE) as f:
            state = json.load(f)
        if isinstance(state, dict) and state.get('database') == database:
            mark = int(state['mark'])
            pending = {int(pk): int(left) for pk, left in state.get('pending', {}).items()}
            if len(pending) <= MAX_PENDING and all(
                    0 < pk <= mark and 0 < left <= RECHECK_POLLS for pk, left in pending.items()):
                return mark, pending
    except (OSError, TypeError, ValueError, KeyError, AttributeError):
        pass
    return -1, {}  # new database: adopt the current maximum, notify nothing


def write_state(database, mark, pending):
    tmp = STATE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump({'database': database, 'mark': mark, 'pending': pending}, f)
        f.write('\n')
    os.replace(tmp, STATE)


def notify(sender, subject):
    if os.environ.get('SPARK_NOTIFY_PRIVATE') == '1':
        sender, subject = 'Spark', 'New mail'

    # '--' guards against a subject that starts with '-', which notify-send
    # would otherwise read as an option and reject.
    subprocess.run(['notify-send', '-a', 'Spark', '-i', 'mail-unread', '--',
                    sender or 'Spark', subject or '(no subject)'],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def poll(db, mark, pending):
    """Retry only recent unmatched rows. A delivered row leaves the retry set."""
    select = f'SELECT pk, messageFromMailbox, subject, {MATCH}, inSent FROM messages'
    query = f'{select} WHERE pk > ?'
    if pending:
        # The ranges are disjoint. An OR with ORDER BY can scan the entire mailbox.
        placeholders = ','.join('?' for _ in pending)
        query += f' UNION ALL {select} WHERE pk IN ({placeholders})'
    try:
        con = sqlite3.connect(db, uri=True, timeout=2)
        try:
            if mark < 0:
                return con.execute(MAX_PK).fetchone()[0], {}
            rows = con.execute(query + ' ORDER BY pk', (mark, *pending)).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return mark, pending  # A busy database does not consume a retry.

    retries = deque(maxlen=MAX_PENDING)
    for pk, sender, subject, matches, sent in rows:
        if matches:
            notify(sender, subject)
        elif not sent:
            left = pending[pk] - 1 if pk in pending else RECHECK_POLLS
            if left:
                retries.append((pk, left))
        mark = max(mark, pk)
    return mark, dict(retries)


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    lock = open(LOCK, 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # another watcher already holds the lock
    database = None
    state = (-1, {})
    while True:
        db = find_db()
        if db:
            if db != database:
                database = db
                state = read_state(database)
            new_state = poll(db, *state)
            if new_state != state:
                state = new_state
                write_state(database, *state)
        time.sleep(POLL_SECONDS)


if __name__ == '__main__':
    main()
