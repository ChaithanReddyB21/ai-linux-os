"""Private, single-platform Dusk export. No archive extraction; quiet fixed receipts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tarfile

MAN = "application/vnd.oci.image.manifest.v1+json"
IDX = "application/vnd.oci.image.index.v1+json"
CFG = "application/vnd.oci.image.config.v1+json"
LAYER = "application/vnd.oci.image.layer.v1.tar"
HEX = re.compile(r"[0-9a-f]{64}\Z")
META = 4 * 1024**2
LIMIT = 16 * 1024**3
CHUNK = 1024**2


def check(condition):
    if not condition:
        raise ValueError("rejected")


def pairs(items):
    d = {}
    for k, v in items:
        check(k not in d)
        d[k] = v
    return d


def obj(raw):
    value = json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=pairs,
                       parse_constant=lambda _v: check(False))
    check(type(value) is dict)
    return value


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def digest(v):
    check(isinstance(v, str) and v.startswith("sha256:") and HEX.fullmatch(v[7:]))
    return v[7:]


def desc(d, media):
    check(type(d) is dict and d.get("mediaType") in media and
          type(d.get("size")) is int and 0 < d["size"] <= LIMIT and
          not ({"urls", "data", "artifactType"} & d.keys()))
    return digest(d.get("digest")), d["size"]


def source(raw, iid, expected):
    check(HEX.fullmatch(iid) and 0 < len(raw) <= META and hash_bytes(raw) == digest(expected))
    m = obj(raw)
    check(type(m.get("schemaVersion")) is int and m["schemaVersion"] == 2 and
          m.get("mediaType") == MAN and not ({"subject", "artifactType", "manifests"} & m.keys()))
    cfg, sz = desc(m["config"], {CFG})
    check(cfg == iid and sz <= META and cfg != expected[7:])
    layers = m["layers"]
    check(type(layers) is list and 1 <= len(layers) <= 256)
    blobs = {expected[7:]: len(raw), cfg: sz}
    for entry in layers:
        h, n = desc(entry, {LAYER, LAYER + "+gzip", LAYER + "+zstd"})
        check(h not in (cfg, expected[7:]) and blobs.get(h, n) == n)
        blobs[h] = n
    total = sum(blobs.values())
    check(total + 16 * META < LIMIT)
    return blobs, len(layers)


def exact(stream, size):
    data = stream.read(size)
    check(len(data) == size)
    return data


def timestamps(data):
    # Go's tar writer can carry fractional timestamps. No path, link or size rewrites.
    found = set()
    while data:
        length, sep, _ = data.partition(b" ")
        check(sep and re.fullmatch(rb"[1-9][0-9]{0,3}", length))
        n = int(length)
        check(len(length) + 2 < n <= len(data))
        entry, data = data[len(length)+1:n], data[n:]
        match = re.fullmatch(rb"(mtime|atime|ctime)=-?[0-9]{1,12}(?:\.[0-9]{1,9})?\n", entry)
        check(match and match[1] not in found)
        found.add(match[1])
    check(found)


def private_file(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and 0 < st.st_size <= limit)
        result = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    return result


def scan(stream, blobs, iid, expected, nlayers):
    files, dirs, metadata = set(), set(), {}
    wanted = {"oci-layout", "index.json"} | {"blobs/sha256/" + h for h in blobs}
    pending = False
    for _ in range(2 * len(wanted) + 20):
        block = exact(stream, 512)
        if block == bytes(512):
            check(not pending and exact(stream, 512) == bytes(512))
            tail = stream.read(1024 * 32 + 1)
            check(len(tail) <= 1024 * 32 and len(tail) % 512 == 0 and not any(tail))
            break
        t = tarfile.TarInfo.frombuf(block, "utf-8", "strict")
        check(0 <= t.size <= LIMIT)
        if t.type == tarfile.XHDTYPE:
            check(not pending and 0 < t.size <= 4096)
            timestamps(exact(stream, t.size))
            check(not any(exact(stream, -t.size % 512)))
            pending = True
            continue
        pending = False
        path = t.name.removeprefix("./")
        if t.type == tarfile.DIRTYPE:
            path = path.removesuffix("/")
            check(path in ("", ".", "blobs", "blobs/sha256") and t.size == 0 and path not in dirs)
            dirs.add(path)
            continue
        check(t.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not t.linkname and path in wanted and path not in files)
        files.add(path)
        h = path[13:] if path.startswith("blobs/sha256/") else None
        meta = h is None or h == iid
        check((not h or blobs[h] == t.size) and (not meta or 0 < t.size <= META))
        sha, keep, left = hashlib.sha256(), bytearray(), t.size
        while left:
            data = exact(stream, min(CHUNK, left))
            sha.update(data)
            if meta:
                keep.extend(data)
            left -= len(data)
        check(not any(exact(stream, -t.size % 512)))
        if h:
            check(h == sha.hexdigest())
        if meta:
            metadata[path] = obj(keep)
    else:
        raise ValueError("missing tar terminator")
    check(files == wanted)
    check(metadata["oci-layout"] == {"imageLayoutVersion": "1.0.0"})
    idx = metadata["index.json"]
    check(type(idx.get("schemaVersion")) is int and idx["schemaVersion"] == 2 and
          idx.get("mediaType", IDX) == IDX and type(idx.get("manifests")) is list and
          len(idx["manifests"]) == 1 and not ({"subject", "artifactType"} & idx.keys()))
    iv = idx["manifests"][0]
    check(desc(iv, {MAN}) == (expected[7:], blobs[expected[7:]]))
    if "platform" in iv:
        check(iv["platform"]["os"] == "linux" and iv["platform"]["architecture"] == "amd64")
    config = metadata["blobs/sha256/" + iid]
    check(config.get("os") == "linux" and config.get("architecture") == "amd64")
    rootfs = config["rootfs"]
    d = rootfs["diff_ids"]
    check(rootfs["type"] == "layers" and type(d) is list and len(d) == nlayers)
    for v in d:
        digest(v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("raw")
    ap.add_argument("iid")
    ap.add_argument("store_digest")
    ap.add_argument("archive", nargs="?")
    args = ap.parse_args()
    try:
        with private_file(args.raw, META) as f:
            raw = f.read(META + 1)
        blobs, n = source(raw, args.iid, args.store_digest)
        if args.archive is None:
            # skopeo's OCI archive transport makes a temporary OCI layout AND the final tar.
            # Allow tariff for metadata, then keep 32 GiB free for subsequent disk composition.
            print(2 * (sum(blobs.values()) + 16 * META) + 32 * 1024**3)
        else:
            with private_file(args.archive, LIMIT) as f:
                scan(f, blobs, args.iid, args.store_digest, n)
            print("PASS PRIVATE_DERIVED_OCI_GRAPH")
    except (ValueError, KeyError, TypeError, OSError, RecursionError, OverflowError, tarfile.TarError):
        print("BLOCKED PRIVATE_DERIVED_OCI_GRAPH")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
