# UART0 failure-only probe (not wired into installed boots)

Source pin: PR #15, e932cba9359797b0e71f6115414672f7fecb96e0. The protected
disk-plan checker already requires the exact install kernel arguments
"rw", "console=tty0", "console=ttyS0". Stock boot.py discards UART0 (-serial
null) and uses UART1 (ttyS1) for the existing nonce-bound proof. The prototype
only supplies a private, fixed-size QEMU ring buffer as the existing UART0
backend when explicitly enabled. No firmware, command line, disk, guest unit,
TTY order, UART1 transcript, existing deadline, or acceptance criteria change.

The four fixed observations indicate only what a fresh runner-local console
line reported. A kernel-style banner is a diagnostic lead, not proof that
Dusk booted or mounted root; initrd systemd is not real-root PID1; "Switching
root." proves only an attempt, not success; an explicit unit failure does not
identify its cause. Absence is always inconclusive: console support, throttling,
framing, truncation, and firmware behavior differ. Standard OVMF is not
assumed to emit a usable stage log on UART0. Never compare a changed test to
the shown same-disk two-cold-boot proof as if they were equivalent.

Before enabling this in a real diagnostic, keep the ordinary monitor transcript
untouched. Current boot.start writes QMP stdout to its evidence file, not to an
RPC reader. An extra QMP reply must not be appended there. Use a dedicated
diagnostic adapter that authenticates the same runner-owned QMP stream,
classifies the unchanged original failure before an optional ringbuf-read, and
isolates the matched reply in bounded memory with a short deadline. Candidate:
a second control monitor on a runner-owned anonymous inherited Unix socketpair,
no filesystem listener or guest interface. A separate QEMU 10.0.13 experiment
confirmed this side channel does not emit into the stock QMP stream, and a
synthetic legacy boot sector emitted distinguishable UART0/UART1 bytes. Neither
experiment booted Dusk or established that Fedora emits the listed markers.
The read is destructive; ask once only; partial/failed/mismatched/oversized replies
are inconclusive. Never forward raw console, QMP, base64, host paths, nonces,
firmware/screenshots, images, or guest data; no extra public data by default.
Treat the optional attempt as supplemental only; do not change workflow
success/failure or run a new VM if ordinary verification succeeds. Test the
exact installed runner's QEMU version (transport not exercised by this patch).
The separate browser/desktop and timer steps remain out of scope.
The normal Linux CI suite runs isolated parser and argument-shape fixtures only;
it does not start QEMU.

Sources for the marker strings and transport:
- https://raw.githubusercontent.com/torvalds/linux/master/init/main.c
- https://raw.githubusercontent.com/systemd/systemd/v262.2/src/core/main.c
- https://raw.githubusercontent.com/systemd/systemd/v262.2/src/core/unit.c
- https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html
