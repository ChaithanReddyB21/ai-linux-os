# Build checkpoint: 2026-12-14

Source, goal and the full blueprint live in this checkout. Local Git is initialized; no remote, push or publication.

## Working and tested
- Workbench starts on Windows Python 3.12, listens only on loopback, and shows real local state. Start with Start-Workbench.cmd or python -B -m aios --state-dir .state --open.
- SQLite routine scheduling and Today entries, including no duplicate claim for a repeated local poll. The Workbench process must be running for polling; no OS timer is installed.
- Usage reservation/reconciliation and conservative unknown-send accounting. No API provider has been configured or contacted.
- Deterministic selected-file preview, confirmed copy and conflict-aware undo. No user data was changed during tests.
- Agent Desk input lease, stop and takeover logic tested with a test backend only. Guest control is disabled without a verified real backend.
- Fedora Kinoite build assets and local checks. No Linux image has been produced or booted on this host.

## Next engineering gate
Run the pinned image build on a supported Linux builder, verify the guest boots in an isolated VM, then pair the lease broker with an actual guest-only display and input adapter. Run the scripted focus-isolation, crash, and cutoff tests before enabling real guest control. Preserve separate provider configuration, desktop recovery and performance gates. Do not repartition or install on the Windows system disk.