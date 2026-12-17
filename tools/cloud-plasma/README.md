# Optional ephemeral Fedora/Plasma probe — prototype

This is a dry-staged experiment, **not** a verified boot or an installable image.
**Guest-only diagnostic:** the direct QEMU kernel command line requests
`enforcing=0` for this disposable guest. The flattened SquashFS root may lack
the SELinux labels or policy state of a real deployment. This option asks
SELinux to log rather than enforce denials; it does not repair file labels,
verify that policy loaded, or prove an enforcing boot. The guest unit also
requires this exact diagnostic parameter. No host security setting,
repository image recipe, account, bootloader, or release configuration changes.
A real release must pass a separate enforcing boot of the deployed bootc image.
The VM uses unaccelerated virtio-vga. Neither the KWin compositor nor the
Qt Quick scene graph is forced to a backend; these are separate selections.

It is independent of ordinary CI and does not alter the product's boot defaults.
It is deliberately limited to a public project, the project owner's actor and
triggering actor, the dedicated `cloud-plasma-verify` branch and a standard
GitHub-hosted x86-64 Ubuntu runner. A push to this exact branch is opt-in and
triggers the experiment; do not push there merely to store a draft.
Workflow dispatch generally requires the workflow to exist on the default
branch, even though this job only runs on the dedicated branch. A GitHub App
identity is not the owner and should be skipped, not silently allowed.

The runner installs packages only on its ephemeral VM, builds the pinned
Kinoite-based project image with the repository's narrow build context, and
adds a locked, non-admin user and test session only in a disposable writable
container layer. It packs a read-only SquashFS without duplicate OSTree objects.
Root access is limited to package management, rootful container/image assembly,
reading the mounted test root and packing it. QEMU runs as the ordinary runner
user, with TCG, no networking, no shared host directories, no USB passthrough
and exactly one read-only virtual drive. Temporary guest writes go to RAM.
There are no deployments, releases, account credentials, workflow secrets,
GitHub cache entries or uploaded artifacts. Checkout uses a read-only token
without persisting it. The PNG stays on the ephemeral runner; only its SHA-256,
dimensions and nonpersonal evidence reach the log. No pixels are published.

For diagnosis only, the guest writes proof on ttyS0 and kernel/manager
messages on a separate ttyS1. The runner retains neither. On failure the host
prints only a fixed vocabulary of observed checkpoints and unit hints. These
are not proof and never include raw messages. SWITCH_ROOT is the last initrd
checkpoint **before** attempting the handoff. SESSION_EXEC indicates the
unprivileged script began; CLI_START is not a successful status check.
Workbench status is now independent of user D-Bus startup. The user bus has a
180-second guest wait inside the original 550-second host budget.

A passing check requires the pinned kernel and non-root Workbench CLI response,
an active Wayland seat on VT1, a user-owned Wayland socket, both real KWin and
plasmashell D-Bus owners matched to their Linux executables and UID, the shell's
introspection interface, and consecutive stable probes bracketing a nonblank
framebuffer read through a local QMP socket. An SDDM login screen, kernel
banner, command-line check or single application is insufficient. A digest
does not establish that the appearance is correct; a separately approved,
private visual review is still needed. This is **direct kernel loading**. It
does not validate UEFI, the bootloader, bootc deployment, ISO installation,
persistence, a specific custom layout, or physical hardware.

Budget: job limit 40 minutes, 5 GiB guest, 2 GiB RAM-backed guest overlay,
4 GiB maximum compressed image, 4 MiB maximum frame and no artifacts. Free
space is checked at multiple points. If the published 14 GB standard disk
cannot accommodate OCI extraction and packing, stop; do not remove hosted
tools, switch to a paid runner or weaken the checks. No guarantee is made
about peak OCI layer storage, TCG timing, SELinux labeling on temporary mounts,
PAM/logind session behavior or the first real graphical boot. If this current
digest changes, manually re-verify module dependencies, kernel checksum, plasma
entrypoint and all checks before updating the probe.

References:
- https://docs.kernel.org/admin-guide/kernel-parameters.html
- https://doc.qt.io/qt-6/qtquick-visualcanvas-adaptations.html
- https://community.kde.org/KWin/Environment_Variables
- https://docs.github.com/en/actions/reference/runners/github-hosted-runners
- https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows
- https://osbuild.org/docs/developer-guide/projects/image-builder/usage/
- https://github.com/osbuild/bootc-image-builder
- https://www.qemu.org/docs/master/system/linuxboot.html
- https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html
