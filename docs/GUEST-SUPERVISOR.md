# Agent Desk: disposable guest process

This is a private Python lifecycle component, not a desktop driver. It is not
started by Workbench, the CLI, a model or an automation. The existing Agent Desk
remains unavailable by default. **No real guest boot is established by this module
or its test suite.**

## Launch contract

Only a trusted local controller may construct `GuestConfig(disk, uefi_code,
uefi_vars)`. Each argument is a `PinnedFile(Path(...), sha256)` with an absolute
canonical regular-file path and an independently approved 64-character lowercase
hex digest. Use an explicitly provisioned standalone Linux QCOW2 image plus the
matching x86-64 UEFI code and blank variables template. Use only approved local
storage; a canonical path by itself cannot distinguish a network mount. Never
accept paths, firmware, hashes or process arguments from model output.

- Linux x86-64, non-root account, trusted system installation at
  `/usr/bin/qemu-system-x86_64`, accessible `/dev/kvm`, QEMU seccomp support and
  root-owned sticky `/var/tmp` are required. KVM is mandatory. No software
  emulation, remote machine or host-desktop fallback.
- Before copying a disk, launch checks the opened character device with
  [KVM_GET_API_VERSION](https://docs.kernel.org/virt/kvm/api.html#kvm-get-api-version).
  The Linux x86-64 KVM ABI must report version 12. This read-only query does
  not create a VM or prove that a guest desktop is connected.
- The worker streams each file into a new private directory while checking its
  hash. QEMU receives fixed filenames there, not the original paths. Full copies
  trade startup cost and disk space for simple ownership and disposable writes.
  Plan for the disk file **and** possible guest growth on a quota-limited volume.
  The physical disk input is limited to 64 GiB; firmware files to 32 MiB each.
- The header gate accepts only unencrypted QCOW2 v3 with no backing file,
  no incompatible feature bits (including external data) and a virtual size up to
  256 GiB. This is not full validation. Verify trusted provenance, run the offline
  image checks in [BUILD-IMAGE.md](BUILD-IMAGE.md) and review firmware pairing.
- Fixed engineering profile: q35, 2 vCPUs, 4096 MiB, 2D virtio video, no visible
  display. No network device, clipboard, host input, home share, physical device,
  user QEMU config, public socket or listening TCP port. The child has a fresh
  environment and private working directory. QMP uses an inherited Unix socket
  pair on the child's standard streams. No general command interface is exposed.

## Ownership and cancellation

```python
from threading import Event
from aios.guest_supervisor import GuestSupervisor

def run_approved_session(config, stop_requested: Event):
    guest = GuestSupervisor(config)
    try:
        guest.start(timeout_s=180, cancelled=stop_requested)
        # Only vCPUs are confirmed running. No boot, display or input assertion.
        # Bound the engineering session independently of the startup timeout.
        stop_requested.wait(30)
    finally:
        if not guest.stop(timeout_s=3):
            raise RuntimeError("Shutdown unconfirmed; reconcile before another launch")
```

This illustrative caller deliberately has no image, key, user login or default
execution path. The worker starts QEMU paused, checks the monitor greeting,
negotiates capabilities, resumes the guest and requires a matching running
`query-status` reply. A previously reported status is not a live health check.

Startup accepts a positive budget up to 600 seconds. Set the cancellation event
during preparation or while running, or call `stop()` from a different thread.
The event must stay set. A stalled filesystem operation or process creation can
outlast the caller's wait. The worker checks cancellation between chunks and
before monitor commands. A late launch starts paused and is reaped rather than
handed to another client. Stop is a hard discard, not a graceful guest shutdown:
terminate, wait up to one second, kill if necessary, wait one more second.
The caller may wait up to 10 seconds per stop request. Only a confirmed process
exit permits removal of the private copies. A false result means cleanup is
unconfirmed; do not reuse the session or automatically retry the job. A second
stop can observe late completion.

## Before qualification

Run `python -B -m unittest discover -s tests -p test_guest_supervisor.py -v`.
The tests use simulated processes, monitor transcripts and tiny synthetic headers.
They do not use KVM, attach an actual disk, boot firmware or measure isolation.

For a later approved Linux test, use a dedicated unprivileged account, supervised
service cgroup with CPU/memory/disk limits, encrypted scratch storage and a
separate disposable machine. Verify service death also kills the child, check
for orphaned private copies and test the exact QEMU/OVMF build. The Python
worker alone cannot guarantee cleanup after controller death or power loss;
unlinking files is not secure erasure. A virtual machine with a restricted device
list is not a sandbox for arbitrary hostile QEMU binaries or host users.

Before integrating with [Agent Desk](AGENT-DESK.md), separately prove OS boot,
guest-only frame capture and authenticated input fencing, stop on lock/suspend,
and zero host cursor/focus interference. No guest application, API key, model
adapter or file-transfer channel is connected here.

References: [QEMU invocation](https://www.qemu.org/docs/master/system/invocation.html),
[QMP protocol](https://www.qemu.org/docs/master/interop/qmp-spec.html),
[QCOW2 format](https://www.qemu.org/docs/master/interop/qcow2.html),
[QEMU security](https://www.qemu.org/docs/master/system/security.html).
