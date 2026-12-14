"""Download the pinned upstream Fedora builder disk; does not run anything."""
from __future__ import annotations

import concurrent.futures
import hashlib
import os
import shutil
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, HTTPRedirectHandler, build_opener

NAME = "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2"
URL = ("https://mirror.math.princeton.edu/pub/fedora/linux/releases/45/Cloud/x86_64/images/" + NAME)
SHA = "50bdc5e70f6a24f540932d15411c1c6ae9fcfa40fb990d876d83c5cc823b2ad0"
SIZE = 606_732_288
CHUNK = 16 * 1024 * 1024
FOLDER = Path(__file__).resolve().parents[1] / ".state" / "builder"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(i: int, chunks: Path) -> tuple[int, int]:
    start = i * CHUNK
    end = min(SIZE, start + CHUNK) - 1
    size = end + 1 - start
    dest = chunks / f"{i:03}.bin"
    temp = chunks / f"{i:03}.download"
    if dest.is_file() and not dest.is_symlink() and dest.stat().st_size == size:
        return i, size
    if temp.is_symlink() or dest.exists():
        raise ValueError("Unsafe or unexpected chunk state")
    header = f"bytes {start}-{end}/{SIZE}"
    last = None
    for attempt in range(3):
        try:
            request = Request(URL, headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"})
            with build_opener(NoRedirect).open(request, timeout=20) as response:
                if response.status != 206 or response.headers.get("Content-Range") != header:
                    raise ValueError(f"Unexpected range response for chunk {i}")
                declared = response.headers.get("Content-Length")
                if declared is None or int(declared) != size:
                    raise ValueError(f"Unexpected size for chunk {i}")
                data = response.read(size + 1)
                if len(data) != size:
                    raise ValueError(f"Truncated chunk {i}")
            with temp.open("xb") as f:
                f.write(data)
            os.link(temp, dest)
            temp.unlink()
            return i, size
        except (HTTPError, OSError, ValueError) as exc:
            last = exc
            time.sleep(attempt + 1)
    raise RuntimeError(f"Chunk {i} did not complete: {last}")


def main() -> None:
    if not FOLDER.is_dir() or FOLDER.resolve() != FOLDER:
        raise SystemExit("Create the real project builder state directory first")
    dest = FOLDER / NAME
    if dest.is_file():
        if not dest.is_symlink() and dest.stat().st_size == SIZE:
            with dest.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() == SHA:
                    print("Existing upstream builder image is verified.", flush=True)
                    return
        raise SystemExit("Existing builder path did not verify; it was not modified")
    if dest.exists() or dest.is_symlink():
        raise SystemExit("Unexpected final path")
    chunks = FOLDER / "chunks-45-1.4"
    chunks.mkdir(exist_ok=True)
    if chunks.resolve() != chunks:
        raise SystemExit("Chunk directory must not be linked")
    n = (SIZE + CHUNK - 1) // CHUNK
    prefix = FOLDER / (NAME + ".partial")
    if prefix.is_file() and not prefix.is_symlink() and prefix.stat().st_size <= SIZE:
        # Recover complete blocks only. No partial data is trusted until the
        # final Fedora release digest matches across the entire image.
        with prefix.open("rb") as source:
            allowed = prefix.stat().st_size // CHUNK
            for i in range(allowed):
                dest_part = chunks / f"{i:03}.bin"
                if dest_part.exists():
                    continue
                source.seek(i * CHUNK)
                data = source.read(CHUNK)
                if len(data) != CHUNK:
                    break
                with dest_part.open("xb") as out:
                    out.write(data)
        print(f"Recovered {allowed} complete blocks from the stopped download", flush=True)
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(fetch, i, chunks) for i in range(n)]
        for job in concurrent.futures.as_completed(futures):
            _, size = job.result()
            done += size
            print(f"Downloaded or resumed: {done}/{SIZE} bytes", flush=True)
    stage = FOLDER / (NAME + ".assembling")
    with stage.open("xb") as out:
        for i in range(n):
            with (chunks / f"{i:03}.bin").open("rb") as f:
                shutil.copyfileobj(f, out, length=1024 * 1024)
        out.flush()
        os.fsync(out.fileno())
    with stage.open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if actual != SHA or stage.stat().st_size != SIZE:
        raise SystemExit("Final checksum did not match. Builder image not promoted.")
    os.link(stage, dest)
    stage.unlink()
    print(f"Verified upstream Fedora builder disk: {SIZE} bytes, SHA256={actual}", flush=True)


if __name__ == "__main__":
    main()
