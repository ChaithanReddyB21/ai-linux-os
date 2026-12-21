# Week agenda

Open **Week** in the local Workbench. It previews seven calendar dates, starting with today in Asia/Kolkata. Only future occurrences (including a reminder due right now) of active routines are listed. A separate count identifies schedules whose stored cursor is already overdue. The view does not post these reminders or infer that they ran. Completed or manually added Today tasks are not calendar events.

Each row shows its time in the agenda zone. Reminders scheduled in a different zone also show their original wall time and timezone. The projection uses the same recurrence calculation as the scheduler: nonexistent spring-forward times are skipped, ambiguous fall-back times occur once on the first fold, and a skipped cursor does not reappear. The local endpoint reads existing SQLite rows in read-only mode when Week is opened or refreshed. There is no provider call or background calendar sync.

**Export week…** reviews a snapshot before requesting a local browser download. Cancel or Escape leaves it unsaved. The .ics file contains the listed reminder titles and UTC instants as separate calendar events, not an ongoing subscription or executable alarms. Importing, sharing or deleting the downloaded file is up to the user. If the browser automatically places confirmed downloads into Downloads, use its download settings to choose a different destination. Repeated imports can create duplicates in clients that ignore event identities.

The preview reads at most 1,024 active schedules and displays the first 512 occurrences. If a schedule cannot be resolved, or a limit is reached, the page marks itself partial, preserves trustworthy rows and disables export. An inaccessible database is shown as unavailable, never as an empty week.

Verification: `python -B -m unittest discover -s tests -p test_week_agenda.py -v`. The loopback HTTP, real SQLite, Node DOM and calendar-byte checks run offline. The optional real Chromium keyboard/download test requires Playwright and `DUSK_TEST_WEEK_CHROMIUM` pointing to a working executable.
