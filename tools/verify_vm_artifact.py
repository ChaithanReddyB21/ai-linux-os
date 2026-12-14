"""Check a *named* VM candidate. No discovery, execution, mounting or boot claim.

    python -I -B tools/verify_vm_artifact.py --manifest out/vm-artifact.json

Supply a local JSON object with exactly these fields, using independent builder
evidence for the size, SHA and architecture (angle brackets mean placeholders):

    {"version":1,"kind":"qcow2","architecture":"x86_64",
     "artifact":"out/<build>/<name>.qcow2","bytes":<integer>,"sha256":"<64 lower hex>"}

Alternatively use kind "iso" and a .iso file. Only a private, stable checkout
is supported. A matching digest is integrity relative to this manifest, NOT a
signature. Independently pin the builder's SHA before using a private test copy.
Headers do not prove OS identity, architecture, filesystem consistency, successful
installation, or boot. See docs/BOOT-ACCEPTANCE.md for the separate VM gates.
OCI index/manifest digests and direct-kernel tests do not satisfy this check.

Format references:
https://www.qemu.org/docs/master/interop/qcow2.html
https://ecma-international.org/publications-and-standards/standards/ecma-119/
https://github.com/tianocore/edk2/blob/master/MdePkg/Include/IndustryStandard/ElTorito.h
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import struct
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).absolute().parents[1]
DEFAULT_MANIFEST = "out/vm-artifact.json"
MAX_BYTES = 256 * 1024**3
SECTOR = 2048
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])", re.I)


class _Rejected(Exception):
    pass


def _check(condition, status):
    if not condition:
        raise _Rejected(status)


def _name(value, suffix):
    _check(type(value) is str and len(value) <= 512 and value.endswith(suffix), "unsafe_path")
    parts = value.split("/")
    _check(2 <= len(parts) <= 10 and parts[0] == "out", "unsafe_path")
    for p in parts:
        _check(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,126}", p) and
               not p.endswith(".") and not _RESERVED.fullmatch(p.split(".")[0]), "unsafe_path")
    return parts


def _stamp(info):
    _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_ino and
           not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
           "unsafe_file")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns if os.name == "posix" else getattr(info, "st_birthtime_ns", 0))


@contextmanager
def _named(root, parts, expected=None):
    """No globbing; anchor Linux opens. On Windows use trusted non-writable-by-others paths."""
    _check(root.is_absolute() and root != root.parent and ".." not in root.parts and
           not root.anchor.startswith(("//", "\\\\")), "unsafe_path")
    path = root.joinpath(*parts)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = None
    try:
        if os.name == "posix":
            flags |= os.O_NOFOLLOW
            fd = os.open(path.anchor, flags | os.O_DIRECTORY)
            for part in path.parts[1:-1]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
            name = path.name
        else:
            from ctypes import windll
            _check(windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 6), "unsafe_path")
            current = Path(path.anchor)
            for part in path.parts[1:]:
                current /= part
                attrs = windll.kernel32.GetFileAttributesW(str(current))
                if attrs == -1:
                    os.lstat(current)  # distinguish missing from permission failure
                    raise _Rejected("unsafe_path")
                _check(not attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT, "unsafe_path")
            name = path
        before = _stamp(os.lstat(name, dir_fd=fd))
        if expected is None:
            _check(0 < before[2] <= 4096, "manifest_invalid")
        else:
            _check(before[2] == expected, "size_mismatch")
        with os.fdopen(os.open(name, flags, dir_fd=fd), "rb", buffering=0) as stream:
            _check(_stamp(os.fstat(stream.fileno())) == before, "file_changed")
            yield stream, before[2]
            _check(_stamp(os.fstat(stream.fileno())) == before and
                   _stamp(os.lstat(name, dir_fd=fd)) == before, "file_changed")
    finally:
        if fd is not None:
            os.close(fd)


def _unique(pairs):
    _check(len(dict(pairs)) == len(pairs), "manifest_invalid")
    return dict(pairs)


def _manifest(root, manifest):
    parts = _name(manifest, ".json")
    _check(len(parts) == 2, "unsafe_path")
    with _named(root, parts) as (file, size):
        raw = file.read(size)
        _check(len(raw) == size, "file_changed")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    fields = {"version", "kind", "artifact", "bytes", "sha256", "architecture"}
    _check(type(data) is dict and set(data) == fields and type(data["version"]) is int and
           data["version"] == 1 and type(data["bytes"]) is int and
           0 < data["bytes"] <= MAX_BYTES and type(data["sha256"]) is str and
           re.fullmatch(r"[0-9a-f]{64}", data["sha256"]), "manifest_invalid")
    _check(data["architecture"] == "x86_64", "architecture_unsupported")
    _check(data["kind"] in ("qcow2", "iso"), "kind_unsupported")
    return data, _name(data["artifact"], "." + data["kind"])


def _digest(stream, size):
    checksum = hashlib.sha256()
    while size:
        block = stream.read(min(size, 2**20))
        _check(block, "file_changed")
        checksum.update(block)
        size -= len(block)
    return checksum.hexdigest()


def _read(stream, offset, length, size):
    _check(offset + length <= size, "header_truncated")
    stream.seek(offset)
    data = stream.read(length)
    _check(len(data) == length, "header_truncated")
    return data


def _qcow(stream, size):
    data = _read(stream, 0, 72, size)
    (magic, version, backing, name_len, bits, virtual, crypt, l1, table, refs,
     ref_clusters, snapshots, snap_table) = struct.unpack(">4sIQIIQIIQQIIQ", data)
    _check(magic == b"QFI\xfb" and version in (2, 3), "header_invalid")
    _check(not backing and not name_len, "backing_rejected")
    _check(not crypt, "encryption_rejected")
    _check(not snapshots and not snap_table, "snapshots_rejected")
    _check(0 < virtual <= MAX_BYTES and virtual % 512 == 0, "virtual_size_invalid")
    _check(9 <= bits <= 21, "cluster_invalid")
    cluster = 1 << bits
    header = _read(stream, 0, cluster, size)
    offset = 72
    if version == 3:
        incompatible, compatible, clear, order, offset = struct.unpack_from(">QQQII", header, 72)
        _check(not incompatible and compatible in (0, 1) and not clear, "features_rejected")
        _check(order <= 6 and offset in (104, 112) and not any(header[104:offset]), "header_invalid")
    # Only the feature name extension is accepted. Reject external data,
    # backing format, encryption headers, bitmaps and unknown extensions.
    table_seen = False
    while offset + 8 <= cluster:
        kind, length = struct.unpack_from(">II", header, offset)
        if not kind:
            _check(not length, "header_invalid")
            break
        _check(kind == 0x6803F857 and not table_seen and length and length % 48 == 0,
               "extension_rejected")
        table_seen = True
        offset += 8 + length
    else:
        raise _Rejected("header_invalid")
    _check(0 < 8 * l1 <= 32 * 1024**2 and virtual <= l1 * cluster * (cluster // 8)
           and ref_clusters > 0 and min(table, refs) >= cluster and
           table % cluster == refs % cluster == 0, "metadata_invalid")
    table_end = table + ((8 * l1 + cluster - 1) // cluster) * cluster
    refs_end = refs + ref_clusters * cluster
    _check(max(table_end, refs_end) <= size and (refs_end <= table or table_end <= refs),
           "metadata_invalid")
    return {"virtual_bytes": virtual, "qcow_version": version}


def _iso(stream, size):
    _check(size % SECTOR == 0 and _read(stream, 0, 4, size) != b"QFI\xfb", "header_invalid")
    primary = _read(stream, 16 * SECTOR, SECTOR, size)
    _check(primary[:7] == b"\x01CD001\x01", "header_invalid")
    blocks = int.from_bytes(primary[80:84], "little")
    _check(blocks == int.from_bytes(primary[84:88], "big") and
           19 <= blocks <= size // SECTOR and primary[128:132] == b"\0\x08\x08\0",
           "iso_geometry_invalid")
    volume_id = primary[40:72].upper()
    _check(not any(a in volume_id for a in (b"AARCH64", b"ARM64", b"PPC64", b"S390X", b"RISCV")),
           "architecture_conflict")
    boot = _read(stream, 17 * SECTOR, SECTOR, size)
    _check(boot[:7] == b"\x00CD001\x01" and
           boot[7:39].rstrip(b"\0 ") == b"EL TORITO SPECIFICATION", "boot_record_missing")
    lba = int.from_bytes(boot[71:75], "little")
    for index in range(18, min(blocks, 80)):
        descriptor = _read(stream, index * SECTOR, 7, size)
        _check(descriptor[1:] == b"CD001\x01", "header_invalid")
        if descriptor[0] == 255:
            break
    else:
        raise _Rejected("iso_terminator_missing")
    _check(index < lba < blocks, "catalog_invalid")
    catalog = _read(stream, lba * SECTOR, SECTOR, size)
    _check(catalog[0] == 1 and catalog[30:32] == b"\x55\xaa" and
           sum(struct.unpack_from("<16H", catalog)) % 65536 == 0, "catalog_invalid")

    def boot_entry(pos):
        image = int.from_bytes(catalog[pos + 8:pos + 12], "little")
        return catalog[pos:pos + 2] == b"\x88\x00" and index < image < size // SECTOR and image != lba

    # Require an EFI no-emulation entry in the first catalog sector. EFI alone
    # is not proof of x86_64, so neither format sets architecture_verified.
    if catalog[1] == 0xEF and boot_entry(32):
        return {"efi_entry": True}
    offset = 64
    while offset < SECTOR and catalog[offset] in (0x90, 0x91):
        flag, platform, count = struct.unpack_from("<BBH", catalog, offset)
        end = offset + (count + 1) * 32
        _check(count and end <= SECTOR, "catalog_invalid")
        if platform == 0xEF and any(boot_entry(p) for p in range(offset + 32, end, 32)):
            return {"efi_entry": True}
        if flag == 0x91:
            break
        offset = end
    raise _Rejected("efi_entry_missing")


def verify_vm_artifact(project_root=ROOT, manifest=DEFAULT_MANIFEST):
    """Return bounded JSON-compatible evidence. Only header_verified sets ok."""
    report = dict(ok=False, status="manifest_invalid", kind=None, artifact=None, bytes=None,
                  sha256=None, architecture=None, sha256_verified=False,
                  architecture_verified=False, boot_verified=False, installer_verified=False)
    stage = "manifest"
    try:
        root = Path(project_root)
        data, parts = _manifest(root, manifest)
        report.update({key: data[key] for key in ("kind", "artifact", "bytes", "architecture")})
        stage = "artifact"
        with _named(root, parts, data["bytes"]) as (stream, size):
            digest = _digest(stream, size)
            _check(digest == data["sha256"], "sha256_mismatch")
            report.update(sha256=digest, sha256_verified=True)
            evidence = (_qcow if data["kind"] == "qcow2" else _iso)(stream, size)
        report.update(ok=True, status="header_verified", **evidence)
    except _Rejected as exc:
        report["status"] = str(exc)
    except FileNotFoundError:
        report["status"] = stage + "_missing"
    except OSError:
        report["status"] = stage + "_unreadable"
    except (ValueError, TypeError, RecursionError, OverflowError, struct.error):
        report["status"] = stage + "_invalid"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST, help="project-relative out/<name>.json")
    result = verify_vm_artifact(ROOT, parser.parse_args().manifest)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
