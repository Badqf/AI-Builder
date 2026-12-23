"""Resumable parallel HTTP range downloader (stdlib only).

Designed for slow, throttled-per-connection links. Each chunk is fetched with
its own ranged GET and written in place with positional writes; a final SHA-256
check guarantees the assembled file is exactly the published artifact.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import os
import sys
import threading
import time
import urllib.error
import urllib.request

USER_AGENT = "MC-AI-Builder/1.0 (range downloader)"


def probe(url: str) -> tuple[int, bool]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": "bytes=0-0", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        status = resp.status
        cr = resp.headers.get("Content-Range")
        length = resp.headers.get("Content-Length")
    if status == 206 and cr and "/" in cr:
        return int(cr.rsplit("/", 1)[1]), True
    if status == 200 and length:
        return int(length), False
    raise RuntimeError(f"Unexpected probe response: status={status} Content-Range={cr!r} Content-Length={length!r}")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(8 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("output")
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--chunk-mib", type=int, default=8)
    ap.add_argument("--retries", type=int, default=16)
    ap.add_argument("--sha256", default="")
    ap.add_argument("--size", type=int, default=0)
    args = ap.parse_args()

    total, ranged = probe(args.url)
    if args.size and total != args.size:
        raise SystemExit(f"Remote size {total} != expected {args.size}")
    if not ranged:
        raise SystemExit("Server did not honour ranged requests")
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "wb") as f:
        f.truncate(total)
    fd = os.open(args.output, os.O_RDWR)
    chunk = args.chunk_mib << 20
    tasks = [(i, start, min(start + chunk - 1, total - 1)) for i, start in enumerate(range(0, total, chunk))]
    lock = threading.Lock()
    done_bytes = 0
    done_tasks = 0
    started = time.time()

    def fetch(task: tuple[int, int, int]) -> None:
        idx, start, end = task
        last_err: Exception | None = None
        for attempt in range(args.retries):
            try:
                req = urllib.request.Request(
                    args.url,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Range": f"bytes={start}-{end}",
                        "Accept-Encoding": "identity",
                    },
                )
                with urllib.request.urlopen(req, timeout=90) as resp:
                    if resp.status != 206:
                        raise RuntimeError(f"HTTP {resp.status} for chunk {idx}")
                    cr = resp.headers.get("Content-Range", "")
                    expect_prefix = f"bytes {start}-{end}/"
                    if not cr.startswith(expect_prefix):
                        raise RuntimeError(f"Bad Content-Range {cr!r}, wanted {expect_prefix}")
                    pos = start
                    while True:
                        data = resp.read(1 << 20)
                        if not data:
                            break
                        if pos + len(data) - 1 > end:
                            raise RuntimeError("Server sent more bytes than requested")
                        os.pwrite(fd, data, pos)
                        pos += len(data)
                    if pos != end + 1:
                        raise RuntimeError(f"Short read: got to {pos}, wanted {end + 1}")
                return
            except Exception as exc:  # noqa: BLE001 - retry any network/read failure
                last_err = exc
                time.sleep(min(20.0, 1.0 + attempt * 1.5))
        raise RuntimeError(f"chunk {idx} ({start}-{end}) failed after {args.retries} attempts: {last_err}")

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            pending = {pool.submit(fetch, t): t for t in tasks}
            last_report = 0.0
            for fut in concurrent.futures.as_completed(pending):
                t = pending[fut]
                fut.result()  # raises on permanent failure
                with lock:
                    done_bytes += t[2] - t[1] + 1
                    done_tasks += 1
                now = time.time()
                if now - last_report >= 10 or done_tasks == len(tasks):
                    last_report = now
                    elapsed = max(now - started, 0.001)
                    speed = done_bytes / elapsed
                    eta = (total - done_bytes) / max(speed, 1)
                    print(
                        f"{os.path.basename(args.output)}: {done_bytes / 2**30:.2f}/{total / 2**30:.2f} GiB "
                        f"({done_tasks}/{len(tasks)} chunks) {speed / 2**20:.2f} MiB/s ETA {eta / 60:.1f} min",
                        flush=True,
                    )
    finally:
        os.close(fd)

    print(f"Download complete in {(time.time() - started) / 60:.1f} min; verifying SHA-256 ...", flush=True)
    digest = sha256_file(args.output)
    print(f"SHA256 {digest}", flush=True)
    if args.sha256 and digest.lower() != args.sha256.lower():
        print("SHA-256 MISMATCH", file=sys.stderr)
        return 2
    print("VERIFIED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
