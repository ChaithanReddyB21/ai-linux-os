# Building and proving the Kinoite alpha

**Source recipe, not a tested disk.** The current Windows checkout can validate and exercise the staged Workbench. It cannot produce or boot a Fedora disk by itself. All Linux commands below are for a separate disposable x86-64 Linux builder, NOT the Windows PC. No release, remote registry, automatic updater or hardware certification is implied.

## 1. Local checks (Windows or Linux, Python 3.12+)

Run from the repository root. Substitute `python3` for `python` on Linux.

    python -B os/build.py check
    python -B os/build.py smoke
    python -B os/build.py plan
    python -B os/build.py qcow2 --dry-run

`check` compiles the allowed Python sources in memory and checks the pinned base, launcher and TOML templates. `smoke` stages only those runtime files in a temporary directory and runs the packaged CLI with --help and status against disposable state. It does not launch a GUI. `plan` prints the QCOW2 command sequence with placeholder paths; do not paste those commands. Dry runs also check the host OS and executables and intentionally return nonzero for an unsupported builder. They do not fetch an image or invoke sudo.

## 2. Pinned inputs and build contract

The [Fedora Kinoite registry](https://quay.io/repository/fedora/fedora-kinoite?tab=tags) returned this **2026-12-23** snapshot:

- The rolling `:45` index had SHA-256 `6c3a00bc8823dfe5833f824330936771c8fce8511fb7432119d4278ce81e978e`. Its linux/amd64 child was `sha256:ef7547600a4bcb1d9812b0d8c89add76777179d3db9a19bdbe6d45f0888c87fd`. Only the immutable child reference is used by the recipe.
- The 37,634-byte child manifest and 10,786-byte config matched their descriptors by digest and size. The config digest was `sha256:4cd906a87003f43b5a9c3e6abaa3004e719ef110eba51012e511eec18063ef68` with `linux/amd64`, `containers.bootc=1` and version label `45.20261223.0`. The 65 layer descriptors total 3,355,196,077 compressed bytes; validating descriptors does not validate the layer bodies. Do not treat the version label as a registry tag.
- The prior Dec 22 child returned HTTP 404 on Dec 23. Rolling tags carry no retention promise; recheck this exact manifest and config immediately before queueing. Abort on any change or missing blob; never replace the digest at runtime. These metadata checks are not publisher-signature verification, a full layer pull, or a guest boot.

The digest identifies exact input bytes; it does not authenticate the publisher. Refresh deliberately: verify the supported Fedora version, registry origin, signatures, amd64 digest and bootc labels first, update the FROM line, then rerun every gate. Never silently fall back to a rolling tag. There is no package-manager install step inside the derivative.

`build.py` normalizes text line endings, preserves the pinned binary wallpaper, stages only its explicit APP, RECIPE and EXTRAS lists, records source hashes in `/usr/lib/ai-linux-os/BUILD-INFO.json`, fixes the Podman timestamp and names the local tag from those inputs. Add any future runtime module or UI asset to APP. No repository history, API key, local state or home directory should enter the build context. The VM password hash never enters the container. Record builder package versions and the final SHA-256 separately: disk UUIDs, salts, timestamps, installer repositories and tool versions can vary. This is a repeatable recipe, **not** a claim of bit-identical images.

Both the Containerfile and the standalone app-layer exporter include the reviewed [Dusk](PLASMA-LAYOUT.md) layout script and PNG under `/usr/share/ai-linux-os/dusk/`, plus the Agent Desk launcher in `/usr/share/applications/`. The editable SVG stays outside the build context. No renderer, download, panel replacement or automatic wallpaper selection is required. If replacing the PNG, review the artwork and metadata, update the digest in `os/build.py`, and repeat the desktop checks.

## 3. Linux build

Use an isolated, fully updated Fedora x86-64 builder with Python 3.12+, local rootful Podman, sudo, OpenSSL and the current [image-builder CLI](https://osbuild.org/docs/developer-guide/projects/image-builder/installation/) and its osbuild dependencies already provisioned. Allow substantial temporary storage for the base, build cache and virtual disk. Review the recipe before authorizing sudo. Run the script as a regular user. It uses sudo for Podman and image-builder so both see the same local container store. The initial pull needs a network connection. The Containerfile RUN step has networking disabled.

    python3 -B os/build.py smoke
    python3 -B os/build.py qcow2 --dry-run
    python3 -B os/build.py qcow2

The last command builds the local OCI image, checks runtime imports, CLI startup, both desktop entries, Dusk assets, browser and [bootc layout](https://bootc.dev/bootc/man/bootc-container-lint.8.html), then composes a [QCOW2 disk](https://osbuild.org/docs/user-guide/image-descriptions/bootc/qcow2/). Enter a unique temporary password for the unprivileged guest account `tester` twice at the terminal. It is hashed via OpenSSL stdin for the [VM blueprint](https://osbuild.org/docs/user-guide/blueprint-reference/). The disk and any build logs are private. For only the OCI build, use `python3 -B os/build.py image`; the container tag cannot be booted as a disk.

QCOW2 builds create a private folder under `out/dev-<source-id>-qcow2/`, check the artifact header and print a checksum. A previous output, including a partial failure, blocks replacement. Preserve it and retry in a fresh checkout. Never publish the tester disk. No image is pushed; `localhost/ai-linux-os:dev-...` is a development reference and will not deliver fleet updates.

### Why ISO creation is disabled

Both `python3 -B os/build.py iso` and `iso --dry-run` intentionally exit before staging, running tools or creating output. For a VM, use the QCOW2 preflight above. It does not produce an installer or a live ISO.

Although the [compatibility catalog](https://osbuild.org/docs/user-guide/image-descriptions/bootc/anaconda-iso/) lists `anaconda-iso`, the [reviewed image-builder CLI](https://github.com/osbuild/image-builder/blob/4b4f9e2cad717c0962854752d2e9b149b6ac9e41/cmd/image-builder/main.go#L426-L433) rejects both `anaconda-iso` and `iso` with `--bootc-ref`. Do not substitute `bootc-installer`: [that interface](https://osbuild.org/docs/developer-guide/projects/image-builder/usage/) needs a separately verified installer environment and a payload reference. This project has not qualified that path. The installer template remains a validated input, not an enabled build target.

## 4. Verify in a disposable VM only

1. Compare the printed digest with `sha256sum PATH_TO_ARTIFACT`. For QCOW2 also run `qemu-img info PATH_TO_DISK` and `qemu-img check -f qcow2 PATH_TO_DISK` while powered off. Reject unexpected backing files, errors or a different format.
2. Use a separate x86-64 UEFI VM with isolated firmware variables. Start with 4 vCPUs and 8 GiB as a **test configuration**, not a minimum claim. Disconnect networking, host shares, clipboard and physical device passthrough. Attach only a disposable copy of the QCOW2. Never attach the host disk. See [BOOT-ACCEPTANCE](BOOT-ACCEPTANCE.md) for separate installer acceptance criteria if that path is qualified later.
3. Confirm KDE Plasma, keyboard, display and files work offline and without an AI login. Record `cat /etc/os-release`, `uname -r`, `bootc status --json` and the source hashes. Inspect bootc status with appropriate guest privileges if required; never run Workbench as root.
4. As the guest user, run `ai-linux-os status` in Konsole. Launch **AI Linux OS Workbench** from KDE. Verify a terminal opens and the browser uses only a 127.0.0.1 URL. Confirm status, style and controls load. Stop with Ctrl+C in the terminal. State belongs under `$XDG_STATE_HOME/ai-linux-os` or `~/.local/state/ai-linux-os`; restart and check that a disposable Today item persists. Agent Desk must stay unavailable without a verified guest backend.
5. Record the image digest, tool versions, settings, launch result and failures. A valid disk header is not a successful boot. A successful VM boot is not bare-metal support. Do not advance to hardware until signed updates, Secure Boot, recovery media, previous-deployment boot and an independent user-data restore have been demonstrated. [OS rollback](https://bootc.dev/bootc/man/bootc-rollback.8.html) is not backup of [shared /var data](https://bootc.dev/bootc/bootc-filesystem.7.html).
