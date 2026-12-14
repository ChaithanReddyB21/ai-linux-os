#!/usr/bin/env python3
"""Prepare a nonbootable NoCloud CD for a private, disposable Fedora Cloud VM."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[1]
BLOCK = 2048
BLOCKS = 27  # 16 system, 3 descriptors, 4 path tables, 2 directories, 2 files
SSH_POLICY = """AllowUsers builder
PermitRootLogin no
AuthenticationMethods publickey
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
DisableForwarding yes
"""


def public_key(path: Path) -> tuple[str, str]:
    """Accept one bare OpenSSH Ed25519 public key. Never copy a comment."""
    if path.suffix.lower() != ".pub" or path.is_symlink() or not path.is_file():
        raise ValueError("select a regular Ed25519 public .pub file, not a link")
    with path.open("rb") as stream:
        data = stream.read(4097)
    if len(data) > 4096 or len(data.splitlines()) != 1 or b"\0" in data:
        raise ValueError("expected one public key line, at most 4096 bytes")
    fields = data.split(maxsplit=2)
    if len(fields) < 2 or fields[0] != b"ssh-ed25519":
        raise ValueError("expected a bare ssh-ed25519 public key")
    key = base64.b64decode(fields[1], validate=True)
    prefix = b"\0\0\0\x0bssh-ed25519\0\0\0\x20"
    if (len(key) != len(prefix) + 32 or not key.startswith(prefix)
            or not any(key[-32:]) or base64.b64encode(key) != fields[1]):
        raise ValueError("malformed Ed25519 public key")
    fingerprint = base64.b64encode(hashlib.sha256(key).digest()).rstrip(b"=").decode()
    return "ssh-ed25519 " + fields[1].decode(), "SHA256:" + fingerprint


def cloud_files(key: str, instance_id: str, guest_admin: bool) -> tuple[bytes, bytes]:
    # JSON is also YAML. Serialize data, never splice user-controlled YAML.
    account = {"name": "builder", "shell": "/bin/bash", "lock_passwd": True,
               "ssh_authorized_keys": [key]}
    if guest_admin:
        account["sudo"] = ["ALL=(ALL) NOPASSWD:ALL"]
    config = {
        "users": [account], "disable_root": True, "ssh_pwauth": False,
        "ssh_deletekeys": True, "allow_public_ssh_keys": False,
        "write_files": [{
            "path": "/etc/ssh/sshd_config.d/00-aios-builder.conf",
            "owner": "root:root", "permissions": "0600", "content": SSH_POLICY,
        }],
    }
    meta = {"instance-id": instance_id, "local-hostname": "aios-builder"}
    return ((json.dumps(meta) + "\n").encode(),
            ("#cloud-config\n" + json.dumps(config, indent=2) + "\n").encode())


# Minimal ECMA-119 + Joliet image. No platform SDK, mount or external ISO tools.
# Volume offsets below are zero-based. Both directory trees share file extents.
def both(number: int, width: int) -> bytes:
    return number.to_bytes(width, "little") + number.to_bytes(width, "big")


def record(name: bytes, sector: int, size: int, directory: bool = False) -> bytes:
    length = 33 + len(name) + (len(name) % 2 == 0)
    entry = bytearray(length)
    entry[0] = length
    entry[2:10] = both(sector, 4)
    entry[10:18] = both(size, 4)
    entry[18:25] = bytes((126, 12, 14, 0, 0, 0, 0))
    entry[25] = 2 if directory else 0
    entry[28:32] = both(1, 2)
    entry[32] = len(name)
    entry[33:33 + len(name)] = name
    return bytes(entry)


def descriptor(joliet: bool, table: int, root: int) -> bytes:
    desc = bytearray(BLOCK)
    desc[:7] = bytes([2 if joliet else 1]) + b"CD001\x01"
    encoding = "utf-16-be" if joliet else "ascii"
    width = 2 if joliet else 1
    desc[8:40] = "LINUX".ljust(32 // width).encode(encoding)
    desc[40:72] = "CIDATA".ljust(32 // width).encode(encoding)
    desc[80:88] = both(BLOCKS, 4)
    if joliet:
        desc[88:91] = b"%/E"
    desc[120:124] = desc[124:128] = both(1, 2)
    desc[128:132] = both(BLOCK, 2)
    desc[132:140] = both(10, 4)  # single path-table record for root
    desc[140:144] = struct.pack("<I", table)
    desc[148:152] = struct.pack(">I", table + 1)
    desc[156:190] = record(b"\0", root, BLOCK, True)
    desc[190:702] = " ".encode(encoding) * (512 // width)
    for start in (702, 739, 776):
        desc[start:start + 37] = (" ".encode(encoding) * (37 // width)).ljust(37, b"\0")
    desc[813:847] = (b"2026121400000000\0") * 2
    desc[847:881] = (b"0000000000000000\0") * 2
    desc[881] = 1
    return bytes(desc)


def seed_iso(meta: bytes, user: bytes) -> bytes:
    image = bytearray(BLOCKS * BLOCK)

    def put(sector: int, data: bytes) -> None:
        if not 0 < len(data) <= BLOCK:
            raise ValueError("seed extent must fit in one sector")
        start = sector * BLOCK
        image[start:start + len(data)] = data

    put(18, b"\xffCD001\x01")
    for joliet, table, root in ((False, 19, 23), (True, 21, 24)):
        put(16 + int(joliet), descriptor(joliet, table, root))
        for offset, endian in enumerate(("<", ">")):
            put(table + offset, struct.pack(endian + "BBIHBB", 1, 0, root, 1, 0, 0))
        names = (("meta-data".encode("utf-16-be"), "user-data".encode("utf-16-be"))
                 if joliet else (b"METADATA.;1", b"USERDATA.;1"))
        put(root, record(b"\0", root, BLOCK, True) + record(b"\x01", root, BLOCK, True)
            + record(names[0], 25, len(meta)) + record(names[1], 26, len(user)))
    put(25, meta)
    put(26, user)
    return bytes(image)


def prepare(key_file: Path, output: Path, guest_admin: bool = False) -> dict:
    if os.name == "nt" and any(p.drive.startswith("\\\\") for p in (key_file, output)):
        raise ValueError("use local paths, not UNC shares or device paths")
    if output.suffix.lower() != ".iso" or not output.parent.is_dir():
        raise ValueError("choose a new .iso in an existing private directory")
    target = output.parent.resolve(strict=True) / output.name
    if target.is_relative_to(ROOT) and not target.is_relative_to(ROOT / ".state"):
        raise ValueError("keep seeds outside the project or under ignored .state/")
    if target.is_symlink() or target.exists():
        raise ValueError("seed destination already exists")
    key, fingerprint = public_key(key_file)
    instance = "aios-builder-" + uuid.uuid4().hex
    image = seed_iso(*cloud_files(key, instance, guest_admin))
    with tempfile.TemporaryDirectory(prefix=".seed-", dir=target.parent) as tmp:
        staged = Path(tmp) / "seed.iso"
        with os.fdopen(os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                               | getattr(os, "O_BINARY", 0), 0o600), "wb") as stream:
            stream.write(image)
        os.link(staged, target)  # Atomic create, never overwrites an existing path.
    return {"kind": "nocloud-seed", "label": "CIDATA", "instance_id": instance,
            "user": "builder", "guest_admin": guest_admin, "key_fingerprint": fingerprint,
            "sha256": hashlib.sha256(image).hexdigest(), "boot_verified": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-key", type=Path, required=True, help="one Ed25519 .pub file")
    parser.add_argument("--output", type=Path, required=True, help="fresh private .iso path")
    parser.add_argument("--guest-admin", action="store_true",
                        help="allow builder passwordless sudo INSIDE the disposable guest")
    args = parser.parse_args()
    try:
        result = prepare(args.public_key, args.output, args.guest_admin)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Seed not created: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
