#!/usr/bin/env python3
"""Export a deterministic application layer for a local OCI-only build.

No image pulls, registry pushes, or VM/device operations are performed.
The output is an app layer, not an OCI image or an installer.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path

from build import EPOCH, EXTRAS, GLASS_DIRS, HORIZON_DIRS, sources


def app_entries() -> tuple[dict[str, tuple[bytes, int]], dict]:
    files, image_tag = sources()
    data: dict[str, tuple[bytes, int]] = {
        "usr/lib/ai-linux-os/" + name.removeprefix("payload/"): (body, 0o644)
        for name, body in files.items() if name.startswith("payload/")
    }
    data["usr/bin/ai-linux-os"] = (files["ai-linux-os"], 0o755)
    data["usr/share/applications/ai-linux-os.desktop"] = (files["ai-linux-os.desktop"], 0o644)
    data["usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg"] = (
        files["payload/ui/mark.svg"], 0o644
    )
    for source, target in EXTRAS.items():
        data[target] = (files[source], 0o644)
    build_info = json.loads(files["payload/BUILD-INFO.json"])
    return data, {"base": build_info["base"], "tag": image_tag}


def write_layer(path: Path) -> dict:
    entries, metadata = app_entries()
    target = path.absolute()
    if not target.parent.is_dir():
        raise ValueError("Create the destination directory explicitly first")
    if target.exists() or target.is_symlink():
        raise FileExistsError("Layer output already exists")
    with tempfile.TemporaryDirectory(prefix=".aios-layer-", dir=target.parent) as temp:
        file = Path(temp) / "layer.tar"
        with tarfile.open(file, "w", format=tarfile.USTAR_FORMAT) as bundle:
            directories = {
                "usr/lib/ai-linux-os", "usr/lib/ai-linux-os/aios", "usr/lib/ai-linux-os/ui",
                "usr/share/ai-linux-os", "usr/share/ai-linux-os/dusk",
            }
            # Only theme-owned directories; never overwrite shared Plasma directories.
            directories.update((Path("usr/share/plasma/desktoptheme/dusk-glass") / d).as_posix()
                               for d in GLASS_DIRS)
            directories.update((Path("usr/share/plasma/desktoptheme/dusk-horizon") / d).as_posix()
                               for d in HORIZON_DIRS)
            for name in sorted(directories):
                record = tarfile.TarInfo(name)
                record.type = tarfile.DIRTYPE
                record.mode, record.mtime = 0o755, EPOCH
                record.uid = record.gid = 0
                bundle.addfile(record)
            for name, (body, mode) in sorted(entries.items()):
                record = tarfile.TarInfo(name)
                record.mode, record.mtime, record.size = mode, EPOCH, len(body)
                record.uid = record.gid = 0
                bundle.addfile(record, io.BytesIO(body))
        with tarfile.open(file, "r:") as verify:
            members = verify.getmembers()
            actual = {m.name: m for m in members if m.isfile()}
            if actual.keys() != entries.keys() or len(members) != len(actual) + len(directories):
                raise ValueError("Unexpected layer contents")
            for name, (body, mode) in entries.items():
                stream = verify.extractfile(actual[name])
                if stream is None or stream.read() != body or actual[name].mode != mode:
                    raise ValueError("Layer payload check failed")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        os.link(file, target)  # Atomic publication; refuses to overwrite an existing output.
    return {"kind": "application-layer", "boot_verified": False, "sha256": digest,
            "entry_count": len(entries), **metadata}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        result = write_layer(args.output)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
