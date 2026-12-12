"""Check the Spark boundary with sample data and no mailbox writes."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest import mock
from helper import (
    focus_window, inbox, open_calendar, open_email, open_spark,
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
    return json.dumps({'emails': [row], 'page': {'total_count': 1000, 'has_more': True}})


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

    def test_event_location_reaches_the_popup(self):
        cases = [({'location': ' Room 3 '}, 'Room 3'),
                 ({'location': '42 Example Street', 'conference_url': 'https://meet.google.com/abc'}, '42 Example Street'),
                 ({'conference_url': 'https://meet.google.com/abc'}, 'Google Meet'),
                 ({'location': 'https://us02web.zoom.us/j/123'}, 'Zoom'),
                 ({'conference_url': 'https://teams.microsoft.com/l/meetup-join/123'}, 'Microsoft Teams'),
                 ({'conference_url': 'https://video.example.test/123'}, 'Online meeting'),
                 ({'conference_url': 'https://meet.google.com.example.test/123'}, 'Online meeting'),
                 ({'location': None}, ''), ({'location': 123}, ''),
                 ({'conference_url': 'https://[invalid'}, ''), ({}, '')]
        for metadata, expected in cases:
            with self.subTest(metadata=metadata):
                row = parse_events(calendar_output(event(**metadata)))[0]
                self.assertEqual('Online meeting' if row['online'] else row['location'], expected)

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

    @mock.patch('helper.spark_running', return_value=True)
    def test_no_shared_accounts_are_not_reported_as_an_empty_inbox(self, running):
        with mock.patch('helper.run_cli', side_effect=[('ok', '{"emails":[]}'), ('ok', '{"accounts":[]}')]):
            self.assertEqual(inbox()['status'], 'noAccounts')


    def test_account_failures_never_look_empty(self):
        for failure, expected in [('error', 'accountError'), ('timeout', 'timeout'), ('ok', 'accountError')]:
            with mock.patch('helper.run_cli', side_effect=[('ok', '{"emails":[]}'), (failure, '')]):
                self.assertEqual(inbox()['status'], expected)

    @mock.patch('helper.run_cli', return_value=('ok', email_output(flags=['unread'])))
    def test_filter_and_page_are_sent_to_the_cli(self, cli):
        result = inbox(2, True)
        cli.assert_called_once_with('emails', '--json', '--page-size', '5', '--page', '2', '--filter', 'is:unread')
        self.assertTrue(result['has_more'])
        self.assertTrue(result['emails'][0]['unread'])

    @mock.patch('helper.run_cli', return_value=('ok', email_output(subject='a' * 900)))
    def test_bounds_labels(self, cli):
        self.assertEqual(len(inbox()['emails'][0]['subject']), 512)


class SnapshotTests(unittest.TestCase):
    @mock.patch('helper.subprocess.run')
    @mock.patch('helper.spark_running', return_value=True)
    def test_popup_reads_calendar_once_without_desktop_side_effects(self, running, run):
        with mock.patch('helper.run_cli', side_effect=[('ok', email_output()), ('ok', calendar_output(event()))]) as cli:
            result = overview(datetime(2026, 10, 11, 12))
        self.assertEqual(cli.call_count, 2)
        self.assertEqual(cli.call_args_list[1].args, ('events', '--start', '2026-10-11T12:00', '--end', '2026-10-13', '--json'))
        self.assertEqual(cli.call_args_list[0].args, ('emails', '--json', '--page-size', '5', '--page', '1'))
        self.assertEqual(len(result['emails']), 1)
        self.assertEqual(len(result['events']), 1)
        self.assertEqual(result['events_status'], 'ok')
        run.assert_not_called()

    @mock.patch('helper.spark_running', return_value=True)
    def test_calendar_error_preserves_mail(self, running):
        with mock.patch('helper.run_cli', side_effect=[('ok', email_output()), ('ok', 'bad calendar')]):
            result = overview(datetime(2026, 10, 6, 12))
        self.assertEqual(len(result['emails']), 1)
        self.assertEqual(result['events'], [])
        self.assertEqual(result['events_status'], 'invalidCalendar')

    @mock.patch('helper.spark_running', return_value=True)
    def test_inbox_error_preserves_the_calendar(self, running):
        with mock.patch('helper.run_cli', side_effect=[('ok', 'bad mail'), ('ok', calendar_output(event()))]):
            result = overview(now=datetime(2026, 10, 6, 12))
        self.assertEqual(result['emails'], [])
        self.assertEqual(len(result['events']), 1)

    @mock.patch('helper.spark_running', return_value=False)
    @mock.patch('helper.run_cli')
    def test_closed_spark_skips_cli_reads(self, cli, running):
        result = overview()
        self.assertEqual(result['status'], 'closed')
        self.assertEqual(result['events_status'], 'closed')
        cli.assert_not_called()


    @mock.patch('helper.spark_running', return_value=True)
    @mock.patch('helper.run_cli', return_value=('ok', email_output()))
    def test_paging_skips_calendar(self, cli, running):
        result = overview(page=2, mail_only=True)
        self.assertNotIn('events', result)
        self.assertTrue(result['has_more'])
        cli.assert_called_once()

    @mock.patch('helper.spark_running', return_value=True)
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
