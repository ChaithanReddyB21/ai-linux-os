# Phase 1 evidence: offline QEMU kernel and Workbench smoke

Source payload: ebf70cb, 15 manifest files. Linux source suite: 109 passed, zero skipped. Test used an offline direct kernel boot, a minimal initramfs carrying the actual project payload, no system disk, no network or host input, and a regular guest user. This was not a boot of a derived OCI/installer disk, systemd or KDE Plasma.

Verified initramfs: 40733184 bytes, SHA-256 3f85bcb90f9a5845c0d82500b95ea6860b5a566879b39a0bb9f669ea84127dd7.

## Observed guest serial lines

    AI-LINUX direct kernel integration smoke: Linux 7.3.8-300.fc45.x86_64 x86_64
    Guest test: uid 1000 Python 3.15.2 SQLite 3.54.1 Asia/Kolkata
    Guest payload checksum verification: 15
    Launcher status and --help passed, version 0.1.0-dev
    Today and daily routine persisted across guest CLI restarts.
    AI-LINUX isolated guest smoke PASSED, exit=0
    [   71.860214] reboot: Power down

The CLI process restart test preserved task and routine rows within the guest. It was not a guest reboot, disk persistence, UEFI, installed desktop, VM input isolation or real AI computer use test. Phase 1 still requires a bootable disk reaching Plasma and running the packaged app from its launcher.