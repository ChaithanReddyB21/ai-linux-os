# Engineering phases

The source of truth is this checkout and GOAL.md. The deliverable is a supported installable Linux PC OS, not a dashboard or a lab demo.

## Ownership for the six-agent build pass
- Image and recovery: pinned Kinoite sources, real OCI build, disk and first boot.
- Guest desktop: private process supervisor, separate host and guest input, takeover and stop.
- Provider and usage: explicit consent, typed plans and accountable budgets.
- Workbench and accessibility: native desktop path and current local interactive Workbench.
- Routines and output records: schedules, reviewed files and authenticated receipts.
- Release QA: byte-for-byte packaging, boot acceptance and hardware/performance gates.

## Promotion checklist
- [x] Phase 0: audit the existing checkout, isolate workstreams, record exact source and current tests.
- [ ] Phase 1: independently verify derived OCI bytes; build a disposable bootable disk, reach installed Plasma and open Workbench with AI off.
- [ ] Phase 2: prove real guest-only display and input, host focus unaffected, Pause, Stop, Take Over and crash recovery.
- [ ] Phase 3: validate a real opted-in model safely; verify spend accounting and consent separately from offline tests.
- [ ] Phase 4: daily briefs, calendar, scheduled routines, Review and a fast accessible native desktop.
- [ ] Phase 5: qualify exact devices; measure foreground impact, RAM, CPU and battery; prove backups, OS recovery and suspend.
- [ ] Phase 6: sign, pilot and promote the same verified release.

Candidate source ebf70cb passed 109 Linux tests. The cloud builder is verifying Fedora components for OCI assembly. This is not evidence of an installed or booted system. Scope changes must preserve Windows and no public push.