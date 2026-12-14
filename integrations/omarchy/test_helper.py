"""Check the Spark boundary with sample data and no mailbox writes."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest import mock
from helper import (
    ThreadNotReady, focus_window, group_rows, inbox, mark_done, open_calendar, open_email, open_spark,
    overview, parse_emails, parse_events,
)


def event(title='Design review', event_id='event-1', start='2026-10-06T15:00:00+02:00',
          end='2026-10-06T15:30:00+02:00', **extra):
    return dict(id=event_id, title=title, start=start, end=end, all_day=False,
                attending_status='accepted', **extra)


def calendar_output(*rows):
    return json.dumps({'events': list(rows)})


def email_output(**overrides):
    row = dict(id=42, account='a@example.test', date='2026-10-06T15:00:00+02:00',
               subject='Two  spaces', **{'from': [{'name': 'Renée Test', 'email': 'a@example.test'}]})
    row.update(overrides)
    return json.dumps({'emails': [row], 'page': {'has_more': False}})


class CalendarTests(unittest.TestCase):
    def setUp(self):
        previous = os.environ.get('TZ')
        os.environ['TZ'] = 'Europe/Madrid'
        time.tzset()
        def restore():
            if previous is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = previous
            time.tzset()
        self.addCleanup(restore)

    def test_json_preserves_titles_and_absolute_times(self):
        rows = parse_events(calendar_output(event(title='Review: <b>two  spaces</b>')))
        self.assertEqual(rows[0]['title'], 'Review: <b>two  spaces</b>')
        self.assertEqual(rows[0]['day'], '2026-10-06')
        self.assertEqual(rows[0]['end_ms'] - rows[0]['start_ms'], 30 * 60000)
        self.assertEqual(rows[0]['start_ms'], int(datetime(2026, 10, 6, 13, tzinfo=timezone.utc).timestamp() * 1000))

    def test_empty_and_invalid_results_are_distinct(self):
        self.assertEqual(parse_events(calendar_output()), [])
        for output in ('Access denied', '{"events":null}', calendar_output({'all_day': False}),
                       calendar_output(dict(event(), start='2026-10-06T15:00:00'))):
            with self.subTest(output=output), self.assertRaises(ValueError):
                parse_events(output)

    def test_declined_events_are_excluded(self):
        rows = [dict(event(), attending_status='declined'), dict(event(), attending_status='no')]
        self.assertEqual(parse_events(calendar_output(*rows)), [])

    def test_all_day_events_remain_visible_without_indicator_times(self):
        row = parse_events(calendar_output(dict(event(), all_day=True, start='2026-10-06')))[0]
        self.assertEqual(row['day'], '2026-10-06')
        self.assertIsNone(row['start_ms'])
        self.assertIsNone(row['end_ms'])

    def test_meeting_link_uses_conference_then_location(self):
        for url, provider in [('https://meet.google.com/abc-defg-hij?authuser=1', 'Google Meet'),
                              ('https://us02web.zoom.us/j/123?pwd=example', 'Zoom'),
                              ('https://teams.microsoft.com/l/meetup-join/19%3atest', 'Microsoft Teams'),
                              ('https://video.example.test/123#room', 'video.example.test'),
                              ('https://meet.google.com.example.test/123', 'meet.google.com.example.test')]:
            for field in ('conference_url', 'location'):
                with self.subTest(field=field, url=url):
                    row = parse_events(calendar_output(event(**{field: url})))[0]
                    self.assertEqual(row['meeting_url'], url)
                    self.assertEqual(row['provider'], provider)
                    self.assertEqual(row['location'], '')

    def test_hybrid_event_keeps_room_and_prefers_conference_link(self):
        url = 'https://meet.google.com/abc'
        for location, label in [(' Room 3 ', 'Room 3'), ('https://zoom.us/j/123', ''), (None, ''), (123, '')]:
            row = parse_events(calendar_output(event(location=location, conference_url=url)))[0]
            self.assertEqual((row['location'], row['provider'], row['meeting_url']), (label, 'Google Meet', url))

    def test_ignore_untrusted_links_and_free_text(self):
        for value in (None, 123, 'file:///tmp/file', 'javascript:alert(1)', 'http://example.test/a',
                      'https://[invalid', 'https://meet.google.com@other.test/abc',
                      'https://meet.google.com\\@other.test/', 'https://127.0.0.1/a',
                      'https://example.test:99999/a', 'https://example.test/a\nb',
                      'https://example.test/' + 'a' * 8192, 'Join at https://meet.google.com/abc'):
            row = parse_events(calendar_output(event(location=value, conference_url=value,
                                                      notes='https://meet.google.com/abc')))[0]
            self.assertEqual(row['meeting_url'], '')
            self.assertEqual(row['provider'], '')

    def test_all_day_utc_midnight_is_grouped_by_local_date(self):
        rows = [event(title='Thursday meeting', start='2026-10-08T15:00:00+02:00',
                      end='2026-10-08T15:30:00+02:00'),
                dict(event(title='Friday holiday'), all_day=True,
                     start='2026-10-08T22:00:00Z', end='2026-10-09T22:00:00Z')]
        parsed = parse_events(calendar_output(*rows))
        self.assertEqual(parsed[1]['day'], '2026-10-09')
        self.assertIsNone(parsed[1]['start_ms'])

    def test_all_day_dates_respect_offsets_and_preserve_date_only_values(self):
        cases = [('2026-10-08T22:00:00Z', '2026-10-09'),
                 ('2026-12-08T23:00:00Z', '2026-12-09'),
                 ('2026-10-09T00:00:00+02:00', '2026-10-09'),
                 ('2026-10-09T00:00:00+09:00', '2026-10-08'),
                 ('2026-10-09', '2026-10-09')]
        for start, expected in cases:
            with self.subTest(start=start):
                parsed = parse_events(calendar_output(dict(event(), all_day=True, start=start)))
                self.assertEqual(parsed[0]['day'], expected)
                self.assertIsNone(parsed[0]['start_ms'])

    def test_later_days_and_all_day_events_stay_in_order(self):
        rows = parse_events(calendar_output(
            event(title='Later', start='2026-10-07T00:05:00+02:00', end='2026-10-07T00:30:00+02:00'),
            dict(event(title='Today'), all_day=True)))
        self.assertEqual([row['title'] for row in rows], ['Today', 'Later'])
        self.assertIsNone(rows[0]['start_ms'])
        self.assertIsNotNone(rows[1]['start_ms'])

    def test_dst_fold_keeps_two_absolute_starts_distinct(self):
        rows = parse_events(calendar_output(
            event(start='2026-10-25T02:30:00+02:00', end='2026-10-25T02:45:00+02:00'),
            event(event_id='second', start='2026-10-25T02:30:00+01:00', end='2026-10-25T02:45:00+01:00')))
        self.assertEqual(rows[1]['start_ms'] - rows[0]['start_ms'], 3600000)
        self.assertEqual(rows[0]['day'], rows[1]['day'])


class InboxTests(unittest.TestCase):
    def test_full_metadata_preserves_unicode_spaces_and_large_ids(self):
        row = parse_emails(email_output(id=9007199254740993, subject='<b>Two  spaces</b>'))[0]
        self.assertEqual(row['id'], '9007199254740993')
        self.assertEqual(row['sender'], 'Renée Test')
        self.assertEqual(row['subject'], '<b>Two  spaces</b>')

    def test_empty_result_is_valid_and_errors_are_not_empty_mail(self):
        self.assertEqual(parse_emails('{"emails":[]}'), [])
        for output in ('Access denied', '{"emails":null}', email_output(id=True), email_output(id='oops')):
            with self.subTest(output=output), self.assertRaises(ValueError):
                parse_emails(output)

    @mock.patch('helper.spark_prefix', return_value=Path('/test-prefix'))
    def test_no_shared_accounts_are_not_reported_as_an_empty_inbox(self, running):
        with mock.patch('helper.run_cli', side_effect=[('ok', '{"emails":[]}'), ('ok', '{"accounts":[]}')]):
            self.assertEqual(inbox()['status'], 'noAccounts')


    def test_account_failures_never_look_empty(self):
        for failure, expected in [('error', 'accountError'), ('timeout', 'timeout'), ('ok', 'accountError')]:
            with mock.patch('helper.run_cli', side_effect=[('ok', '{"emails":[]}'), (failure, '')]):
                self.assertEqual(inbox()['status'], expected)

    @mock.patch('helper.run_cli', return_value=('ok', email_output(flags=['unread'])))
    def test_filter_is_sent_to_the_cli(self, cli):
        result = inbox(1, True)
        cli.assert_called_once_with('emails', '--json', '--page-size', '25', '--page', '1', '--filter', 'is:unread')
        self.assertFalse(result['has_more'])
        self.assertTrue(result['emails'][0]['unread'])

    @mock.patch('helper.run_cli', return_value=('ok', email_output(subject='a' * 900)))
    def test_bounds_labels(self, cli):
        self.assertEqual(len(inbox()['emails'][0]['subject']), 512)


class SnapshotTests(unittest.TestCase):
    @mock.patch('helper.subprocess.run')
    @mock.patch('helper.spark_prefix', return_value=Path('/test-prefix'))
    def test_popup_reads_calendar_once_without_desktop_side_effects(self, running, run):
        with mock.patch('helper.run_cli', side_effect=[('ok', email_output()), ('ok', calendar_output(event()))]) as cli:
            result = overview(datetime(2026, 10, 11, 12))
        self.assertEqual(cli.call_count, 2)
        self.assertEqual(cli.call_args_list[1].args, ('events', '--start', '2026-10-11T12:00', '--end', '2026-10-13', '--json'))
        self.assertEqual(cli.call_args_list[0].args, ('emails', '--json', '--page-size', '25', '--page', '1'))
        self.assertEqual(len(result['emails']), 1)
        self.assertEqual(len(result['events']), 1)
        self.assertEqual(result['events_status'], 'ok')
        run.assert_not_called()

    @mock.patch('helper.spark_prefix', return_value=Path('/test-prefix'))
    def test_calendar_error_preserves_mail(self, running):
        with mock.patch('helper.run_cli', side_effect=[('ok', email_output()), ('ok', 'bad calendar')]):
            result = overview(datetime(2026, 10, 6, 12))
        self.assertEqual(len(result['emails']), 1)
        self.assertEqual(result['events'], [])
        self.assertEqual(result['events_status'], 'invalidCalendar')

    @mock.patch('helper.spark_prefix', return_value=Path('/test-prefix'))
    def test_inbox_error_preserves_the_calendar(self, running):
        with mock.patch('helper.run_cli', side_effect=[('ok', 'bad mail'), ('ok', calendar_output(event()))]):
            result = overview(now=datetime(2026, 10, 6, 12))
        self.assertEqual(result['emails'], [])
        self.assertEqual(len(result['events']), 1)

    @mock.patch('helper.spark_prefix', return_value=None)
    @mock.patch('helper.run_cli')
    def test_closed_spark_skips_cli_reads(self, cli, running):
        result = overview()
        self.assertEqual(result['status'], 'closed')
        self.assertEqual(result['events_status'], 'closed')
        cli.assert_not_called()


    @mock.patch('helper.spark_prefix', return_value=Path('/test-prefix'))
    @mock.patch('helper.run_cli', return_value=('ok', email_output()))
    def test_paging_skips_calendar(self, cli, running):
        result = overview(page=1, mail_only=True)
        self.assertNotIn('events', result)
        self.assertFalse(result['has_more'])
        cli.assert_called_once()

    @mock.patch('helper.spark_prefix', return_value=Path('/test-prefix'))
    @mock.patch('helper.run_cli', return_value=('error', ''))
    def test_access_failure_clears_both_sections_on_page_change(self, cli, running):
        result = overview(mail_only=True)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['events'], [])
        self.assertEqual(result['events_status'], 'error')


class OpenEmailTests(unittest.TestCase):
    THREAD = json.dumps({'link': 'https://sparkmailapp.com/dpl/bl?example=1'})

    @mock.patch('helper.time.sleep')
    @mock.patch('helper.spark_window', return_value=None)
    @mock.patch('helper.forward_desktop')
    @mock.patch('helper.run_cli', return_value=('ok', THREAD))
    def test_missing_window_fails_after_forward(self, cli, forward, window, sleep):
        with self.assertRaises(subprocess.SubprocessError):
            open_email('14625')
        cli.assert_called_once_with('thread', '14625', '--json')
        forward.assert_called_once_with('--win-open-url', json.loads(self.THREAD)['link'])

    @mock.patch('helper.forward_desktop')
    def test_rejects_body_links_and_invalid_origins(self, forward):
        for value in [{'messages': [{'body': 'Link: https://sparkmailapp.com/dpl/bl?example=1'}]},
                      {'link': 'https://sparkmailapp.com@other.test/dpl/bl?x'},
                      {'link': 'https://sparkmailapp.com/dpl/bl?x\n'},
                      {'link': 'https://sparkmailapp.com/dpl/bl'}]:
            with mock.patch('helper.run_cli', return_value=('ok', json.dumps(value))), self.assertRaises(ValueError):
                open_email('14625')
        forward.assert_not_called()

    @mock.patch('helper.focus_window')
    @mock.patch('helper.spark_window', return_value={'address': '0x123abc', 'workspace': {'name': '1'}})
    @mock.patch('helper.subprocess.run')
    @mock.patch('helper.run_cli', return_value=('ok', THREAD))
    def test_focuses_the_window(self, run_cli, run, window, focus):
        run.return_value.returncode = 0
        open_email('14625')
        focus.assert_called_once_with('0x123abc', False)

    def test_rejects_non_numeric_id(self):
        with self.assertRaises(ValueError):
            open_email('1; os.exit()')

    @mock.patch('helper.run_cli', return_value=('ok', 'no link here'))
    def test_missing_link_fails(self, run_cli):
        with self.assertRaises(ValueError):
            open_email('14625')

    @mock.patch('helper.subprocess.run')
    @mock.patch('helper.run_cli', return_value=('ok', json.dumps({'link': 'https://evil.example.test/dpl/bl?x'})))
    def test_rejects_foreign_link(self, run_cli, run):
        with self.assertRaises(ValueError):
            open_email('14625')
        run.assert_not_called()

    @mock.patch('helper.subprocess.run')
    @mock.patch('helper.run_cli', return_value=('timeout', ''))
    def test_cli_failure_fails(self, run_cli, run):
        with self.assertRaises(subprocess.SubprocessError):
            open_email('14625')
        run.assert_not_called()


class OpenCalendarTests(unittest.TestCase):
    @mock.patch('helper.subprocess.run')
    @mock.patch('helper.open_spark')
    def test_focuses_spark_before_it_dispatches_the_calendar_action(self, open_spark, run):
        calls = mock.Mock()
        calls.attach_mock(open_spark, 'open_spark')
        calls.attach_mock(run, 'run')

        open_calendar()

        self.assertEqual([call[0] for call in calls.mock_calls], ['open_spark', 'run'])
        command = run.call_args.args[0]
        self.assertTrue(command[0].endswith('/run-spark.sh'))
        self.assertEqual(command[1:], ['--dock-task-id=OPEN_CALENDAR_ACTION'])
        options = run.call_args.kwargs
        self.assertEqual(options['env']['SPARK_NOTIFY'], '0')
        self.assertEqual(options['env']['SPARK_CLOSE_TRAY'], '0')
        self.assertEqual(options['env']['SPARK_IMAGE_BRIDGE'], '0')
        self.assertTrue(options['check'])
        self.assertEqual(options['timeout'], 30)
        self.assertEqual(options['stdout'], subprocess.DEVNULL)
        self.assertEqual(options['stderr'], subprocess.DEVNULL)

    @mock.patch('helper.subprocess.run')
    @mock.patch('helper.open_spark', side_effect=subprocess.SubprocessError('No window'))
    def test_does_not_dispatch_when_spark_cannot_open(self, open_spark, run):
        with self.assertRaises(subprocess.SubprocessError):
            open_calendar()
        run.assert_not_called()

    @mock.patch('helper.open_spark')
    def test_reports_launcher_failure_and_timeout(self, open_spark):
        errors = [subprocess.CalledProcessError(1, ['launcher']),
                  subprocess.TimeoutExpired(['launcher'], 30)]
        for error in errors:
            with self.subTest(error=type(error).__name__), \
                    mock.patch('helper.subprocess.run', side_effect=error), \
                    self.assertRaises(subprocess.SubprocessError):
                open_calendar()


class FocusTests(unittest.TestCase):
    def setUp(self):
        active = mock.patch('helper.subprocess.check_output', return_value=b'{"address":"0x123abc"}')
        self.active = active.start()
        self.addCleanup(active.stop)

    @mock.patch('helper.time.sleep')
    @mock.patch('helper.subprocess.run')
    def test_dispatch_without_focus_fails(self, run, sleep):
        self.active.return_value = b'{}'
        with self.assertRaises(subprocess.SubprocessError):
            focus_window('0x123abc')

    @mock.patch('helper.subprocess.run')
    def test_focus_uses_current_hyprland_dispatcher(self, run):
        run.return_value.returncode = 0
        focus_window('0x123abc')
        self.assertEqual(run.call_args.args[0], [
            'hyprctl', 'dispatch',
            'hl.dsp.focus({ window = "address:0x123abc" })',
        ])

    @mock.patch('helper.subprocess.run')
    def test_focus_falls_back_for_older_hyprland(self, run):
        run.side_effect = [mock.Mock(returncode=1), mock.Mock(returncode=0)]
        focus_window('0x123abc')
        self.assertEqual(run.call_args_list[1].args[0], [
            'hyprctl', 'dispatch', 'focuswindow', 'address:0x123abc',
        ])

    def test_focus_rejects_invalid_address(self):
        with self.assertRaises(ValueError):
            focus_window('activewindow; os.exit()')

    @mock.patch('helper.subprocess.check_output', side_effect=[b'{"id": 6}', b'{"address":"0x123abc"}'])
    @mock.patch('helper.subprocess.run')
    def test_background_window_moves_to_active_workspace_before_focus(self, run, check_output):
        run.return_value.returncode = 0
        focus_window('0x123abc', from_background=True)
        self.assertEqual(check_output.call_args_list[0].args[0], ['hyprctl', 'activeworkspace', '-j'])
        self.assertEqual(run.call_args_list[0].args[0], [
            'hyprctl', 'dispatch',
            'hl.dsp.window.move({ workspace = "6", follow = false, window = "address:0x123abc" })',
        ])
        self.assertEqual(run.call_args_list[1].args[0], [
            'hyprctl', 'dispatch', 'hl.dsp.focus({ window = "address:0x123abc" })',
        ])

    @mock.patch('helper.focus_window')
    @mock.patch('helper.time.sleep')
    @mock.patch('helper.subprocess.Popen')
    @mock.patch('helper.spark_window')
    def test_cold_launch_reveals_window_after_it_appears(self, window, popen, sleep, focus):
        window.side_effect = [None, {'address': '0x123abc', 'workspace': {'name': 'spark-background'}}]
        open_spark()
        popen.assert_called_once()
        sleep.assert_called_once_with(0.5)
        focus.assert_called_once_with('0x123abc', True)


class PrefixTests(unittest.TestCase):
    def test_tray_process_supplies_prefix_without_a_window(self):
        from helper import ROOT, spark_prefix
        with tempfile.TemporaryDirectory() as tmp:
            process = Path(tmp)
            command = process / 'cmdline'
            env = process / 'environ'
            command.write_bytes(b'C:\\Spark Desktop.exe\0')
            env.write_bytes(b'SPARK_ROOT=/other\0WINEPREFIX=/other-prefix\0')
            with mock.patch('helper.Path.glob', return_value=[command]):
                self.assertIsNone(spark_prefix())
                env.write_bytes(os.fsencode(f'SPARK_ROOT={ROOT}\0WINEPREFIX=/custom/prefix\0'))
                self.assertEqual(spark_prefix(), Path('/custom/prefix'))
                command.write_bytes(b'Spark Desktop.exe\0--type=renderer\0')
                self.assertIsNone(spark_prefix())


class DoneTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE messages (pk INTEGER PRIMARY KEY, subject TEXT, inInbox INTEGER, accountPk INTEGER DEFAULT 1, conversationPk INTEGER DEFAULT 10, unseen INTEGER DEFAULT 0)')
        self.key = 9007199254740993
        self.db.execute('INSERT INTO messages (pk, subject, inInbox) VALUES (?, ?, 1)', (self.key, 'Review'))
        self.thread = {'link': 'https://sparkmailapp.com/dpl/bl?example=1', 'subject': 'Review',
                       'messages': [{'id': self.key, 'subject': 'Review', 'from': [{'name': 'Renée'}]}]}
        self.enterContext(mock.patch('helper.message_database', return_value=self.db))
        self.enterContext(mock.patch('helper.spark_prefix', return_value=Path('/test-prefix')))
        self.enterContext(mock.patch('helper.Path.is_file', return_value=True))
        self.enterContext(mock.patch('helper.time.sleep'))
        self.busy = self.enterContext(mock.patch('helper.update_busy', return_value=False))
        self.cli = self.enterContext(mock.patch('helper.run_cli', return_value=('ok', json.dumps(self.thread))))
        self.forward = self.enterContext(mock.patch('helper.forward_desktop'))
        self.run = self.enterContext(mock.patch('helper.subprocess.run'))

    @mock.patch('helper.focus_window')
    @mock.patch('helper.spark_window', return_value=None)
    def test_done_from_tray_never_moves_or_focuses_the_window(self, window, focus):
        def click(*args, **kwargs):
            self.forward.assert_called_once_with('--win-open-url', self.thread['link'])
            self.db.execute('UPDATE messages SET inInbox=0 WHERE pk=?', (self.key,))
            return subprocess.CompletedProcess(args, 0)
        self.run.side_effect = click
        mark_done(str(self.key))
        window.assert_not_called()
        focus.assert_not_called()
        self.cli.assert_called_once_with('thread', str(self.key), '--json')
        self.run.assert_called_once()
        command, = self.run.call_args.args
        self.assertTrue(command[0].endswith('/run-spark.sh'))
        self.assertEqual(command[1:], ['--click'])
        options = self.run.call_args.kwargs
        self.assertEqual(options['input'], 'Review\nRenée\n'.encode())
        self.assertTrue(options['env']['SPARK_EXE'].endswith('/.build/thread-done.exe.so'))
        for key in ('SPARK_NOTIFY', 'SPARK_IMAGE_BRIDGE', 'SPARK_CLOSE_TRAY'):
            self.assertEqual(options['env'][key], '0')

    def test_invalid_ids_never_reach_spark(self):
        for value in ('0', '-1', '1 2', '--help', str(2**63)):
            with self.assertRaises(ValueError):
                mark_done(value)
        self.cli.assert_not_called()

    def test_update_blocks_done(self):
        self.busy.return_value = True
        with self.assertRaises(subprocess.SubprocessError):
            mark_done(str(self.key))
        self.cli.assert_not_called()

    def add_reply(self):
        self.db.execute("INSERT INTO messages (pk, subject, inInbox) VALUES (2, 'Re: Review', 1)")
        self.thread['messages'].append({'id': 2, 'subject': 'Re: Review', 'from': [{'name': 'Alex'}]})
        self.cli.return_value = 'ok', json.dumps(self.thread)

    def test_group_by_account_and_conversation(self):
        self.add_reply()
        self.db.execute("INSERT INTO messages VALUES (3, 'Review', 1, 2, 10, 0)")
        groups = {}
        group_rows(self.db, [{'id': '2', 'unread': False}, {'id': '3', 'unread': False}], groups)
        group_rows(self.db, [{'id': str(self.key), 'unread': True}], groups)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[1, 10]['id'], '2')
        self.assertEqual(groups[1, 10]['count'], 2)
        self.assertTrue(groups[1, 10]['unread'])
        self.assertFalse(groups[2, 10]['unread'])

    def test_older_unread_reply_outside_batch_marks_conversation_unread(self):
        self.add_reply()
        self.db.execute('UPDATE messages SET unseen=1 WHERE pk=?', (self.key,))
        groups = {}
        group_rows(self.db, [{'id': '2', 'unread': False}], groups)
        self.assertTrue(groups[1, 10]['unread'])

    def test_pagination_groups_replies_across_cli_pages(self):
        self.add_reply()
        self.db.executemany("INSERT INTO messages (pk, conversationPk, inInbox) VALUES (?, ?, 1)",
                            [(i, i + 20) for i in range(3, 9)])

        def batch(ids, more):
            rows = [json.loads(email_output(id=i))['emails'][0] for i in ids]
            return 'ok', json.dumps({'emails': rows, 'page': {'has_more': more}})

        self.cli.side_effect = [batch([2, 3, 4, 5, 6], True), batch([self.key, 7, 8], False)]
        result = inbox(2)
        self.assertEqual([row['id'] for row in result['emails']], ['7', '8'])
        self.assertFalse(result['has_more'])
        self.assertEqual(self.cli.call_args.args[-1], '2')

    def test_new_reply_after_queue_blocks_click(self):
        groups = {}
        group_rows(self.db, [{'id': str(self.key)}], groups)
        self.add_reply()
        with self.assertRaises(ValueError):
            mark_done(str(self.key), groups[1, 10]['snapshot'])
        self.forward.assert_not_called()

    def test_partial_archive_is_not_success(self):
        self.add_reply()
        def click(*args, **kwargs):
            self.db.execute('UPDATE messages SET inInbox=0 WHERE pk=2')
            return subprocess.CompletedProcess(args, 0)
        self.run.side_effect = click
        with self.assertRaises(subprocess.SubprocessError):
            mark_done('2')
        self.run.assert_called_once()

    def test_incomplete_cli_thread_blocks_click(self):
        self.db.execute("INSERT INTO messages (pk, subject, inInbox) VALUES (2, 'Re: Review', 1)")
        with self.assertRaises(ValueError):
            mark_done(str(self.key))
        self.forward.assert_not_called()

    def test_reply_uses_thread_title_and_selected_sender(self):
        self.add_reply()
        def click(*args, **kwargs):
            self.db.execute('UPDATE messages SET inInbox=0')
            return subprocess.CompletedProcess(args, 0)
        self.run.side_effect = click
        mark_done('2')
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.kwargs['input'], b'Review\nAlex\n')

    def test_unrelated_thread_title_blocks_reply(self):
        self.add_reply()
        self.db.execute("INSERT INTO messages (pk, subject, inInbox) VALUES (3, 'Review', 1)")
        with self.assertRaises(ValueError):
            mark_done('2')
        self.forward.assert_not_called()

    def test_unrelated_reply_subject_blocks_click(self):
        self.add_reply()
        self.db.execute("INSERT INTO messages (pk, subject, inInbox) VALUES (3, 'Re: Review', 1)")
        with self.assertRaises(ValueError):
            mark_done('2')
        self.forward.assert_not_called()

    def test_duplicate_subject_blocks_click(self):
        self.db.execute("INSERT INTO messages (pk, subject, inInbox) VALUES (2, 'Review', 1)")
        with self.assertRaises(ValueError):
            mark_done(str(self.key))
        self.forward.assert_not_called()
        self.run.assert_not_called()

    def test_stale_id_blocks_click(self):
        self.db.execute('UPDATE messages SET inInbox=0')
        with self.assertRaises(ValueError):
            mark_done(str(self.key))
        self.run.assert_not_called()

    def test_missing_target_or_ambiguous_header_blocks_click(self):
        for fields in ({'messages': []}, {'subject': ''}, {'subject': 'Review\nOther'}):
            self.cli.return_value = 'ok', json.dumps(self.thread | fields)
            with self.assertRaises(ValueError):
                mark_done(str(self.key))
        self.run.assert_not_called()

    def test_missing_button_is_distinct_from_an_uncertain_click(self):
        self.run.return_value = subprocess.CompletedProcess([], 3)
        with self.assertRaises(ThreadNotReady):
            mark_done(str(self.key))
        self.run.assert_called_once()

    def test_action_failure_does_not_retry(self):
        self.run.return_value = subprocess.CompletedProcess([], 1)
        with self.assertRaises(subprocess.CalledProcessError):
            mark_done(str(self.key))
        self.run.assert_called_once()

    def test_timeout_does_not_retry(self):
        self.run.side_effect = subprocess.TimeoutExpired('helper', 12)
        with self.assertRaises(subprocess.TimeoutExpired):
            mark_done(str(self.key))
        self.run.assert_called_once()

    def test_successful_click_without_inbox_change_is_not_success(self):
        with self.assertRaises(subprocess.SubprocessError):
            mark_done(str(self.key))
        self.run.assert_called_once()


class PluginTests(unittest.TestCase):
    def test_translation_keys_and_placeholders_match(self):
        catalogs = Path(__file__).parent / 'i18n'
        english = json.loads((catalogs / 'en.json').read_text())
        for path in catalogs.glob('*.json'):
            translated = json.loads(path.read_text())
            self.assertEqual(english.keys(), translated.keys())
            for key, label in translated.items():
                self.assertTrue(label)
                for argument in ('%1', '%2'):
                    self.assertEqual(argument in label, argument in english[key])

    def test_mail_text_and_tooltips_use_separate_sources(self):
        widget = (Path(__file__).parent / 'BarWidget.qml').read_text()
        self.assertIn('textFormat: Text.PlainText', widget)
        for line in widget.splitlines():
            if 'tooltipText:' in line or 'PanelToolTip {' in line:
                self.assertNotIn('modelData', line)


class UpdateTests(unittest.TestCase):
    @mock.patch('helper.subprocess.check_output')
    def test_only_confirmed_release_enables_update(self, check):
        from helper import ROOT, update_available
        for value in (True, False, 'false', 1, None):
            check.return_value = json.dumps({'available': value})
            self.assertIs(update_available(), value is True)
            self.assertEqual(check.call_args.args[0], [str(ROOT / 'update-spark.sh'), '--check'])

    @mock.patch('helper.update_busy', return_value=True)
    @mock.patch('helper.run_cli')
    def test_update_pauses_mailbox_reads(self, cli, busy):
        result = overview()
        cli.assert_not_called()
        self.assertEqual(result['status'], 'updating')
        self.assertEqual(result['events_status'], 'updating')

    @mock.patch('helper.subprocess.run')
    def test_terminal_receives_script_as_argument(self, run):
        from helper import open_update, ROOT
        open_update()
        arguments = run.call_args.args[0]
        self.assertEqual(arguments[0], 'xdg-terminal-exec')
        self.assertEqual(arguments[-1], str(ROOT / 'update-spark.sh'))
        self.assertNotIn(str(ROOT), arguments[-3])


if __name__ == '__main__':
    unittest.main()
