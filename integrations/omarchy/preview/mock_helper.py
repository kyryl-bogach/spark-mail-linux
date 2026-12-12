"""Supply a synthetic inbox and calendar. Never invoke Spark."""
from datetime import datetime, timedelta
import json
import sys
from pathlib import Path

done = Path(__file__).with_name('preview-done')
if sys.argv[1:] == ['done', '1']:
    done.touch()
    sys.exit()
if sys.argv[1] == 'done':
    sys.exit(1)

if sys.argv[1:] == ['check-update']:
    print('false')
    sys.exit()

now = datetime.now().astimezone()
messages = [
    ('Maya Chen', 'Final review of the December release', 5),
    ('Platform team', 'API migration checklist', 20),
    ('Rui Silva', 'Notes from yesterday’s planning session', 96),
    ('Marina Costa', 'Revised onboarding flow', 1440),
    ('Design team', 'New icons for the desktop toolbar', 2880),
]
emails = [dict(id=str(i + 1), sender=name, subject=subject, unread=i < 2,
               date_ms=int((now - timedelta(minutes=age)).timestamp() * 1000))
          for i, (name, subject, age) in enumerate(messages)]
events = []
for title, location, delay in [('Design review', 'Google Meet', 8),
                               ('Project planning', 'Room 3', 140),
                               ('Weekly sync', 'Zoom', 300)]:
    start = now + timedelta(minutes=delay)
    link = '' if location == 'Room 3' else 'https://meet.example.test/' + str(delay)
    events.append(dict(title=title, location='' if link else location, day=start.date().isoformat(),
                       meeting_url=link, provider=location if link else '',
                       start_ms=int(start.timestamp() * 1000),
                       end_ms=int((start + timedelta(minutes=30)).timestamp() * 1000)))
if done.exists():
    emails = emails[1:]
if sys.argv[-1] == 'unread':
    emails = [row for row in emails if row['unread']]
print(json.dumps(dict(status='ok', emails=emails, events=events, events_status='ok')))
