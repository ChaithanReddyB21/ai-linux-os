# Local Fedora builder setup

The official Fedora Cloud 45 upstream QCOW2 (606,732,288 bytes) verified against Fedora's published SHA-256:
50bdc5e70f6a24f540932d15411c1c6ae9fcfa40fb990d876d83c5cc823b2ad0.
The file and the portable QEMU 11.1.0 distribution are in ignored .state. The QEMU archive matched the publisher SHA-512 and independently documented WinGet SHA-256; the publisher certificate was expired. The installer was not executed. Verified extracted runtime receipt covered 187 files.

QEMU hardware acceleration responded to a diskless startup test but failed to boot this Fedora image's UEFI firmware. The stable local setup uses QEMU TCG. It reached Fedora 45 with kernel 7.2.11-300.fc45.x86_64, cloud-init finished, and a private local SSH connection succeeded against a host key matched to the guest serial console. Builder UID 1000 can use sudo inside the guest only. The 96 GiB disk is sparse and disposable. No physical Windows drives, shared folders, inbound public connections, VMware installers, or system-feature changes were used.

Start-IsolatedBuilder.ps1 defaults to read-only preflight; -Launch is required to boot a fresh builder overlay, -Hold keeps its process owned by the shell, and -BuildNetwork permits outbound package downloads. Only a chosen loopback SSH port is forwarded. NoCloud builder-seed.iso contains public login setup, not AI Linux OS. It and host keys are ignored and untracked. Do not use production credentials inside this builder.

Windows integrated: 129 passed, three platform-only skips. The user-facing Start-AI-OS-VM.ps1 refuses to start without a verified derivative ISO/QCOW2 and independent checksum. A booted upstream builder is not the derivative OS. Current next gate is provision Fedora image-builder and packages inside the guest, compose and verify a derivative disk, and boot a distinct Plasma test VM. No release has been pushed.