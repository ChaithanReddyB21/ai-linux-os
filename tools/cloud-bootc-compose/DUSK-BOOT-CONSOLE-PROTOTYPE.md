# UART0 failure-only probe (not wired into installed boots)

Parser baseline: PR #17, c6b665ec604f08c33e1924ff3a99cbe1e3887b4d. The protected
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

The private verifier accepts `--test-only --diagnose-uart0 STAGE SHA256` only
after its normal host and verified disk checks. The installed workflow never
passes that flag. Ordinary QMP output still goes to the stock evidence file.
The diagnostic adapter uses a separate runner-owned QMP stream over an
anonymous inherited socketpair, without a filesystem listener or guest
interface. The stock failure is classified before an optional ring-buffer
read. The matched reply stays in bounded memory under one deadline.
A separate QEMU 10.0.13 experiment
confirmed this side channel does not emit into the stock QMP stream, and a
synthetic legacy boot sector emitted distinguishable UART0/UART1 bytes. Neither
experiment booted Dusk or established that Fedora emits the listed markers.
The read is destructive; ask once only; partial/failed/mismatched/oversized replies
are inconclusive. Never forward raw console, QMP, base64, host paths, nonces,
firmware/screenshots, images, or guest data; no extra public data by default.
Treat the optional attempt as supplemental only; do not change workflow
success/failure or run a new VM if ordinary verification succeeds. Test the
exact installed runner's QEMU version before arming a hosted trial.
The separate browser/desktop and timer steps remain out of scope.
The normal Linux CI suite runs isolated parser, transport, and integration
fixtures. It does not start QEMU.

Sources for the marker strings and transport:
- https://raw.githubusercontent.com/torvalds/linux/master/init/main.c
- https://raw.githubusercontent.com/systemd/systemd/v262.2/src/core/main.c
- https://raw.githubusercontent.com/systemd/systemd/v262.2/src/core/unit.c
- https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html

## One-shot hosted validation (not enabled)

The installed workflow and its acceptance rules are unchanged. After review,
opt in for one exact owner-triggered commit on the controlled build ref, with
debug logging off. First verify the private side-monitor transport against the
runner's actual QEMU using synthetic data. For an eligible first-boot timeout,
classify the ordinary receipt first, then permit one bounded UART0 read.
Publish at most one fixed supplemental observation. It is never boot proof,
cannot change the verdict, and does not trigger another VM.

If opt-in is absent or refused, use the ordinary installed workflow without
the side monitor. If transport preflight rejects it before guest launch, keep
ordinary verification available and do not report the diagnostic as armed.
If the optional read fails after launch, keep the original result and report
no extra observation. The only installed success receipt remains
`PASS PRIVATE_ROUTINE_TWO_COLD_BOOTS DUE_ONCE GUEST_POWEROFF BASE_UNCHANGED`.

Do not upload raw consoles, QMP, screenshots, receipts, VM disks, caches, or
other artifacts, even encrypted. Runner-local state is disposable.
