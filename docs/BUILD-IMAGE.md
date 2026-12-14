# Building and proving the Kinoite alpha

**Source recipe, not a tested disk.** The current Windows checkout can validate and exercise the staged Workbench. It cannot produce or boot a Fedora disk by itself. All Linux commands below are for a separate disposable x86-64 Linux builder, NOT the Windows PC. No release, remote registry, automatic updater or hardware certification is implied.

## 1. Local checks (Windows or Linux, Python 3.12+)

Run from the repository root. Substitute `python3` for `python` on Linux.

    python -B os/build.py check
    python -B os/build.py smoke
    python -B os/build.py plan
    python -B os/build.py qcow2 --dry-run
    python -B os/build.py iso --dry-run

`check` compiles the allowed Python sources in memory and checks the pinned base, launcher and TOML templates. `smoke` stages only those runtime files in a temporary directory and runs the packaged CLI with --help and status against disposable state. It does not launch a GUI. `plan` prints both command sequences with placeholder paths; do not paste those commands. Dry runs also check the host OS and executables and intentionally return nonzero for an unsupported builder. They do not fetch an image or invoke sudo.

## 2. Pinned inputs and build contract

The [Fedora Kinoite registry](https://quay.io/repository/fedora/fedora-kinoite?tab=tags) reported the following **2026-12-14** snapshot for tag 45:

- Version 45.20261214.0. Multi-platform index: `sha256:6f643008131e50b1262e71ad95a5cec1d8cbbd94b0e740ba51ff9d3583fa393d`.
- Pinned linux/amd64 child: `sha256:447a48a902055630daa595912468d04172439470fcb0c6ecb3560c5f47a6496a` ([manifest](https://quay.io/api/v1/repository/fedora/fedora-kinoite/manifest/sha256:447a48a902055630daa595912468d04172439470fcb0c6ecb3560c5f47a6496a)). Registry labels: containers.bootc=1 and ostree.bootable=true. Reported packages include bootc 1.17.1, kernel 7.3.8, Plasma 6.8.4, Python 3.15.2, Firefox and tzdata. These are metadata checks, not boot evidence.

The digest identifies exact input bytes; it does not authenticate the publisher. Refresh deliberately: verify the supported Fedora version, registry origin, signatures, amd64 digest and bootc labels first, update the FROM line, then rerun every gate. Never silently fall back to a rolling tag. There is no package-manager install step inside the derivative.

`build.py` normalizes source line endings, stages only its explicit APP and RECIPE list, records source hashes in `/usr/lib/ai-linux-os/BUILD-INFO.json`, fixes the Podman timestamp and names the local tag from those inputs. Add any future runtime module or UI asset to APP. No repository history, API key, local state or home directory should enter the build context. The VM password hash never enters the container. Record builder package versions and the final SHA-256 separately: disk UUIDs, salts, timestamps, installer repositories and tool versions can vary. This is a repeatable recipe, **not** a claim of bit-identical images.

## 3. Linux build

Use an isolated, fully updated Fedora x86-64 builder with Python 3.12+, local rootful Podman, sudo, OpenSSL and the current [image-builder CLI](https://osbuild.org/docs/developer-guide/projects/image-builder/installation/) and its osbuild dependencies already provisioned. Allow substantial temporary storage for the base, build cache and virtual disk. Review the recipe before authorizing sudo. Run the script as a regular user. It uses sudo for Podman and image-builder so both see the same local container store. The initial pull needs a network connection. The Containerfile RUN step has networking disabled.

    python3 -B os/build.py smoke
    python3 -B os/build.py qcow2 --dry-run
    python3 -B os/build.py qcow2

The last command builds the local OCI image, checks runtime imports, CLI startup, desktop entry, browser and [bootc layout](https://bootc.dev/bootc/man/bootc-container-lint.8.html), then composes a [QCOW2 disk](https://osbuild.org/docs/user-guide/image-descriptions/bootc/qcow2/). Enter a unique temporary password for the unprivileged guest account `tester` twice at the terminal. It is hashed via OpenSSL stdin for the [VM blueprint](https://osbuild.org/docs/user-guide/blueprint-reference/). The disk and any build logs are private. For only the OCI build, use `python3 -B os/build.py image`; the container tag cannot be booted as a disk.

For an optional, **interactive VM installer**:

    python3 -B os/build.py iso --dry-run
    python3 -B os/build.py iso

This uses the documented [anaconda-iso compatibility target](https://osbuild.org/docs/user-guide/image-descriptions/bootc/anaconda-iso/), not a live desktop. The installer blueprint specifies neither a destination nor automatic partitioning. It may need extra network access to compose the installer. If unsupported by the installed CLI, stop; do **not** rename the target to bootc-installer. That [newer interface](https://osbuild.org/docs/developer-guide/projects/image-builder/usage/) requires a separate installer environment and payload, to be qualified before public release.

Disk builds create a private folder under `out/dev-<source-id>-qcow2/` or `out/dev-<source-id>-iso/`, check the artifact header and print a checksum. A previous output, including a partial failure, blocks replacement. Preserve it and retry in a fresh checkout. Never publish the tester disk. No image is pushed; `localhost/ai-linux-os:dev-...` is a development reference and will not deliver fleet updates.

## 4. Verify in a disposable VM only

1. Compare the printed digest with `sha256sum PATH_TO_ARTIFACT`. For QCOW2 also run `qemu-img info PATH_TO_DISK` and `qemu-img check -f qcow2 PATH_TO_DISK` while powered off. Reject unexpected backing files, errors or a different format.
2. Use a separate x86-64 UEFI VM with isolated firmware variables. Start with 4 vCPUs and 8 GiB as a **test configuration**, not a minimum claim. Disconnect networking, host shares, clipboard and physical device passthrough. Attach only a disposable copy of the QCOW2. For installer testing, use the ISO as optical media and exactly one fresh, empty virtual disk. Never attach the host disk. Remove optical media before booting the installed guest.
3. Confirm KDE Plasma, keyboard, display and files work offline and without an AI login. Record `cat /etc/os-release`, `uname -r`, `bootc status --json` and the source hashes. Inspect bootc status with appropriate guest privileges if required; never run Workbench as root.
4. As the guest user, run `ai-linux-os status` in Konsole. Launch **AI Linux OS Workbench** from KDE. Verify a terminal opens and the browser uses only a 127.0.0.1 URL. Confirm status, style and controls load. Stop with Ctrl+C in the terminal. State belongs under `$XDG_STATE_HOME/ai-linux-os` or `~/.local/state/ai-linux-os`; restart and check that a disposable Today item persists. Agent Desk must stay unavailable without a verified guest backend.
5. Record the image digest, tool versions, settings, launch result and failures. A valid disk header is not a successful boot. A successful VM boot is not bare-metal support. Do not advance to hardware until signed updates, Secure Boot, recovery media, previous-deployment boot and an independent user-data restore have been demonstrated. [OS rollback](https://bootc.dev/bootc/man/bootc-rollback.8.html) is not backup of [shared /var data](https://bootc.dev/bootc/bootc-filesystem.7.html).
