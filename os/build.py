#!/usr/bin/env python3
"""Build a local Kinoite image. Never install, push, partition, or reboot."""
from __future__ import annotations

import argparse
import configparser
import getpass
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# Only reviewed runtime files enter the context. Never copy a checkout, .env,
# live database, the user's home, a trial workspace or a model cache.
APP = (
    "aios/__init__.py", "aios/__main__.py", "aios/workbench.py",
    "aios/service.py", "aios/routines.py", "aios/usage.py",
    "aios/trial.py", "aios/agent_desk.py",
    "aios/guest_supervisor.py", "aios/provider.py", "aios/trial_receipts.py",
    "ui/index.html", "ui/mark.svg", "ui/styles.css", "ui/app.js",
)
RECIPE = ("Containerfile", "ai-linux-os", "ai-linux-os.desktop")
# Explicit, inert share assets. Keep desktop configuration and home out of the image.
WALLPAPER = "desktop/plasma/Dusk.png"
WALLPAPER_SHA256 = "67c79b6d472f92334e5b2b096d249868726c2b6cc3ae09e3a23bc409ffdb49d9"
DESK_ENTRY = "desktop/plasma/ai-linux-os-agent-desk.desktop"
COMMAND_ENTRY = "desktop/plasma/ai-linux-os-command-center.desktop"
COMMAND_ICON = "desktop/plasma/ai-linux-os-command-center.svg"
APP_ICON = "/usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg"
USER_UNITS = ("dusk-routine.service", "dusk-routine.timer")
GLASS_ASSETS = (
    "metadata.json", "plasmarc", "colors", "widgets/panel-background.svg",
    "translucent/widgets/panel-background.svg", "solid/widgets/panel-background.svg",
    "opaque/widgets/panel-background.svg",
)
EXTRAS = {
    DESK_ENTRY: "usr/share/applications/ai-linux-os-agent-desk.desktop",
    COMMAND_ENTRY: "usr/share/applications/ai-linux-os-command-center.desktop",
    COMMAND_ICON: "usr/share/icons/hicolor/scalable/apps/ai-linux-os-command-center.svg",
    "desktop/plasma/layout.js": "usr/share/ai-linux-os/dusk/layout.js",
    WALLPAPER: "usr/share/ai-linux-os/dusk/Dusk.png",
    **{f"desktop/plasma/dusk-night/{name}": f"usr/share/plasma/desktoptheme/dusk-night/{name}"
       for name in ("metadata.json", "plasmarc", "colors")},
    **{f"desktop/plasma/dusk-glass/{name}": f"usr/share/plasma/desktoptheme/dusk-glass/{name}"
       for name in GLASS_ASSETS},
    **{f"desktop/systemd/{name}": f"usr/lib/systemd/user/{name}" for name in USER_UNITS},
}
DISKS = ("qcow2",)
ISO_DISABLED = (
    "ISO creation is disabled: image-builder rejects anaconda-iso with --bootc-ref. "
    "For a VM, run python3 -B os/build.py qcow2 --dry-run on a Linux builder. "
    "See docs/BUILD-IMAGE.md. No image build started."
)
EPOCH = 1797206400  # 2026-12-14 UTC, fixed OCI file timestamps
MARKER = "@LOCAL_PASSWORD_HASH@"


def read_source(relative: str) -> bytes:
    path = ROOT / relative
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"expected a regular source file, not a link: {relative}")
    if relative == WALLPAPER:  # The only binary input. Never normalize or re-render it.
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != WALLPAPER_SHA256:
            raise ValueError("unexpected Dusk wallpaper digest")
        return data
    data = path.read_text(encoding="utf-8-sig").encode()
    if not data.strip() or b"\0" in data:
        raise ValueError(f"invalid source: {relative}")
    return data


