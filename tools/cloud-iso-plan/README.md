# Dusk F45 offline installer plan gate

This is a **read-only engineering check**, not an ISO builder, installation
command, or approval to boot media. `os/build.py iso` must remain disabled.
The included manifest is synthetic, derived from the reviewed
[generic-iso implementation](https://github.com/osbuild/image-builder/blob/4b4f9e2cad717c0962854752d2e9b149b6ac9e41/pkg/image/container_based_iso.go)
and [storage stages](https://github.com/osbuild/image-builder/blob/4b4f9e2cad717c0962854752d2e9b149b6ac9e41/pkg/manifest/os_from_container.go).
A real two-input plan has not been qualified. Do not use the synthetic file
as an osbuild input or take a passing unit test for an image build.

From the checkout root, on Linux:

```text
python3 -I -B tools/cloud-iso-plan/test_validate.py -v
python3 -I -B tools/cloud-iso-plan/validate.py PLAN_JSON INSTALLER_IMAGE_ID DUSK_IMAGE_ID
```

The second invocation needs a *real*, local, unmodified JSON file of at most
1 MiB from the reviewed Image Builder's `manifest generic-iso` operation and
two different, independently verified local Podman image IDs
(`sha256:` plus 64 lowercase hexadecimal digits). Never read the expected IDs
from the plan itself. Registry manifest digests and the Dusk source tag are
not substitutes for local image IDs. The gate invokes no builder and does
not authenticate images or inspect their files. Repeat the check on the
manifest actually exported by a future compose and compare with the approved
plan, accounting for the randomized FAT serial.

## Required inputs

* `--bootc-ref localhost/dusk-installer:fedora45-v1`: a **separate** Fedora 45
  Anaconda WebUI installer and build environment, x86_64 kernel
  `7.3.8-300.fc45.x86_64` and matching live/Anaconda initramfs. Candidate
  [Fedora 45 amd64 base](https://quay.io/api/v1/repository/fedora/fedora-bootc/manifest/sha256:057ffd11f16249e44cdb78540b3fdf1b5ef14b96f4c091c22dd1bf1c49e10db9)
  is **not** that installer. Verify publisher, RPM signatures, recipe, final
  image ID, staged interactive Kickstart and the exact builder separately.
* `--bootc-installer-payload-ref localhost/ai-linux-os:dev-121b2bc29264ef4a`:
  reviewed Dusk OCI payload (source `8402d1ae1f0ea0ddd40c282299a609737cc2c3be`),
  not a tester VM, QCOW2 or distribution base. The plan must embed only that
  payload to local container storage. Verify Anaconda reads the same name
  with the `containers-storage:` source prefix. This development tag does
  **not** supply a production update channel.
* Both inputs already present in the same local container store; no automatic
  provisioning, remote sources or unreviewed stages. Read the
  [upstream ISO guide](https://osbuild.org/docs/developer-guide/projects/image-builder/advanced/bootc/isos/).
  The installer environment needs the following explicit
  `/usr/lib/image-builder/bootc/iso.yaml` menu contract:

```yaml
label: DUSK_F45_X86_64
grub2:
  timeout: 5
  entries:
    - name: Install Dusk (offline)
      linux: /images/pxeboot/vmlinuz root=live:CDLABEL=DUSK_F45_X86_64 rd.live.image enforcing=1 inst.webui
      initrd: /images/pxeboot/initrd.img
```

Generic ISO generation serializes a dormant `enforcing=0` fallback. The
[EFI](https://github.com/osbuild/osbuild/blob/main/stages/org.osbuild.grub2.iso)
and [legacy](https://github.com/osbuild/osbuild/blob/main/stages/org.osbuild.grub2.iso.legacy)
GRUB generators expand `${root}` to the fallback. This gate rejects that
placeholder, extra entries, alternate default menus and substitutions:
only the literal enforcing entry above is allowed on both paths. Check the
actual generator versions and both rendered GRUB files independently;
reject any permissive, remote or unattended boot path. A manifest does not
prove the media contents, the guest's runtime mode, or signature validity.

**Before enabling installation:** reconcile any plan mismatch against the
pinned source, not by widening the checks blindly. Inspect ISO boot catalog,
EFI filesystem and embedded container identity. Boot offline with fresh UEFI
variables and one empty disposable virtual disk only. Verify enforcing mode,
interactive destination confirmation and local user creation. Eject media;
require two cold boots, payload identity, persistent state, SELinux enforcing,
healthy `systemd-remount-fs.service` and an actual Plasma desktop per
[BOOT-ACCEPTANCE](../../docs/BOOT-ACCEPTANCE.md). Never test on a host disk.

