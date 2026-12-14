# Private Windows VM check

**No boot claim.** This launcher is for an already-built **AI Linux OS derivative**, not a stock Fedora builder, OCI layer, kernel smoke test, or Windows installation. It never discovers an image, installs QEMU, changes Windows settings, configures a network adapter or writes the source image. It does not start Workbench, Agent Desk or unattended installation.

## Required evidence

Use a trusted, private, non-shared checkout at `D:\AI-Linux-OS` on a local fixed drive. Keep other processes from modifying it. Use a normal user session with 64-bit PowerShell (tested with PowerShell 7) and trusted Python 3.12+ on PATH. Do not lower execution policy or run as administrator to bypass a failed check.

1. Follow [BUILD-IMAGE](BUILD-IMAGE.md) on an isolated Linux builder. Keep the exact derivative's SHA-256, byte length, source tag and provenance **separately**. Verify firmware pairing, source provenance and the x86-64 target there. A digest alone is not a publisher signature.
2. Retain the exact project-relative output path with forward slashes: `out/dev-<16 lowercase hex digits>-qcow2/<filename>.qcow2` or `out/dev-<16 lowercase hex digits>-iso/<filename>.iso`. Nested output directories are allowed. No drive, wildcard, traversal, link, device or renamed stock image. Do not enter boot credentials or tokens into a command line or receipt.
3. Provide `out/vm-artifact.json`, a single private JSON object per the [verifier](../tools/verify_vm_artifact.py). Required fields: `version` (integer 1), `artifact` (exact path above), `kind` (`qcow2` or `iso`), `bytes` (integer), `sha256` (64 lowercase hex digits), `architecture` (`x86_64`). Use independent builder evidence, not a digest guessed from a local file. The header check verifies neither CPU architecture nor the installed OS.
4. The separately provisioned portable runtime is required at `.state\vm-tools\qemu`. The launcher checks all 187 files against `.state\vm-tools\SHA256SUMS` and pins that receipt's SHA-256 to `bc27189f2f2f6bc8dbfcc214ccbc1eef0749318257023584b0d62f81c6ff68b9`. Modified, missing, linked or additional files fail the check. This reviewed QEMU 11.1.0 set has no PATH fallback. A future tool update needs independent review, not an automatically regenerated pin.

## Check, then choose whether to start

From PowerShell in the project root:

```powershell
$artifact = Read-Host 'Exact out/dev-... path from the build receipt'
$sha = Read-Host 'Independent SHA-256 from the derivative builder'
.\tools\Start-AI-OS-VM.ps1 -DryRun -Artifact $artifact -Sha256 $sha
```

With or without `-DryRun`, checking is the default. It validates the named file, receipt and portable runtime and prints the proposed [QEMU arguments](https://www.qemu.org/docs/master/system/invocation.html). It creates no run directory and runs neither QEMU nor the installer. Stop on missing evidence, unexpected paths or any mismatch. Do not copy and execute the printed arguments directly.

Only after the checks pass, in a **local interactive console**, with enough free RAM and disk space, explicitly run:

```powershell
.\tools\Start-AI-OS-VM.ps1 -Launch -Artifact $artifact -Sha256 $sha
```

Type `LAUNCH` at the prompt to authorize one run. The profile is q35 with software emulation (TCG), 4 virtual CPUs, 8 GiB RAM, isolated UEFI code and variable copies, 2D virtio video and a local display. TCG can be slow. No shared folders, remote display, clipboard integration, forwarded ports, passthrough, physical disks or guest agent. Use no personal credentials in the guest. This is a manual test environment, not a security boundary for untrusted code.

- **QCOW2:** a new full copy is rehashed and checked with [qemu-img](https://www.qemu.org/docs/master/tools/qemu-img.html) before use. Only the copy is writable. The standalone image must satisfy the verifier; backing chains, encryption, snapshots and unsupported features are rejected.
- **Installer ISO:** the rehashed optical copy is read-only. The sole hard disk is a newly created 48 GiB virtual disk. Boot from optical media once, then prefer the disk. Stop if any other disk appears or setup starts without confirmation. Never select a host drive. Reaching the installer is not an installed desktop. This launcher does not eject media or certify installed-only boot.

Use [BOOT-ACCEPTANCE](BOOT-ACCEPTANCE.md) to record actual KDE, UEFI and reboot evidence. Reboot **inside the guest** to test persistence during the same run. Shut down inside the guest before closing the window; keep PowerShell open until it exits. A zero exit code is not acceptance. Each launch starts fresh and leaves the private copies in a unique `.state\vm-run-<id>` directory, including after some failures. Budget space for the larger of virtual or source size (ISO: image plus 48 GiB), plus overhead. No previous run is automatically removed, mounted, reused or published.

## Check coverage

A disposable header-only QCOW2 test fixture exercised the read-only path with the reviewed portable runtime. The checks covered offline-only arguments, mismatched independent SHA-256, a stock-builder path, traversal, unexpected runtime files and damaged bytes. They did not run QEMU, start an installer or create a derivative. The interactive branch and a real desktop remain separate acceptance gates.
