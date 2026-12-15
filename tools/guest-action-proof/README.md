# First guest-only action: test scaffolding

Tracks [issue #6](https://github.com/ChaithanReddyB21/ai-linux-os/issues/6). This directory is experimental test code. It is not part of the installed package and does not start a guest or enable Agent Desk controls.

The proposed live acceptance test uses a separate offline guest, an already-focused synthetic app with two visible states, and one explicitly authorized Tab. A fresh guest frame before and after must show the expected transition. An acknowledgement from QEMU alone is not evidence of a UI change. The old lease must also reject further input after takeover or Stop.

The host witness uses a fresh owner-only fixture directory and a synthetic file. It checks file identity and bytes while an independent heartbeat spans the action. That is not evidence about real host focus, pointer or keyboard. Native host focus/input checks remain separate. No production browser controls, network, clipboard, arbitrary commands, real user files, or image uploads are part of the test.

Run synthetic host-witness checks from this directory:

```sh
python3 -B -m unittest -q test_host_canary.py
```

Run all fixture tests from the repository root. They use mocked adapters and synthetic pixels only:

```sh
python3 -I -B -O -c 'import sys,unittest; root=sys.argv.pop(1); sys.path[:0]=[root,root+"/tools/guest-action-proof"]; unittest.main(module=None,argv=["unittest","test_host_canary","test_frame_gate","test_tab_backend","test_dusk_tab_ui","test_guest_scanout","test_guest_tab_seat","test_witness_coordinator","test_qmp_receipt"])' "$PWD"
```

The guest fixture refuses to connect to Wayland unless it receives the explicit test flag and a root-owned, nonce/boot/UID-bound guest marker in an installed disposable Dusk environment. The trusted test harness still needs to provision that marker, authenticate the private guest channel, connect the frame and Tab gates, and verify real host focus independently. Do not launch any fixture against a normal desktop.

The scanout check recognizes only the synthetic fixture’s exact pixels at supported 1× geometry. It keeps numeric bounds and a state label, not frame bytes. This is not the channel-identity or approval check: the live harness must still authenticate that the captures belong to the same disposable guest, were taken before/after the one dispatch, and were freshly acknowledged. Missing, duplicate, shifted, or ambiguous fixture pixels fail closed.

The marker helper and witness coordinator are also test-only. The marker is tied to the exact disposable seat, boot, UID, and nonce. The receipt decoder bounds records and rejects duplicate JSON keys, unknown request identities, and unexpected events; recognizing a greeting or acknowledgment is **not** monitor authentication. The final harness still needs a supervisor-owned monitor bound to its real QEMU child, one dedicated virtual keyboard, and runtime-qualified private capture. These components do not connect to or start a VM on import.
