# Private Fedora build-guest seed

`os/prepare_builder_seed.py` writes a small, nonbootable **CIDATA** CD image.
It does not start QEMU, install packages, generate a key pair, open a port,
download an image or run any build. This disc is **not** the AI Linux OS disk.
Use it only on a fresh disposable [Fedora Cloud Base x86-64 QEMU image](https://fedoraproject.org/cloud/download/)
with cloud-init, never on the Kinoite test disk or an existing machine.

## Prepare on Windows

Use a new, dedicated, short-lived OpenSSH Ed25519 key pair. Keep the private
key outside the checkout in a private directory accessible only to your
Windows user. Never copy it into the guest, seed, project or logs. The
generator takes only a regular `.pub` file with one bare key. It checks the
[Ed25519 wire format](https://www.rfc-editor.org/rfc/rfc8709.html#section-4)
and strips the comment. It does not establish key ownership, age or entropy.

From the project root with Python 3.12+, assuming an existing private local
NTFS directory and a public key there:

```powershell
python -B -m unittest discover -s tests -p "test_builder_seed.py" -v
$dir = 'D:\PrivateBuild'
$pub = Join-Path $dir 'disposable.pub'
$iso = Join-Path $dir 'builder-seed.iso'
python -B os/prepare_builder_seed.py --public-key $pub --output $iso
if ($LASTEXITCODE -ne 0) { throw 'Seed creation failed; do not attach an old file' }
Get-FileHash -Algorithm SHA256 -LiteralPath $iso
ssh-keygen -lf $pub -E sha256
tar.exe -tf $iso
```

**Default: no sudo grant.** For an explicitly authorized, isolated builder
that must install tools and run rootful Podman/image-builder, append
`--guest-admin` to the generation command **before running it**. That gives
`builder` passwordless sudo inside that guest only. Anyone holding the
matching private key can then administer that VM. Never use this option for
a shared guest or shipped disk.

Require a new path outside the checkout or under its ignored `.state/`.
The filesystem must support hard links. A fresh instance ID changes the
digest on each run. Compare the printed SHA-256 and **client public-key**
fingerprint to the independent checks above. A Joliet-capable libarchive
reader should show `meta-data` and `user-data` at the root, no other files.
No seed should be published or put in an application layer.

## Attach and verify

1. Verify the Fedora release signing key and signed checksum using the
   [Fedora download verification instructions](https://fedoraproject.org/cloud/download/).
   Pin the exact verified image and record its hash. Use a fresh disposable
   copy, never a host disk. No shared folders, clipboard, host devices,
   guest agent bridge, SSH agent forwarding or host credentials.
2. Attach the ISO as **read-only optical media** at first boot, with the
   Fedora virtual disk first in the boot order. The seed has no network
   configuration. For a no-network inspection use `-nic none`; that does
   not provide SSH. When local SSH is authorized, use only explicit loopback
   forwarding, e.g. [QEMU user networking](https://www.qemu.org/docs/master/system/invocation.html)
   `-nic user,restrict=on,hostfwd=tcp:127.0.0.1:2222-:22`. Never omit the
   bind address. Restricted mode blocks ordinary guest egress. Package
   downloads need separate, deliberate network access inside the builder.
3. Verify the **guest SSH host key** against its trusted console fingerprint,
   not against the client key printed by the generator. Use a fresh private
   known-hosts file, explicit identity, `IdentitiesOnly=yes`, no forwarding,
   and `builder` at `127.0.0.1` on the chosen port. Stop if verification is
   unavailable, the guest asks for a login password, or identity differs.
4. Inside the guest, check `cloud-init status --wait`, `cloud-id` and `id -un`.
   Require success, `nocloud` and `builder`. For the admin variant verify
   `sudo -n id -u` prints `0` and check `sudo -n sshd -T` for key-only
   authentication, denied root/password/keyboard-interactive access and
   disabled forwarding. The default variant should **not** allow
   `sudo -n id -u`. Stop on any mismatch. Building remains a separate,
   reviewed step; see [BUILD-IMAGE](BUILD-IMAGE.md).
5. A changed seed does not revoke a key already installed on disk. Retire
   the disposable guest, its working disk, seed and key pair together when
   finished. Never distribute a builder disk. Verify the resulting product
   separately with [BOOT-ACCEPTANCE](BOOT-ACCEPTANCE.md).

## Format and evidence

The [NoCloud](https://docs.cloud-init.io/en/latest/reference/datasources/nocloud.html)
seed uses [ECMA-119](https://ecma-international.org/publications-and-standards/standards/ecma-119/)
and a [Joliet](https://pismotec.com/cfs/jolspec.html) supplementary tree for
the exact hyphenated filenames. The [cloud-config](https://docs.cloud-init.io/en/latest/reference/modules.html)
uses JSON-compatible YAML, a locked `builder` account, no imported metadata
keys, and one guest-only [OpenSSH policy](https://man.openbsd.org/sshd_config).
There are no scripts, package directives, executable downloads, passwords or
private keys in the generated content. The tests inspect the volume label,
path tables, files, key handling and sudo opt-in. They do **not** verify
Fedora boot, cloud-init behavior, SSH availability or successful compilation.
