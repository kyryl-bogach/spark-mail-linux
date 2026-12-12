"""Supply a synthetic inbox and calendar. Never invoke Spark."""
from datetime import datetime, timedelta
import json
import sys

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
    events.append(dict(title=title, location=location, day=start.date().isoformat(),
                       start_ms=int(start.timestamp() * 1000),
                       end_ms=int((start + timedelta(minutes=30)).timestamp() * 1000)))
if sys.argv[-1] == 'unread':
    emails = [row for row in emails if row['unread']]
print(json.dumps(dict(status='ok', emails=emails, events=events, events_status='ok')))
