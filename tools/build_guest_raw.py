#!/usr/bin/env python3
"""Explicit Fedora builder fallback: bootc raw -> standalone QCOW2.

    python3 -I -B tools/build_guest_raw.py --plan
    python3 -I -B tools/build_guest_raw.py --build

Use --build only inside a private disposable x86_64 Linux builder with
image-builder, rootful Podman, openssl and qemu-img. No host devices or
registry pushes. The raw disk and QCOW2 both contain the tester account:
keep them private. Disk integrity checks do NOT establish successful boot.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def _module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    if not spec or not spec.loader:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


recipe = _module("aios_image_recipe", "os/build.py")
evidence = _module("aios_vm_evidence", "tools/verify_vm_artifact.py")


def paths(root, tag):
    name = tag.rsplit(":", 1)[-1]
    out = root / "out"
    return (out / (name + "-raw"),
            out / (name + "-qcow2") / "from-raw" / "ai-linux-os.qcow2",
            root / evidence.DEFAULT_MANIFEST)


def commands(tag, context, raw_dir):
    # Preserve the normal project's exact recipe and private VM blueprint.
    image, disk = recipe.commands("qcow2", tag, context, raw_dir)
    if disk[-1] != "qcow2":
        raise ValueError("Unexpected image-builder command")
    return image, disk[:-1] + ["raw"]


def conversions(raw, qcow):
    return [
        ["qemu-img", "convert", "-f", "raw", "-O", "qcow2", str(raw), str(qcow)],
        ["qemu-img", "check", "-f", "qcow2", str(qcow)],
        ["qemu-img", "compare", "-f", "raw", "-F", "qcow2", str(raw), str(qcow)],
    ]


def fresh(path):
    if path.exists() or path.is_symlink() or path.resolve() != path:
        raise ValueError(f"Refusing existing or linked output: {path}")


def regular(path):
    if (path.resolve(strict=True) != path or not path.is_file()
            or path.stat().st_nlink != 1 or not 0 < path.stat().st_size <= evidence.MAX_BYTES):
        raise ValueError(f"Expected a private regular file: {path}")


def select_raw(directory):
    candidates = list(directory.rglob("*.raw"))
    if len(candidates) != 1:
        raise ValueError("Expected exactly one new .raw file")
    raw = candidates[0]
    regular(raw)
    if raw.stat().st_size % 512:
        raise ValueError("Raw size is not sector aligned")
    return raw


def convert(root, raw, qcow, manifest):
    regular(raw)
    fresh(qcow)
    fresh(manifest)
    for command in conversions(raw, qcow):
        print(shlex.join(command), flush=True)
        subprocess.run(command, check=True)
        regular(qcow)
    with qcow.open("rb") as disk:
        sha = hashlib.file_digest(disk, "sha256").hexdigest()
    record = dict(version=1, kind="qcow2", architecture="x86_64",
                  artifact=qcow.relative_to(root).as_posix(), bytes=qcow.stat().st_size, sha256=sha)
    body = json.dumps(record, indent=2) + "\n"
    # Validate with the launcher's independent reader before publishing a local
    # receipt. A failed comparison, backing file or size mismatch leaves no receipt.
    with tempfile.NamedTemporaryFile(dir=manifest.parent, prefix="raw-", suffix=".json",
                                     mode="w", encoding="utf-8", delete_on_close=False) as tmp:
        tmp.write(body)
        tmp.close()
        proof = evidence.verify_vm_artifact(root, Path(tmp.name).relative_to(root).as_posix())
        if not proof["ok"] or proof.get("virtual_bytes") != raw.stat().st_size:
            raise ValueError("QCOW2 header, digest or virtual size rejected: " + proof["status"])
    with manifest.open("x", encoding="utf-8") as saved:
        saved.write(body)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--plan", action="store_true", help="print commands only (default)")
    choice.add_argument("--build", action="store_true", help="run inside a disposable Fedora builder")
    args = parser.parse_args()
    files, tag = recipe.sources()
    raw_dir, qcow, manifest = paths(ROOT, tag)
    if not args.build:
        for cmd in (*commands(tag, Path("PRIVATE/context"), raw_dir),
                    *conversions(raw_dir / "OUTPUT.raw", qcow)):
            print(shlex.join(cmd))
        print("Plan only. No artifacts created or boot verified.")
        return
    recipe.preflight("qcow2")
    if os.geteuid() == 0 or not shutil.which("qemu-img"):
        raise RuntimeError("Run as a regular builder user with qemu-img available")
    os.umask(0o077)
    for target in (raw_dir, qcow.parent, manifest):
        fresh(target)
    with tempfile.TemporaryDirectory(prefix="aios-raw-") as tmp:
        context = Path(tmp) / "context"
        recipe.stage(context, files)
        recipe.blueprint("qcow2", context.parent)
        raw_dir.mkdir(mode=0o700, parents=True)
        qcow.parent.mkdir(mode=0o700, parents=True)
        for cmd in commands(tag, context, raw_dir):
            print(shlex.join(cmd), flush=True)
            subprocess.run(cmd, check=True)
    result = convert(ROOT, select_raw(raw_dir), qcow, manifest)
    print(json.dumps(result, indent=2))
    print("Private disk and receipt created. Boot, installation and KDE are NOT verified.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"Raw fallback stopped: {exc}")
