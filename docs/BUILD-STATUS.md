# Build checkpoint: 2026-12-14

Dusk is a Fedora Kinoite desktop in development. The source is public. There is no downloadable disk or installer yet.

## What booted

[GitHub Actions](https://github.com/ChaithanReddyB21/ai-linux-os/actions/runs/49292756174/job/151664178155) built a temporary QCOW2 and cold-booted the installed system twice under QEMU with UEFI and SELinux enforcing. Both boots verified the Dusk files, application labels and Workbench CLI. The second boot found the first boot's marker. The base disk stayed unchanged.

[A second build](https://github.com/ChaithanReddyB21/ai-linux-os/actions/runs/49314099754/job/151739259114) repeated those checks but could not confirm a Plasma session. The test had hidden the Wayland and D-Bus sockets it needed. The [revised check](https://github.com/ChaithanReddyB21/ai-linux-os/actions/runs/49333986014/job/151810595466) keeps home directories hidden while allowing the observer to see the session sockets. It checks a disposable account, not manual password login or the [optional Dusk layout](PLASMA-LAYOUT.md).

[The next installed test](https://github.com/ChaithanReddyB21/ai-linux-os/actions/runs/49352481895/job/151877251814) applied its test-only login settings after Fedora's first-run service. The disposable account kept a stable local Wayland Plasma session with SELinux enforcing. The VM returned a framebuffer, but it did not pass the nonblank check. No screenshot or disk was published. This is session evidence, not a visual review or proof of the normal first-run experience.

## What you can run

[Start the local Workbench](../README.md#open-the-workbench-on-windows) to try Today, routines, usage tracking and selected-file preview, copy and undo. Scheduling requires the Workbench process to stay running. Agent Desk control is tested with a simulated backend only.

## Before release

Verify manual login and the desktop layout, retain a checksummed image and test it in VMware Workstation. Verify guest-only input, stop and takeover before enabling real Agent Desk control. Do not install a test image on a primary disk.
