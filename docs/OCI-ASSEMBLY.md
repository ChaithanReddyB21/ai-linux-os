# Verified private OCI assembly

Runtime source: local commit ebf70cb. Later local documentation and the token counter are not included in the runtime payload. The cloud used a private temporary workspace after its persistent volume returned I/O errors. It independently read back the output on that temporary storage. The image is not on D: and might not survive cloud restart; retain the rehydration proof package.

- Base: quay.io/fedora/fedora-kinoite@sha256:447a48a902055630daa595912468d04172439470fcb0c6ecb3560c5f47a6496a
- Verified official base: 65 blobs, 3,350,514,707 bytes.
- Derived local unsigned OCI: 3,350,728,074 bytes. Verified 66 of 66 uncompressed layer digests and 68 of 68 stored content-addressed blobs independently.
- Index SHA-256: 2d062f678d2ea92fc4d8cece61373b531c60603344d1beafc0649df3cce58ec1
- Manifest SHA-256: c935f21c431dcf45f8ecb81d52c76fa248e87d262492f7929533ff265b504b2c
- Config SHA-256: 3d5451d8dee680181f00827233535515c424269470eed8ec3fdd9fd7d9cec414
- App tar SHA-256: a21496bc648f8c7583e9ad75c7efeed53a944f1e998512056b96ccf98f8e48cd

## Verified and not verified
The independent Linux suite passed 109/109. Offline QEMU direct-kernel guest smoke passed the actual launcher and workbench persistence across CLI restarts (QEMU-SMOKE.md). Do not conflate that with booting the OCI, an installed graphical Plasma desktop, a UEFI disk, or an installer. Full disk construction needs the normal Linux image builder with adequate stable scratch and disk tools. Current cloud lacks KVM, loop devices and those privileged tools, and Windows was not modified.

Next gate: on an authorized Linux builder, run the actual image lint and create a disposable QCOW2 or installer, then reach Plasma and run Workbench per BOOT-ACCEPTANCE.md. Never flash this OCI or point testing at the Windows system disk.