def sources() -> tuple[dict[str, bytes], str]:
    files = {f"payload/{p}": read_source(p) for p in APP}
    files.update({p: read_source(f"os/{p}") for p in RECIPE})
    files.update({p: read_source(p) for p in EXTRAS})
    for path, data in files.items():
        if path.endswith(".py") or path == "ai-linux-os":
            compile(data, path, "exec")
    desktop = configparser.ConfigParser(interpolation=None)
    desktop.read_string(files["ai-linux-os.desktop"].decode())
    entry = desktop["Desktop Entry"]
    if entry["Exec"] != "/usr/bin/ai-linux-os --open" or entry["Icon"] != APP_ICON:
        raise ValueError("KDE launcher and Workbench do not match")
    desk = configparser.ConfigParser(interpolation=None)
    desk.read_string(files[DESK_ENTRY].decode())
    desk_command = "/usr/bin/ai-linux-os --open-agent-desk"
    if (entry.get("Actions") != "AgentDesk;"
            or desktop["Desktop Action AgentDesk"]["Exec"] != desk_command
            or desktop["Desktop Action AgentDesk"].get("Icon") != APP_ICON
            or desk["Desktop Entry"]["Exec"] != desk_command
            or desk["Desktop Entry"]["Icon"] != entry["Icon"]):
        raise ValueError("Agent Desk launchers do not match Workbench")
    compact = configparser.ConfigParser(interpolation=None)
    compact.read_string(files[COMMAND_ENTRY].decode())
    command = compact["Desktop Entry"]
    if (compact.sections() != ["Desktop Entry"] or command.get("Type") != "Application"
            or command.get("Exec") != "/usr/bin/ai-linux-os --open-command-center"
            or command.get("TryExec") != "/usr/bin/ai-linux-os"
            or command.get("Icon") != "ai-linux-os-command-center"
            or command.get("Terminal") != "false" or "DBusActivatable" in command):
        raise ValueError("Command Center launcher does not match Workbench")
    if not files["desktop/plasma/layout.js"].rstrip().endswith(b'})("preview");'):
        raise ValueError("Dusk must default to preview")
    recipe = files["Containerfile"].decode()
    match = re.findall(r"(?m)^FROM (.+)$", recipe)
    if len(match) != 1 or not re.fullmatch(
        r"quay\.io/fedora/fedora-kinoite@sha256:[0-9a-f]{64}", match[0]
    ):
        raise ValueError("expected one digest-pinned Fedora Kinoite image")
    for name in ("installer.toml", "vm.toml"):
        cfg = tomllib.loads(read_source("os/" + name).decode())
        if name == "installer.toml" and set(cfg) != {"name", "version", "description"}:
            raise ValueError("installer must remain interactive")
        if name == "vm.toml" and cfg["customizations"]["user"] != [
            {"name": "tester", "password": MARKER}
        ]:
            raise ValueError("VM account must use the build-time placeholder")
    hashes = {p: hashlib.sha256(data).hexdigest() for p, data in sorted(files.items())}
    manifest = json.dumps({"base": match[0], "sources": hashes}, sort_keys=True, indent=2) + "\n"
    files["payload/BUILD-INFO.json"] = manifest.encode()
    tag = "localhost/ai-linux-os:dev-" + hashlib.sha256(manifest.encode()).hexdigest()[:16]
    return files, tag


def stage(directory: Path, files: dict[str, bytes]) -> None:
    for relative, data in files.items():
        path = directory / relative
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        path.chmod(0o755 if relative == "ai-linux-os" else 0o644)
    for name in ("payload", "payload/aios", "payload/ui", "desktop", "desktop/plasma",
                 "desktop/plasma/dusk-night", "desktop/systemd"):
        (directory / name).chmod(0o755)


def smoke(context: Path) -> None:
    """Exercise the isolated staged package, not a development install."""
    payload = context / "payload"
    cmd = [sys.executable, "-B", "-Es", "-m", "aios"]
    def run(*args: str) -> str:
        return subprocess.check_output(cmd + list(args), cwd=payload, text=True, timeout=20)
    if not {"--open", "--open-agent-desk", "--open-command-center"} <= set(run("--help").split()):
        raise ValueError("missing CLI browser option")
    state = json.loads(run("--state-dir", str(context / "test-state"), "status"))
    if not {"version", "agent", "usage", "routines"} <= state.keys():
        raise ValueError("unexpected status response")
    if os.name == "posix":
        # Check the actual staged CLI's read-only idle path and missing-state no-op.
        scratch = context / "quiet-missing-state"
        if run("--state-dir", str(scratch), "run-due", "--quiet") != "" or scratch.exists():
            raise ValueError("quiet routine tick created missing state")
        state = context / "test-state"
        routines = state / "routines.sqlite3"
        before = routines.read_bytes()
        if (run("--state-dir", str(state), "run-due", "--quiet") != ""
                or routines.read_bytes() != before):
            raise ValueError("quiet idle changed the staged routine database")
        print("Staged entry point: --help, status and quiet idle passed; temporary state only.")
    else:
        print("Staged entry point: --help and status passed; quiet timer is Linux-only.")


def require_disk(target: str) -> None:
    if target == "iso":
        raise RuntimeError(ISO_DISABLED)
    if target not in DISKS:
        raise ValueError(f"unsupported disk target: {target}")


