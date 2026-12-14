"""Verify raw Dusk disk parts offline and reassemble without replacing a file."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import BinaryIO

MANIFEST = "Dusk.parts.json"
SCHEMA = "dusk-disk-parts-v1"
BLOCK = 1024 * 1024
MAX_PART = 1800 * 1024 * 1024
MAX_DISK = 2**40


def require(ok: bool, why: str) -> None:
    if not ok:
        raise ValueError(why)


def is_digest(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))


def check_entry(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    require(not reparse and kind(info.st_mode), f"Not a plain entry: {path.name}")
    return info


def open_file(path: Path, size: int) -> BinaryIO:
    info = check_entry(path)
    require(info.st_size == size, f"Unexpected size: {path.name}")
    # O_NONBLOCK also prevents blocking if a FIFO is substituted on POSIX.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        require(stat.S_ISREG(opened.st_mode) and os.path.samestat(info, opened)
                and opened.st_size == size, f"Entry changed: {path.name}")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def unique_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate manifest key")
        result[key] = value
    return result


def read_manifest(folder: Path, trusted: str) -> dict:
    require(is_digest(trusted), "Supply an independently trusted lowercase SHA-256")
    path = folder / MANIFEST
    size = check_entry(path).st_size
    require(0 < size <= BLOCK, "Invalid manifest size")
    with open_file(path, size) as source:
        raw = source.read(size + 1)
    require(len(raw) == size and hashlib.sha256(raw).hexdigest() == trusted,
            "Manifest SHA-256 mismatch")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
    require(isinstance(data, dict) and set(data) == {"schema", "file", "bytes", "sha256", "parts"}
            and data["schema"] == SCHEMA and data["file"] in ("Dusk.qcow2", "Dusk.vmdk")
            and type(data["bytes"]) is int and 0 < data["bytes"] <= MAX_DISK
            and is_digest(data["sha256"]) and isinstance(data["parts"], list)
            and 1 <= len(data["parts"]) <= 999, "Invalid disk metadata")
    total = 0
    names = {MANIFEST}
    for number, part in enumerate(data["parts"], 1):
        name = f"Dusk.part{number:03d}"
        require(isinstance(part, dict) and set(part) == {"name", "bytes", "sha256"}
                and part["name"] == name and type(part["bytes"]) is int
                and 0 < part["bytes"] <= MAX_PART and is_digest(part["sha256"]),
                f"Invalid part metadata at position {number}")
        names.add(name)
        total += part["bytes"]
    require(total == data["bytes"], "Inconsistent total size")
    for entry in folder.iterdir():
        require(entry.name in names, "Unexpected file in parts directory")
        names.remove(entry.name)
    require(not names, "Missing disk part")
    return data


def copy_part(folder: Path, part: dict, output: BinaryIO) -> None:
    digest = hashlib.sha256()
    name = part["name"]
    remaining = part["bytes"]
    with open_file(folder / name, remaining) as source:
        while remaining:
            block = source.read(min(BLOCK, remaining))
            require(bool(block), f"Truncated part: {name}")
            digest.update(block)
            require(output.write(block) == len(block), "Short write")
            remaining -= len(block)
        require(not source.read(1), f"Part grew: {name}")
    require(digest.hexdigest() == part["sha256"], f"Part SHA-256 mismatch: {name}")


def assemble(folder: Path, destination: Path, trusted: str) -> Path:
    """Both directories must be local, user-controlled and not concurrently modified."""
    source_dir = check_entry(folder, directory=True)
    target_dir = check_entry(destination, directory=True)
    require(not os.path.samestat(source_dir, target_dir), "Use a separate output directory")
    data = read_manifest(folder, trusted)
    final = destination / data["file"]
    if os.path.lexists(final):
        raise FileExistsError(f"Refusing to overwrite {final.name}")

    temp = tempfile.NamedTemporaryFile(dir=destination, prefix=".dusk-", suffix=".partial",
                                       delete=False)
    staging = Path(temp.name)
    try:
        with temp as out:
            for part in data["parts"]:
                copy_part(folder, part, out)
            out.flush()
            os.fsync(out.fileno())
        # Re-read the persisted bytes; a digest of just the incoming stream is insufficient.
        with open_file(staging, data["bytes"]) as source:
            actual = hashlib.file_digest(source, "sha256").hexdigest()
        require(actual == data["sha256"], "Reassembled disk SHA-256 mismatch")
        if os.name == "nt":
            os.rename(staging, final)  # Windows rename refuses existing destinations.
        else:
            os.link(staging, final)  # POSIX rename would silently overwrite a racing writer.
        return final
    finally:
        staging.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("parts", type=Path, help="Dedicated directory of raw parts and manifest")
    parser.add_argument("destination", type=Path, help="Separate, existing private output directory")
    parser.add_argument("--manifest-sha256", required=True,
                        help="Trusted SHA-256 of the manifest, obtained independently")
    args = parser.parse_args()
    try:
        path = assemble(args.parts, args.destination, args.manifest_sha256)
    except (OSError, ValueError, RecursionError) as exc:
        parser.exit(1, f"Verification failed: {exc}\n")
    print(f"Verified disk bytes: {path.name}. Bootability was not tested.")


if __name__ == "__main__":
    main()
