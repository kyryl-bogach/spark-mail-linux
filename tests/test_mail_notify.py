import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]


def mail_notify_module():
    spec = importlib.util.spec_from_file_location(
        'mail_notify', ROOT / 'bin' / 'mail-notify.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MailNotifyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / 'messages.sqlite'
        connection = sqlite3.connect(self.database)
        connection.execute(
            'CREATE TABLE messages ('
            'pk INTEGER PRIMARY KEY, messageFromMailbox TEXT, subject TEXT, '
            'unseen INTEGER, inInbox INTEGER, inSent INTEGER)')
        connection.executemany(
            'INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?)', [
                (1, 'Old sender', 'Old subject', 1, 1, 0),
                (2, 'Seen sender', 'Seen subject', 0, 1, 0),
                (3, 'Sent sender', 'Sent subject', 1, 1, 1),
            ])
        connection.commit()
        connection.close()
        self.uri = f'file:{self.database}?mode=ro'

    def tearDown(self):
        self.temp.cleanup()

    def test_private_notification_omits_sender_and_subject_from_command(self):
        module = mail_notify_module()
        with mock.patch.dict(module.os.environ, SPARK_NOTIFY_PRIVATE='1'), \
                mock.patch.object(module.subprocess, 'run') as run:
            module.notify('Private sender', 'Private subject')
        self.assertEqual(run.call_args.args[0],
                         ['notify-send', '-a', 'Spark', '-i', 'mail-unread', '--', 'Spark', 'New mail'])

    def test_first_poll_adopts_existing_max_without_notifications(self):
        module = mail_notify_module()
        with mock.patch.object(module, 'notify') as notify:
            state = module.poll(self.uri, -1, {})
        self.assertEqual(state, (3, {}))
        notify.assert_not_called()

    def test_poll_notifies_only_new_unseen_inbox_messages(self):
        module = mail_notify_module()
        connection = sqlite3.connect(self.database)
        connection.executemany(
            'INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?)', [
                (4, 'Inbox sender', 'Inbox subject', 1, 1, 0),
                (5, 'Read sender', 'Read subject', 0, 1, 0),
                (6, 'Archive sender', 'Archive subject', 1, 0, 0),
            ])
        connection.commit()
        connection.close()

        with mock.patch.object(module, 'notify') as notify:
            mark, pending = module.poll(self.uri, 3, {})

        self.assertEqual(mark, 6)
        self.assertEqual(set(pending), {5, 6})
        notify.assert_called_once_with('Inbox sender', 'Inbox subject')

    def test_delayed_flags_survive_a_later_notification_and_restart(self):
        module = mail_notify_module()
        module.STATE = str(Path(self.temp.name) / 'mail-notify.state')
        con = sqlite3.connect(self.database)
        self.addCleanup(con.close)
        con.execute("INSERT INTO messages VALUES (4, 'A', 'first', 0, 0, 0), (5, 'B', 'second', 1, 1, 0)")
        con.commit()
        with mock.patch.object(module, 'notify') as notify:
            state = module.poll(self.uri, 3, {})
            notify.assert_called_once_with('B', 'second')
            module.write_state(self.uri, *state)
            con.execute('UPDATE messages SET unseen=1, inInbox=1 WHERE pk=4')
            con.commit()
            state = module.poll(self.uri, *module.read_state(self.uri))
            self.assertEqual(state, (5, {}))
            module.poll(self.uri, *state)
            self.assertEqual(notify.call_args_list, [mock.call('B', 'second'), mock.call('A', 'first')])

    def test_retries_are_bounded_and_skip_sent_messages(self):
        module = mail_notify_module()
        with mock.patch.object(module, 'notify'):
            self.assertEqual(module.poll(self.uri, 0, {}), (3, {2: module.RECHECK_POLLS}))
        module.MAX_PENDING = 1
        con = sqlite3.connect(self.database)
        self.addCleanup(con.close)
        con.execute('INSERT INTO messages VALUES (4, NULL, NULL, 0, 0, 0)')
        con.commit()
        with mock.patch.object(module, 'notify') as notify:
            state = module.poll(self.uri, 0, {})
            self.assertEqual(state, (4, {4: module.RECHECK_POLLS}))
            for _ in range(module.RECHECK_POLLS):
                state = module.poll(self.uri, *state)
            self.assertEqual(state, (4, {}))
            notify.assert_called_once()

    def test_busy_database_preserves_retries(self):
        module = mail_notify_module()
        with mock.patch.object(module.sqlite3, 'connect', side_effect=sqlite3.OperationalError):
            self.assertEqual(module.poll(self.uri, 3, {2: 1}), (3, {2: 1}))

    def test_legacy_state_does_not_replay_notifications(self):
        module = mail_notify_module()
        module.STATE = str(Path(self.temp.name) / 'mail-notify.state')
        Path(module.STATE).write_text('{"database": "db", "mark": 42}')
        self.assertEqual(module.read_state('db'), (42, {}))

    def test_state_is_scoped_to_database(self):
        module = mail_notify_module()
        module.STATE = str(Path(self.temp.name) / 'mail-notify.state')
        first_database = 'file:/prefix-one/messages.sqlite?mode=ro'
        second_database = 'file:/prefix-two/messages.sqlite?mode=ro'

        module.write_state(first_database, 42, {41: 2})

        self.assertEqual(module.read_state(first_database), (42, {41: 2}))
        self.assertEqual(module.read_state(second_database), (-1, {}))

        Path(module.STATE).write_text('42')
        self.assertEqual(module.read_state(first_database), (-1, {}))


if __name__ == '__main__':
    unittest.main()
