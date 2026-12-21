"""Local, copy-only Trial workspace. Authority stays in a live Trial, never in JSON."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import threading
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

MAX_FILES = 128
MAX_BYTES = 32 * 1024 * 1024
PathArg = str | os.PathLike[str]
Identity = tuple[int, int, int]
Stamp = tuple[Identity, int, int, int]
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BINARY = getattr(os, "O_BINARY", 0)
_RESERVED = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])", re.I)


class TrialError(ValueError):
    """An unsafe selection, changed file, failed copy, or unapproved transition."""


@dataclass(frozen=True)
class Entry:
    path: str
    size: int
    sha256: str
    source_stamp: Stamp


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise TrialError(message)


def _identity(info: os.stat_result) -> Identity:
    _require(info.st_ino != 0, "This filesystem has no usable file identity")
    return info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", 0)


def _stamp(info: os.stat_result) -> Stamp:
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
             "Only regular files with a single hard link are supported")
    # Windows 3.12 can return different ctime values via stat and fstat.
    # The Windows creation timestamp is already included in _identity.
    changed = info.st_ctime_ns if os.name == "posix" else 0
    return _identity(info), info.st_size, info.st_mtime_ns, changed


def _plain_component(part: str) -> None:
    _require(bool(part) and not part.endswith((" ", ".")) and
             not _RESERVED.fullmatch(part.split(".", 1)[0].rstrip()) and
             not any(c in '<>:"|?*\\/' or unicodedata.category(c) in {"Cc", "Cf", "Cs"}
                     for c in part), f"Unsafe path component: {part!r}")


def _selection(files: Iterable[PathArg]) -> list[str]:
    _require(not isinstance(files, (str, bytes, os.PathLike)), "Supply a list of files")
    result = []
    # Also reject case and normalization aliases of intermediate directories.
    seen: dict[str, tuple[str, bool]] = {}
    for name in files:
        _require(len(result) < MAX_FILES, f"Select at most {MAX_FILES} files")
        raw = os.fspath(name)
        _require(isinstance(raw, str), "Use text paths")
        _require(os.name == "nt" or "\\" not in raw, "Use '/' between directories")
        parts = raw.replace("\\", "/").split("/")
        _require(len(parts) <= 64, "Selection is nested too deeply")
        for i, part in enumerate(parts):
            _plain_component(part)
            prefix = "/".join(parts[:i + 1])
            key = unicodedata.normalize("NFC", prefix).casefold()
            directory = i < len(parts) - 1
            if key in seen:
                _require(directory and seen[key] == (prefix, True),
                         "Duplicate or ambiguous paths")
            seen[key] = prefix, directory
        result.append("/".join(parts))
    _require(bool(result), "Select at least one file")
    return result


def _root(value: PathArg) -> Path:
    path = Path(value)
    _require(path.is_absolute() and path != path.parent and
             not path.anchor.startswith(("\\\\", "//")),
             "Choose an absolute local project directory, not a drive or share")
    for part in path.parts[1:]:
        _plain_component(part)
    if os.name == "nt":
        from ctypes import windll
        # DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_RAMDISK. Exclude mapped drives.
        _require(windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 6),
                 "Network or unknown drives are not supported")
    return path


def _name(path: Path, fd: int | None) -> str | Path:
    return path.name if fd is not None else path


def _inspect(path: Path, fd: int | None = None) -> os.stat_result:
    if os.name == "nt":
        from ctypes import windll
        # lstat alone may follow some non-name-surrogate reparse points.
        attrs = windll.kernel32.GetFileAttributesW(str(path))
        if attrs == -1:
            from ctypes import WinError
            raise WinError()
        if attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise TrialError("Reparse points are not allowed")
    info = os.lstat(_name(path, fd), dir_fd=fd)
    _require(not stat.S_ISLNK(info.st_mode) and not
             getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
             "Links and reparse points are not allowed")
    return info


@contextmanager
def _directory(path: Path, expected: Identity | None = None) -> Iterator[tuple[int | None, Identity]]:
    """On Linux anchor operations to no-follow directory descriptors, not resolved strings."""
    fd = None
    try:
        current = Path(path.anchor)
        if os.name == "posix":
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(current, flags)
            for part in path.parts[1:]:
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            info = os.fstat(fd)
        else:
            info = _inspect(current)
            for part in path.parts[1:]:
                current /= part
                info = _inspect(current)
                _require(stat.S_ISDIR(info.st_mode), "Expected a directory")
        identity = _identity(info)
        _require(expected is None or identity == expected, "Directory was replaced")
        yield fd, identity
    finally:
        if fd is not None:
            os.close(fd)


def _read(path: Path, fd: int | None, limit: int) -> tuple[bytes, Stamp]:
    before = _stamp(_inspect(path, fd))
    _require(before[1] <= limit, "Selection or changed file exceeds the byte limit")
    flags = os.O_RDONLY | _NOFOLLOW | _BINARY | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(_name(path, fd), flags, dir_fd=fd), "rb") as stream:
        _require(_stamp(os.fstat(stream.fileno())) == before, "File was replaced")
        data = stream.read(before[1] + 1)
        _require(len(data) == before[1] and _stamp(os.fstat(stream.fileno())) == before,
                 "File changed during read")
    _require(_stamp(_inspect(path, fd)) == before, "File changed during read")
    return data, before


class Trial:
    """Stage exactly the selected regular files in memory. No directory walks."""

    def __init__(self, input_root: PathArg, output_root: PathArg, files: Iterable[PathArg]):
        self._lock = threading.Lock()
        self._state = "staged"
        self._task_id = "trial-" + secrets.token_hex(12)
        self._staged: dict[str, bytes] = {}
        self._created: dict[str, Stamp] = {}
        self._dirs: dict[Path, Identity] = {}
        entries = []
        try:
            self._input, self._output = _root(input_root), _root(output_root)
            self._target = self._output / self._task_id
            names = _selection(files)
            with _directory(self._input) as (_, self._input_id):
                pass
            with _directory(self._output) as (_, identity):
                self._dirs[self._output] = identity
            remaining = MAX_BYTES
            for name in names:
                source = self._input / name
                with _directory(source.parent) as (fd, parent_id):
                    _require(parent_id[0] == self._input_id[0], "Cross-device input")
                    data, stamp = _read(source, fd, remaining)
                    _require(stamp[0][0] == self._input_id[0], "Cross-device file")
                remaining -= len(data)
                self._staged[name] = data
                entries.append(Entry(name, len(data), hashlib.sha256(data).hexdigest(), stamp))
        except (OSError, TypeError) as exc:
            raise TrialError(f"Cannot stage selection: {exc}") from exc
        self._entries: tuple[Entry, ...] = tuple(entries)

    @property
    def task_id(self) -> str:
        return self._task_id

    def preview(self) -> dict:
        """Return a detached, JSON-safe manifest, never a writable authorization."""
        with self._lock:
            return {
                "task_id": self.task_id, "state": self._state, "operation": "copy",
                "input_root": str(self._input), "output_root": str(self._output),
                "task_dir": str(self._target), "total_bytes": sum(e.size for e in self._entries),
                "files": [{"path": e.path, "bytes": e.size, "sha256": e.sha256}
                          for e in self._entries],
            }

    @contextmanager
    def _owned_folder(self, folder: Path) -> Iterator[int | None]:
        """Anchor to the reviewed output root and validate *each* created directory.

        A user can reorganize an intact selected subdirectory beneath a different
        task folder. Matching only the final parent would adopt the replacement
        folder and remove something in a tree we did not create.
        """
        with _directory(self._output, self._dirs[self._output]) as (root_fd, _):
            current, fd = self._output, root_fd
            try:
                for part in folder.relative_to(self._output).parts:
                    current /= part
                    expected = self._dirs.get(current)
                    _require(expected is not None, "Unverified output directory")
                    if fd is not None:
                        child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                        dir_fd=fd)
                        if fd != root_fd:
                            os.close(fd)
                        fd = child
                        info = os.fstat(fd)
                    else:
                        info = _inspect(current)
                    _require(stat.S_ISDIR(info.st_mode) and _identity(info) == expected,
                             "Output folder was replaced or moved")
                yield fd
            finally:
                if fd != root_fd:
                    os.close(fd)

    def _mkdir(self, path: Path) -> None:
        with self._owned_folder(path.parent) as fd:
            os.mkdir(_name(path, fd), mode=0o700, dir_fd=fd)
            info = _inspect(path, fd)
            _require(stat.S_ISDIR(info.st_mode), "Created folder changed")
            self._dirs[path] = _identity(info)

    def _copy(self, entry: Entry) -> None:
        path = self._target / entry.path
        folder = self._target
        for part in Path(entry.path).parts[:-1]:
            folder /= part
            if folder not in self._dirs:
                self._mkdir(folder)
        with self._owned_folder(folder) as fd:
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | _NOFOLLOW | _BINARY
            out = os.open(_name(path, fd), flags, 0o600, dir_fd=fd)
            with os.fdopen(out, "wb") as stream:
                original = _identity(os.fstat(out))
                stream.write(self._staged[entry.path])
                stream.flush()
                os.fsync(out)
            data, stamp = _read(path, fd, entry.size)
            _require(stamp[0] == original and data == self._staged[entry.path],
                     "Cannot verify created output")
            self._created[entry.path] = stamp

    def apply(self, *, approved: bool = False) -> dict:
        with self._lock:
            _require(approved is True and self._state == "staged",
                     "Apply requires explicit approval of a fresh trial")
            try:
                # Check the entire selection again before the first write.
                with _directory(self._input, self._input_id):
                    for entry in self._entries:
                        source = self._input / entry.path
                        with _directory(source.parent) as (fd, _):
                            data, stamp = _read(source, fd, entry.size)
                        _require(stamp == entry.source_stamp and data == self._staged[entry.path],
                                 f"Selection changed: {entry.path}")
                self._mkdir(self._target)
                for entry in self._entries:
                    self._copy(entry)
                self._state = "applied"
            except (OSError, TrialError) as exc:
                self._state = "partial" if self._target in self._dirs else "failed"
                raise TrialError(f"Apply {self._state}; inspect {self._target}: {exc}") from exc
            finally:
                self._staged.clear()
            return {"task_id": self.task_id, "state": self._state, "task_dir": str(self._target),
                    "created": list(self._created)}

    @contextmanager
    def _verified_output(self, entry: Entry) -> Iterator[tuple[Path, int | None]]:
        """Verify the originally reviewed path; never search for a moved copy."""
        path = self._target / entry.path
        expected = self._created.get(entry.path)
        _require(expected is not None, "No verified creation receipt")
        with self._owned_folder(path.parent) as fd:
            data, stamp = _read(path, fd, entry.size)
            _require(stamp == expected and hashlib.sha256(data).hexdigest() == entry.sha256
                     and _stamp(_inspect(path, fd)) == expected, "Output changed")
            yield path, fd

    def review_outputs(self) -> dict:
        """A read-only snapshot of selected copies, not authorization to undo.

        No traversal of unrelated paths and no file bodies in the result. Undo
        revalidates independently: an unchanged snapshot can go stale.
        """
        with self._lock:
            _require(self._state in {"applied", "partial"},
                     "Review requires a live apply receipt")
            files = []
            for entry in self._entries:
                try:
                    with self._verified_output(entry):
                        outcome = "unchanged"
                except FileNotFoundError:
                    outcome = "missing_at_reviewed_path"
                except (OSError, TrialError):
                    outcome = "unverified"
                files.append({"path": entry.path, "outcome": outcome})
            return {"task_id": self.task_id, "state": self._state,
                    "scope": "selected_outputs_only", "files": files}

    def undo(self, *, approved: bool = False) -> dict:
        """Never accept a path or caller-supplied receipt as permission to delete."""
        with self._lock:
            _require(approved is True and self._state in {"applied", "partial"},
                     "Undo requires explicit approval and a live apply receipt")
            removed, conflicts, missing = [], [], []
            for entry in self._entries:
                if entry.path not in self._created:
                    conflicts.append(entry.path)
                    continue
                try:
                    with self._verified_output(entry) as (path, fd):
                        os.unlink(_name(path, fd), dir_fd=fd)
                        removed.append(entry.path)
                except FileNotFoundError:
                    missing.append(entry.path)
                except (OSError, TrialError):
                    conflicts.append(entry.path)
            retained, missing_dirs = [], []
            for path in reversed(self._dirs):
                if path == self._output:
                    continue
                try:
                    with self._owned_folder(path.parent) as fd:
                        _require(_identity(_inspect(path, fd)) == self._dirs[path], "Folder changed")
                        os.rmdir(_name(path, fd), dir_fd=fd)  # empty directories only
                except FileNotFoundError:
                    missing_dirs.append(str(path))
                except (OSError, TrialError):
                    retained.append(str(path))
            # "Missing here" is not "removed by Undo": it might still exist
            # elsewhere. Never follow it or promise a completed reversal.
            self._state = ("conflicts" if conflicts or retained else
                           "unconfirmed" if missing or missing_dirs else "undone")
            return {"task_id": self.task_id, "state": self._state, "removed": removed,
                    "conflicts": conflicts, "missing": missing, "retained_dirs": retained,
                    "missing_dirs": missing_dirs}


def main() -> int:
    parser = argparse.ArgumentParser(description="Preview an exact, copy-only selection",
                                     allow_abbrev=False)
    parser.add_argument("input_root")
    parser.add_argument("output_root")
    parser.add_argument("files", nargs="+")
    parser.add_argument("--interactive", action="store_true", help="Allow confirmed apply and undo")
    args = parser.parse_args()
    try:
        trial = Trial(args.input_root, args.output_root, args.files)
        print(json.dumps(trial.preview(), indent=2))
        if not args.interactive:
            return 0
        if input("Type the exact task_id to create these copies, or Enter to cancel: ") != trial.task_id:
            return 0
        try:
            print(json.dumps(trial.apply(approved=True), indent=2))
        except TrialError as exc:
            if trial.preview()["state"] != "partial":
                raise
            print(str(exc))
        partial = trial.preview()["state"] == "partial"
        print(json.dumps(trial.review_outputs(), indent=2))
        if input("Type UNDO to remove verified unchanged copies now, or Enter to keep: ") == "UNDO":
            result = trial.undo(approved=True)
            print(json.dumps(result, indent=2))
            return int(partial or result["state"] != "undone")
        return int(partial)
    except (TrialError, EOFError, KeyboardInterrupt) as exc:
        parser.exit(1, f"Trial stopped: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
