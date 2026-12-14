#!/usr/bin/env python3
"""Read-only policy gate for Dusk's Fedora 45 Anaconda interactive defaults.

This checks the input or its installed copy, never an arbitrary unattended
Kickstart file. It does not boot, write a disk, verify payload content, or
approve other configuration (boot arguments, Anaconda profiles, etc.).
"""
import argparse
import os
from pathlib import Path
import stat
import sys

PAYLOAD = "localhost/ai-linux-os:dev-121b2bc29264ef4a"
SOURCE = "containers-storage:" + PAYLOAD
EXPECTED = f"bootc --source-imgref {SOURCE} --target-imgref {PAYLOAD}\n".encode("ascii")
NAME = "interactive-defaults.ks"
IN_TREE = ("usr", "share", "anaconda", NAME)


class Rejected(ValueError):
    """A fixed reason, never a copy of the input."""


def check(data):
    # No normalization or comment stripping: even a second harmless line
    # indicates an unreviewed change. Refuse before invoking a general parser.
    if type(data) is not bytes or data != EXPECTED:
        raise Rejected("UNREVIEWED_DEFAULTS")


def check_f45(data):
    check(data)
    try:
        from pykickstart.parser import KickstartParser
        from pykickstart.version import makeVersion
    except ImportError:
        raise Rejected("F45_PARSER_MISSING") from None
    try:
        handler = makeVersion("F45")
        parser = KickstartParser(handler, followIncludes=False, errorsAreFatal=True)
        parser.readKickstartFromString(data.decode("ascii"))
        cmd = handler.bootc
        ok = (cmd.seen and cmd.sourceImgRef == SOURCE and cmd.targetImgRef == PAYLOAD
              and not cmd.bootloader and not cmd.composefs)
    except Exception:
        raise Rejected("F45_PARSE_FAILED") from None
    if not ok:
        raise Rejected("F45_SEMANTICS")


def refuse_overrides(root_fd):
    # Anaconda treats /run/install/ks.cfg as an automated install, even without
    # inst.ks. A top-level ks.cfg on OEMDRV media can also become this file.
    for parts in (("ks.cfg",), ("run", "install", "ks.cfg")):
        fd = os.dup(root_fd)
        try:
            for name in parts[:-1]:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        else:
            raise Rejected("AUTOMATED_OVERRIDE")
        finally:
            os.close(fd)


def read_defaults(root, installed):
    # Linux only. Use a trusted, static, private staging directory. Do not
    # traverse a symlink inside an untrusted extracted installer filesystem.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    folder = os.open(root, flags | os.O_DIRECTORY)
    try:
        if installed:
            refuse_overrides(folder)
            for name in IN_TREE[:-1]:
                child = os.open(name, flags | os.O_DIRECTORY, dir_fd=folder)
                os.close(folder)
                folder = child
        info = os.stat(NAME, dir_fd=folder, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_size != len(EXPECTED) or stat.S_IMODE(info.st_mode) not in (0o400, 0o440, 0o444, 0o600, 0o640, 0o644)):
            raise Rejected("UNSAFE_FILE")
        fd = os.open(NAME, flags | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=folder)
        with os.fdopen(fd, "rb") as f:
            opened = os.fstat(fd)
            if not os.path.samestat(info, opened) or opened.st_mode != info.st_mode:
                raise Rejected("FILE_CHANGED")
            return f.read(len(EXPECTED) + 1)
    finally:
        os.close(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path,
                        help="check usr/share/anaconda/interactive-defaults.ks beneath this extracted root")
    parser.add_argument("--f45", action="store_true",
                        help="also require Fedora 45 syntax and parsed values via pykickstart")
    opts = parser.parse_args()
    try:
        data = read_defaults(opts.root if opts.root is not None else Path(__file__).resolve().parent,
                             opts.root is not None)
        check(data)
        if opts.f45:
            check_f45(data)
    except Rejected as exc:
        sys.exit("FAIL " + str(exc))
    except (OSError, AttributeError):
        sys.exit("FAIL DEFAULTS_IO")
    print("PASS DUSK_INTERACTIVE_DEFAULTS" + (" F45_SYNTAX" if opts.f45 else ""))


if __name__ == "__main__":
    main()