def commands(target: str, tag: str, context: Path, output: Path) -> list[list[str]]:
    build = ["sudo", "podman", "build", "--platform", "linux/amd64",
             "--network=none", "--pull=missing", f"--timestamp={EPOCH}",
             "--tag", tag, "--file", str(context / "Containerfile"), str(context)]
    if target == "image":
        return [build]
    require_disk(target)
    blueprint = context.parent / "vm.toml"
    disk = ["sudo", "image-builder", "build", "--bootc-ref", tag, "--bootc-default-fs",
            "ext4", "--blueprint", str(blueprint), "--output-dir", str(output), target]
    return [build, disk]


def preflight(target: str) -> None:
    tools = ["sudo", "podman"]
    if target != "image":
        require_disk(target)
        tools.extend(("image-builder", "openssl"))
    missing = [tool for tool in tools if not shutil.which(tool)]
    issues = []
    if platform.system() != "Linux" or platform.machine().lower() not in ("amd64", "x86_64"):
        issues.append(f"requires x86_64 Linux, found {platform.system()} {platform.machine()}")
    if missing:
        issues.append("missing on PATH: " + ", ".join(missing))
    if issues:
        raise RuntimeError("; ".join(issues) + ". No image build started.")


def blueprint(target: str, private: Path) -> None:
    require_disk(target)
    if not sys.stdin.isatty():
        raise RuntimeError("use an interactive terminal to set a disposable guest password")
    password = getpass.getpass("New disposable password for VM user tester (12+ characters): ")
    if len(password) < 12 or password != getpass.getpass("Confirm VM password: "):
        raise ValueError("passwords must match and be at least 12 characters")
    encrypted = subprocess.check_output(
        ["openssl", "passwd", "-6", "-stdin"], input=password + "\n", text=True
    ).strip()
    if not re.fullmatch(r"\$6\$[./a-zA-Z0-9]+\$[./a-zA-Z0-9]+", encrypted):
        raise ValueError("no valid SHA-512 crypt hash returned")
    (private / "vm.toml").write_text(
        read_source("os/vm.toml").decode().replace(MARKER, encrypted), encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "smoke", "plan", "image", *DISKS, "iso"],
                        help="Only QCOW2 disk creation is supported. ISO is disabled.")
    parser.add_argument("--dry-run", action="store_true",
                        help="check the build host and print commands without invoking them")
    args = parser.parse_args()
    if args.action == "iso":
        raise RuntimeError(ISO_DISABLED)
    files, tag = sources()
    print(f"Source check passed: {len(APP)} runtime files, {len(EXTRAS)} desktop assets; {tag}", flush=True)
    if args.action == "check":
        return
    if args.action == "plan" or args.dry_run:
        targets = DISKS if args.action == "plan" else (args.action,)
        if args.action == "smoke":
            parser.error("smoke is a real staged test; use check for read-only validation")
        for target in targets:
            for command in commands(target, tag, Path("PRIVATE/context"), Path("out") / target):
                print(shlex.join(command), flush=True)
        if args.action == "plan":
            print("ISO creation is disabled. See docs/BUILD-IMAGE.md.")
        else:
            preflight(args.action)
        return

    if args.action != "smoke":
        preflight(args.action)
    with tempfile.TemporaryDirectory(prefix="ai-linux-os-") as temporary:
        private = Path(temporary)
        context = private / "context"
        stage(context, files)
        if args.action == "smoke":
            smoke(context)
            return
        output = ROOT / "out" / f"{tag.split(':')[1]}-{args.action}"
        if args.action in DISKS:
            if output.exists() or output.resolve() != output:
                raise ValueError(f"use a fresh local output directory; refusing {output}")
            blueprint(args.action, private)
            output.mkdir(mode=0o700, parents=True)
        for command in commands(args.action, tag, context, output):
            print(shlex.join(command), flush=True)
            subprocess.run(command, check=True)
        if args.action in DISKS:
            ext = args.action
            artifacts = list(output.rglob("*." + ext))
            if len(artifacts) != 1:
                raise RuntimeError(f"expected exactly one .{ext} file; inspect {output}")
            path = artifacts[0]
            with path.open("rb") as disk:
                if disk.read(4) != b"QFI\xfb":
                    raise ValueError("disk format signature mismatch")
                disk.seek(0)
                digest = hashlib.file_digest(disk, "sha256").hexdigest()
            print(f"{digest}  {path}")
            print("Artifact created. Boot and installation are NOT verified by this check.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"Build stopped: {exc}")
