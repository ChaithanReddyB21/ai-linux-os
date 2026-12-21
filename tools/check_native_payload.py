#!/usr/bin/env python3
"""Check a private Dusk app-layer tar against its Containerfile. Never extract or execute it."""
from __future__ import annotations

import argparse
from collections import deque
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "os"))
from build import sources

MAX_LAYER = 128 * 1024**2
MAX_FILES = 2048
BASE_TOOLS = ("usr/bin/kdialog", "usr/bin/firefox", "usr/bin/xdg-open", "usr/bin/python3")
STYLE_TOOLS = ("usr/bin/systemsettings", "usr/bin/kcmshell6")


def demand(condition, reason):
    if not condition:
        raise ValueError(reason)


def clean(name):
    return bool(re.fullmatch(r"[a-zA-Z0-9._/-]+", name)) and all(
        part not in ("", ".", "..") for part in name.split("/")
    )


def expected(files):
    """Only straightforward two-argument COPYs are supported. Review new recipe dialects explicitly."""
    entries = {}
    copies = 0
    copied_sources = set()
    recipe = files["Containerfile"].decode().splitlines()
    for line in recipe:
        keyword = line.lstrip().split(maxsplit=1)[:1]
        if not keyword or keyword[0].upper() not in ("ADD", "COPY"):
            continue
        fields = line.split()
        demand(len(fields) == 3 and fields[0] == "COPY", "unsupported copy instruction")
        source, dest = fields[1:]
        demand(dest.startswith("/") and clean(dest[1:].removesuffix("/"))
               and clean(source.removesuffix("/")), "invalid copy path")
        if source.endswith("/"):
            demand(dest.endswith("/"), "ambiguous directory destination")
            batch = [(dest[1:] + p[len(source):], p) for p in files if p.startswith(source)]
        else:
            demand(source in files and not dest.endswith("/"), "missing or ambiguous copy")
            batch = [(dest[1:], source)]
        demand(batch, "empty copy")
        for path, src in batch:
            copied_sources.add(src)
            body = files[src]
            demand(clean(path) and path.startswith("usr/"), "invalid installed path")
            demand(path not in entries, "multiple writers for one installed file")
            demand(path not in BASE_TOOLS + STYLE_TOOLS, "Dusk shadows a base prerequisite")
            # build.stage and export_layer use 0755 solely for this entry point.
            entries[path] = (body, 0o755 if path == "usr/bin/ai-linux-os" else 0o644)
        copies += 1
    demand(bool(entries), "no install recipe")
    # A deleted COPY and a correspondingly dropped exported member must not
    # make a staged native entry silently disappear from *both* surfaces.
    demand(copied_sources == set(files) - {"Containerfile"}, "uninstalled or unexpected staged source")
    demand(not any(str(p) in entries for name in entries for p in PurePosixPath(name).parents),
           "one installed file blocks another file's directory")
    return entries, copies


def inspect(layer, entries):
    """Read regular-file members only. No extraction or following archive links."""
    fields = layer.lstat()
    demand(stat.S_ISREG(fields.st_mode) and 0 < fields.st_size <= MAX_LAYER,
           "layer must be a bounded, regular uncompressed tar")
    seen = set()
    parents = {str(parent) for p in entries for parent in PurePosixPath(p).parents
               if str(parent) != "."}
    files = set()
    with tarfile.open(layer, "r:") as archive:
        for member in archive:
            name = member.name
            demand(len(seen) < MAX_FILES and name not in seen and clean(name),
                   "duplicate or unsupported archive member")
            seen.add(name)
            demand(member.uid == member.gid == 0 and not member.pax_headers,
                   "unexpected member metadata")
            if member.isdir():
                demand(name in parents and member.mode == 0o755, "unexpected directory")
                continue
            demand(member.type == tarfile.REGTYPE and name in entries,
                   "unexpected member type or installed file")
            body, mode = entries[name]
            demand(member.size == len(body) and member.mode == mode, "size or mode mismatch")
            with archive.extractfile(member) as stream:
                demand(stream.read(len(body) + 1) == body, "installed bytes mismatch")
            files.add(name)
    demand(files == entries.keys(), "missing installed file")


def executable(root, path):
    """Resolve image links against image /, never host /. Inspect static mode/type only.

    Caller supplies a trusted offline read-only tree; no support for a concurrently
    modified root. Reject malformed links, traversal above root and link cycles.
    """
    resolved = []
    remaining = deque(path.split("/"))
    links = 0
    try:
        while remaining:
            part = remaining.popleft()
            if part in ("", "."):
                continue
            if part == "..":
                if not resolved:
                    return False
                resolved.pop()
                continue
            here = root.joinpath(*resolved, part)
            st = here.lstat()
            if stat.S_ISLNK(st.st_mode):
                links += 1
                if links > 40:
                    return False
                target = os.readlink(here)
                if target.startswith("/"):
                    resolved.clear()
                remaining.extendleft(reversed(target.split("/")))
            elif remaining and not stat.S_ISDIR(st.st_mode):
                return False
            else:
                resolved.append(part)
        st = root.joinpath(*resolved).lstat()
        return stat.S_ISREG(st.st_mode) and bool(st.st_mode & 0o111) and st.st_size > 0
    except (FileNotFoundError, NotADirectoryError):
        return False


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--layer", required=True, type=Path, help="tar generated by os/export_layer.py")
    p.add_argument("--base-root", type=Path, help="optional pre-mounted offline Fedora root, never host /")
    p.add_argument("--require-style", action="store_true",
                   help="additionally require a style chooser executable in the supplied root")
    args = p.parse_args(argv)
    try:
        demand(not args.require_style or args.base_root is not None, "--require-style needs --base-root")
        files, _ = sources()
        entries, copies = expected(files)
        inspect(args.layer, entries)
        print(f"Layer matches recipe: {len(entries)} files, {copies} COPY instructions.")
        if args.base_root is not None:
            root = args.base_root.resolve(strict=True)
            demand(root.is_dir() and root != Path("/"), "supply an offline base directory, not host /")
            missing = [p for p in BASE_TOOLS if not executable(root, p)]
            demand(not missing, "base lacks required executable: " + ", ".join(missing))
            style = any(executable(root, p) for p in STYLE_TOOLS)
            demand(style or not args.require_style, "base lacks either style chooser executable")
            print("Base executable files: present; style chooser file: " + ("present." if style else "absent."))
        else:
            print("Base executable files: NOT checked.")
        print("No executable was started. GUI launch, theme activation and VM boot: NOT verified.")
        return 0
    except (OSError, ValueError, tarfile.TarError) as exc:
        print(f"Native package check stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
