"""Host-only authenticated evidence of a copy. No replay, mutations or undo on read."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from contextlib import contextmanager
from pathlib import Path

from . import trial

MAX_RECEIPT = 1024 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")


class ReceiptError(trial.TrialError):
    """No trustworthy report is available. Messages must not include local details."""


def _require(ok: bool) -> None:
    if not ok:
        raise ReceiptError("Receipt unavailable, unsafe or unauthenticated")


def _json(data: object) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _hash(value: object) -> str:
    return hashlib.sha256(_json(value)).hexdigest()


@contextmanager
def _scope(task_id, store, output_root, key):
    """Bind to host-selected locations, not paths in a receipt or preview."""
    try:
        _require(type(task_id) is str and re.fullmatch(r"trial-[a-f0-9]{24}", task_id) is not None)
        _require(type(key) is bytes and len(key) == 32)
        private, root = trial._root(store), trial._root(output_root)
        _require(not private.is_relative_to(root) and not root.is_relative_to(private))
        with trial._directory(private) as (fd, store_id), trial._directory(root) as (_, root_id):
            if os.name == "posix":
                info = os.fstat(fd)
                _require(info.st_uid == os.geteuid() and not info.st_mode & 0o077)
            context = _json(["aios.trial.copy.v1", os.name, task_id, str(root), root_id, store_id])
            subkey = hmac.digest(key, context, "sha256")
            yield private / (task_id + ".receipt"), fd, root, root_id, subkey
    except ReceiptError:
        raise
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        raise ReceiptError("Receipt unavailable, unsafe or unauthenticated") from None


def _tree(names: list[str]) -> dict[str, set[str]]:
    """Exactly the directories and child names needed by the reviewed selection."""
    children = {}
    for name in names:
        parent = ""
        for child in name.split("/"):
            children.setdefault(parent, set()).add(child)
            parent = f"{parent}/{child}" if parent else child
    return children


def _parse(blob: bytes, subkey: bytes) -> dict:
    signature, _, raw = blob.partition(b"\n")
    _require(hmac.compare_digest(signature, hmac.new(subkey, raw, "sha256").hexdigest().encode()))
    body = json.loads(raw)
    _require(type(body) is dict and set(body) == {"directories", "files"} and raw == _json(body))
    files, dirs = body["files"], body["directories"]
    _require(type(files) is dict and type(dirs) is dict)
    names = list(files)
    _require(trial._selection(names) == names and dirs.keys() == _tree(names).keys())
    for hashes in files.values():
        _require(type(hashes) is list and len(hashes) == 2 and
                 all(type(d) is str and _DIGEST.fullmatch(d) for d in hashes))
    for digest in dirs.values():
        _require(type(digest) is str and _DIGEST.fullmatch(digest) is not None)
    return body


def _matches(target: Path, root_id: trial.Identity, body: dict) -> bool:
    """A disagreement anywhere, including untracked names, invalidates the whole set."""
    files, dirs = body["files"], body["directories"]
    tree = _tree(list(files))
    remaining = trial.MAX_BYTES
    try:
        with trial._directory(target.parent, root_id):
            for relative, children in tree.items():
                folder = target / relative
                with trial._directory(folder) as (fd, identity):
                    if identity[0] != root_id[0] or _hash(identity) != dirs[relative]:
                        return False
                    unseen = children.copy()
                    # Only compare names; never descend into or open an unexpected child.
                    with os.scandir(fd if fd is not None else folder) as items:
                        for item in items:
                            if item.name not in unseen:
                                return False
                            unseen.remove(item.name)
                    if unseen:
                        return False
                    for child in children:
                        name = f"{relative}/{child}" if relative else child
                        if name not in files:
                            continue
                        path = folder / child
                        stamp = trial._stamp(trial._inspect(path, fd))
                        expected, digest = files[name]
                        if stamp[0][0] != root_id[0] or _hash(stamp) != expected:
                            return False
                        data, after = trial._read(path, fd, remaining)
                        if stamp != after or hashlib.sha256(data).hexdigest() != digest:
                            return False
                        remaining -= len(data)
        return True
    except (OSError, trial.TrialError):
        return False


def stage_receipt(task: trial.Trial, store: trial.PathArg, *, approved_output_root: trial.PathArg,
                  key: bytes) -> dict:
    """Store once, from an already applied, unchanged live Trial. Does not grant undo."""
    _require(type(task) is trial.Trial)
    with task._lock, _scope(task.task_id, store, approved_output_root, key) as scope:
        path, fd, root, root_id, subkey = scope
        _require(task._state == "applied" and task._output == root and
                 task._dirs.get(root) == root_id and task._target == root / task.task_id)
        _require(not path.parent.is_relative_to(task._input))
        _require(set(task._created) == {e.path for e in task._entries})
        body = {
            "files": {e.path: [_hash(task._created[e.path]), e.sha256] for e in task._entries},
            "directories": {name: _hash(task._dirs[task._target / name])
                            for name in _tree(list(task._created))},
        }
        raw = _json(body)
        blob = hmac.new(subkey, raw, "sha256").hexdigest().encode() + b"\n" + raw
        _require(len(blob) <= MAX_RECEIPT and _matches(task._target, root_id, _parse(blob, subkey)))
        # Create exclusively. A crash can leave an unreadable file, never an overwrite.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | trial._NOFOLLOW | trial._BINARY
        with os.fdopen(os.open(trial._name(path, fd), flags, 0o600, dir_fd=fd), "wb") as out:
            out.write(blob)
            out.flush()
            os.fsync(out.fileno())
        if fd is not None:
            os.fsync(fd)
        _require(trial._read(path, fd, MAX_RECEIPT)[0] == blob)
        return {"task_id": task.task_id, "state": "recorded", "file_count": len(body["files"])}


def verify_receipt(task_id: str, store: trial.PathArg, *, approved_output_root: trial.PathArg,
                   key: bytes) -> dict:
    """Read only. Never reconstruct a Trial, return paths or authorize any mutation."""
    with _scope(task_id, store, approved_output_root, key) as scope:
        path, fd, root, root_id, subkey = scope
        body = _parse(trial._read(path, fd, MAX_RECEIPT)[0], subkey)
        matches = _matches(root / task_id, root_id, body)
        return {"task_id": task_id, "state": "verified" if matches else "conflict",
                "file_count": len(body["files"])}
