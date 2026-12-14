# Dusk: offline Anaconda defaults for a Fedora 45 VM

This directory is a source and staging check. It neither builds an installer nor
makes an existing disk safe to install over. Never test on a physical disk.

## Two separate inputs

* **Installer:** a distinct Fedora 45 x86-64 bootable container with Anaconda
  and a tested UI, the installer and dmsquash-live initrd modules, a single
  kernel and matching initramfs under /usr/lib/modules, shim and GRUB EFI
  files, and the ISO tools. Pin the base digest, review its dependencies and
  verify it separately. The upstream Rawhide example is not a Fedora 45 image
  or a secure release configuration. Do not import its empty-password recipe.
* **Payload:** the approved local Dusk bootc image. The tag below identifies a
  development build, not a trust anchor. Verify the image identity independently
  before compose and after extraction. The localhost update target does not
  constitute a remote update service. Do not ship this fixture as a release.

Use this file **only in the installer**, at the exact path shown:

```Dockerfile
COPY --chmod=0644 interactive-defaults.ks /usr/share/anaconda/interactive-defaults.ks
```

After both containers have been independently verified in the same isolated
local image store, the upstream command shape for this test is:

```sh
image-builder build \
  --bootc-ref localhost/dusk-installer:fedora45-v1 \
  --bootc-installer-payload-ref localhost/ai-linux-os:dev-121b2bc29264ef4a \
  --bootc-default-fs ext4 generic-iso
```

This is not the disk build command. The first reference supplies the installer
root filesystem. The second is embedded in its containers-storage. Only the
source in the defaults file takes the transport prefix. The target does not.
The filesystem option does not select a user's installation destination.

## Guard before parsing

Run from this directory on Linux. Use a trusted, immutable staging path to an
unpacked installer root, not a running system or an untrusted mounted image.
Use a private scratch area for the tests.

```sh
python3 -I -B test_defaults.py -v
python3 -I -B check_defaults.py --f45
python3 -I -B check_defaults.py --root "$EXTRACTED_INSTALLER_ROOT" --f45
```

The optional syntax dependency must be available to the isolated interpreter
for both `--f45` commands; use a preprovisioned interpreter with pykickstart
supporting F45. The source was tested with pykickstart 3.78, F45 handler.
The exact-byte check needs no dependencies. It runs before the parser and
allows just one reviewed line with LF. No extra commands, comments, scripts,
storage directives, account settings or includes are allowed. The installed
check also rejects symlinked components, unsafe file modes, hard links and
staged /ks.cfg or /run/install/ks.cfg overrides.

## What still requires testing

Fedora 45 Anaconda reads these interactive defaults only in the absence of
higher-priority Kickstart inputs. Do not pass inst.ks, inst.cmdline or any
other automated-install option. Reject unreviewed menu entries, external
OEMDRV disks, injected /run/install/ks.cfg, automatic partitioning or
confirmation bypasses, alternate boot arguments and installer-side scripts.
Check the rendered BIOS **and** UEFI menus and the actual kernel command line:
upstream generic ISO default arguments include enforcing=0. Use only reviewed
literal custom entries. Require SELinux enforcing in the guest.

Boot offline on an isolated disposable VM without host storage or shares,
first with no target disk. Then use a new disposable virtual disk and verify
a real destination-selection and confirmation screen, cancel without modifying
the disk, and verify its digest. An approved install trial is a separate gate:
remove installation media, boot twice, check the Dusk identity, persistence,
mount services, SELinux and desktop login. No static check proves these steps.

## Source contracts

* [Image Builder generic ISO and offline payload](https://github.com/osbuild/image-builder/blob/c8ac1a5b8fa38b4cccb528a41c98137bfa2cc7b5/doc/20-advanced/20-bootc/10-isos.md)
* [Container-based ISO defaults](https://github.com/osbuild/image-builder/blob/c8ac1a5b8fa38b4cccb528a41c98137bfa2cc7b5/pkg/image/container_based_iso.go)
* [Fedora 45 Anaconda startup selection](https://github.com/rhinstaller/anaconda/blob/fedora-45/pyanaconda/startup_utils.py)
* [Fedora 45 bootc deployment](https://github.com/rhinstaller/anaconda/blob/fedora-45/pyanaconda/modules/payloads/payload/rpm_ostree/installation.py)
* [F45 syntax](https://github.com/pykickstart/pykickstart/blob/master/pykickstart/commands/bootc.py)

The Fedora 45 interactive defaults file is deprecated upstream. Revalidate
startup selection and syntax before changing Anaconda or the target release.
