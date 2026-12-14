# Resumed build checkpoint

## Verified on Windows
- Workbench can add and complete local tasks, create routines for selected days, pause/resume, and skip a specific upcoming occurrence.
- Mutations require a per-session token and same-origin loopback requests. The browser never executes provider plans or runs guest controls.
- Guest process supervisor and stop behavior were validated with controlled test fixtures. It is not connected to a real guest display or input.
- The model adapter is opt-in and was tested with a mock transport. No live key/account or provider call is configured.
- Authenticated file receipts can be verified after restart. Restart undo is not implemented and the verifier does not delete anything.
- Integrated suite: 107 passing, two Windows platform skips. UI browser and image payload source smoke verified.

## Image paths
- The Windows-native fallback produces a deterministic application layer, not a bootable disk: python -B os/export_layer.py PATH_TO_NEW_TAR
- The preferred full image builder remains os/build.py; see BUILD-IMAGE.md.
- The separate cloud Linux build verified the original checkpoint independently and passed its complete 59-test baseline. The updated source is transferred privately and tested separately.
- An OCI artifact, a bootable disk, and a booted desktop are three separate verification gates.
- No Windows settings, system installation, partitions or repository remotes changed.