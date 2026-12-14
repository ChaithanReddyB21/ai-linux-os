# Workbench local interface

Run `python -B -m aios --open` from the project root. Open the printed loopback URL, not `ui/index.html` directly. Stop the service with Ctrl+C. Use a modern browser with JavaScript, SVG, native dialogs and CSS `light-dark()`. No front-end build, provider key, external assets or internet connection is required.

Workbench manages real local tasks and recurring reminders. It is a browser client of the Python service, not the Linux graphical shell or an interactive guest viewer.

## Using Workbench

- **Today** (`#today`): type a task and press Enter or **Add task**. **Complete** moves it to Completed and **Reopen** restores it to the open list. The agenda includes unfinished older tasks and uses the service’s current day in Asia/Kolkata. The next reminder links to Routines.
- **Routines** (`#routines`): enter a title, select one or more weekdays, choose a time, time zone and missed-run policy, then **Add routine**. The default is daily at 09:00 in Asia/Kolkata. UTC and Asia/Kolkata are available without a time-zone database; other named zones require system support. **Catch up once** posts only the most recent missed reminder. **Skip missed runs** omits late runs outside the scheduler’s grace period.
- **Pause** suspends a routine without removing tasks. **Resume** moves past occurrences missed while paused. **Skip next** opens a confirmation showing the specific occurrence. Cancel or press Escape to leave it unchanged. If another process advanced the schedule, the service rejects a stale skip instead of skipping another occurrence.
- **Usage** (`#usage`): local API ledger, including holds, overages and unknown outcomes. USD uses up to six fractional digits; missing or unsafe totals show **Not reported**, not zero. This is not a provider invoice.
- **Agent Desk** (`#agent-desk`): read-only capability, connection, input owner, session epoch and reason. There is no control of the guest or host desktop.

The scheduler checks for reminders independently while the service runs. A due reminder creates a Today entry, not an AI-generated report. Schedule times use the configured zone; absolute timestamps and the last successful check use the browser’s local clock. Use **Refresh** to pick up outside changes. Navigation reuses the latest snapshot; the page does not poll.

## Local operations and recovery

The page requests `GET /api/status` at startup, on Refresh and after a confirmed edit. It only offers editing when the service reports available routine data and supplies a command token. Same-origin JSON `POST /api/command` carries that per-server token in `X-AIOS-CSRF`. Only add/complete/reopen task and add/pause/resume/skip routine commands are sent. Skip includes the original `expected_next_at`. The token is not a user login or protection against other local software. Do not expose the host on a network.

There are no optimistic rows or automatic write retries. Controls lock during a request. On validation errors, correct the retained draft. On session change, stale schedule, timeout or an uncertain write result, **Refresh and check the list** before resubmitting. A failed status check clears the snapshot instead of showing old data as current. Requests reject redirects and time out after eight seconds. Titles and messages render as text, never as markup. Unsent drafts are held in memory across in-page navigation and Refresh, not saved to disk by the page. A browser reload or closing the tab can discard them.

## Reproduce with disposable state

Start with a fresh, unused directory:

```text
python -B -m aios --state-dir .state/ui-check --open
```

1. Add a task, complete it, then reopen it. Check the result from another terminal with `python -B -m aios --state-dir .state/ui-check status`.
2. Schedule a weekday reminder, pause and resume it. Cancel **Skip next** once; then confirm it and verify the next date advances.
3. Open the skip dialog again. In another terminal run `python -B -m aios --state-dir .state/ui-check skip-routine ID` with the displayed routine number. Confirm the old dialog. Expect a stale-schedule warning; Refresh should show only the CLI’s advance.
4. Stop the server, select Refresh, and verify that no stale tasks, balances or write controls remain.

## Browser coverage

A disposable headless Chrome profile on Windows exercised the real Python entry point, local HTTP host and temporary SQLite state. Checked task creation, completion and reopening, weekday selection, invalid time zone recovery, pause/resume, skip cancellation, confirmed and stale skips, draft retention and text escaping. Checked all four views for horizontal overflow at 1366, 1110, 1024, 768, 390 and 320 CSS pixels. Also checked keyboard navigation, dark appearance and forced-color/reduced-motion emulation.

Not yet verified: a Linux graphical session, actual screen reader navigation, mixed-DPI hardware, sustained resource use or a real guest desktop.
