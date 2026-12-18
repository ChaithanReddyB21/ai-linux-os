# Agent Desk: guest control broker

**Current status: no guest transport is installed.** Running the project does not
start a VM or use the owner's desktop. The broker can issue and revoke control
leases, validate individual inputs and limit how long it waits for a guest.
The tests use an in-memory adapter. They do not prove VM isolation, show a live
desktop, or control real apps.

From the project root, using Python 3.12:

```console
python -B -m aios.agent_desk
python -B -m unittest discover -s tests -p test_agent_desk.py -v
```

The first command only prints status. Without a verified backend, expect
`state: unavailable`, `available: false`, `connected: false` and `owner: none`.
`guest_only: true` describes the broker's routing policy, **not** proof that a guest exists.

Workbench > Agent Desk > Refresh (or `python -B -m aios status`) distinguishes
the configured adapter from the live guest connection and input owner. The
optional `agent.host_checks` snapshot only reports x86-64 Linux, the system
QEMU file checks, and whether a character device is visible at /dev/kvm.
On other platforms the last two checks are null. This never opens KVM,
starts QEMU, or grants control. Passing all three checks does not validate
device access, an image, a guest adapter, isolation, or readiness to launch.

## Control contract

Only the trusted local session controller may construct a desk, select an adapter,
grant a lease or transfer control. A model proposes actions; it never gets a lease
object, a transport handle, or direct access to the broker. Keep the owner controls
outside guest content. This is a single-process coordination primitive, not a
sandbox for untrusted Python or an authorization policy for online actions.

| Operation | Behavior |
| --- | --- |
| `AgentDesk().status()` | JSON-safe status; no lease, screen, guest identifiers or transport errors. |
| `AgentDesk(backend).start()` | Opens one fresh guest channel. Requires a fixed viewport between 1 and 16,384 pixels per dimension. No input is granted on startup. |
| `grant_agent(ttl_s=30)` | Issues a local lease only if the guest is ready and unowned. Cannot displace the human. |
| `takeover(ttl_s=60)` | Invalidates the old lease immediately. The human receives a new lease only after the guest acknowledges the new epoch and drains earlier input. |
| `send(lease, GuestInput(...))` | Accepts one complete click or navigation action (Tab, Escape, Up or Down). Rejects concurrent input instead of queueing it. No raw key-down, text, shell, clipboard or host-input interface. |
| `release()` | Revokes control and requires the guest to acknowledge an unowned epoch. No automatic hand-back. |
| `stop()` | Revokes locally first and requests channel shutdown independently of pending input. Repeated calls do not restart shutdown. Check the returned state; `stopping` is not confirmation and `fault` requires reconciliation. |

Each transition increments the epoch and cancels the preceding operation. A lease
is checked by object identity, not by caller-supplied fields. Lease lifetimes must
be positive and at most 120 seconds. Expiry is checked on use and status reads;
there is no idle polling thread. The adapter must also enforce the deadline
independently. Stop the session on lock, suspend, viewport changes or backend
disconnect; do not reissue a pre-suspend lease. That OS event wiring is **not**
implemented here.

Frame IDs must increase across the entire session, including takeover. The broker
rejects replayed frame numbers and out-of-range coordinates. It cannot establish
whether a purported new frame actually came from the guest. The trusted transport
must issue frame IDs, bind them to the guest and viewport, then reject unknown
or stale frames at the final write. A click can have external consequences;
obtain any required approval independently before dispatch.

## Failure handling

- The caller waits up to one I/O timeout (default 1 second, maximum 10), limited
  further by lease expiry. A failed operation can require one additional timeout
  for cleanup. These are wait budgets, not real-time scheduling guarantees.
- A missing, late or ambiguous acknowledgement faults the current session rather
  than retrying an action. Late replies cannot restore control. A previously
  committed action may still have happened; never retry a submission automatically.
- Stop invalidates pending authorization before waiting for close. If that close
  fails the result explicitly says shutdown is unconfirmed. Discard the old desk
  after stop or failure; use a new adapter and session for any restart.
- An in-process Python thread cannot force a stuck native driver to quit. The
  actual transport must use bounded I/O, honor cancellation, and provide a
  separate supervisor capable of terminating its disposable guest. The
  `guest_only` declaration is a deliberate opt-in, not authentication.

## Before enabling a real desktop

1. Provision a fresh local KVM guest with its own display, 2D video, disposable
   disk and no shared home, host clipboard, physical inputs or general host
   services. Use a private authenticated control path, not the owner's shared
   desktop. [QEMU display](https://www.qemu.org/docs/master/interop/dbus-display.html)
   describes guest console frames and input. [QEMU security](https://www.qemu.org/docs/master/system/security.html)
   distinguishes hardware virtualization from software emulation and restricts
   accelerated graphics to trusted guests. Missing KVM must not trigger a host fallback.
2. Implement `GuestBackend` with a fixed guest identity. Open starts unowned.
   Fence rejects older epochs, drains pending writes and releases pressed keys
   before acknowledging. Send checks epoch, frame and deadline immediately before
   acting. Close must be safe while another call is running and prevent a late
   open from reconnecting. One guest channel has one controller.
3. Route approved imports and reviewed exports separately. Never treat a VM
   reset as undo for a web request. Stop must also cancel separate browser, API
   and scheduler actions; this module controls only its guest channel.
4. Test on real Linux hardware while typing on the host. Exercise focus changes,
   denied access, takeover during input, stale frames, guest crashes, lock,
   sleep, resolution changes and repeated Stop. Require zero host input or
   clipboard leakage, no unapproved file changes, no automatic replay and
   no silent switch to host or cloud. Measure foreground latency, CPU and RAM.

Until those gates pass, leave the transport unconfigured.
