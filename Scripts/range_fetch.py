"""Resume an immutable HF shard using verified HTTP byte ranges and a durable journal."""
import argparse
import concurrent.futures
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import time


def fetch_range(url, span, total):
    lo, hi = span
    expected = f"206 bytes {lo}-{hi}/{total}"
    for attempt in range(5):
        proc = subprocess.run([
            "curl.exe", "--fail", "--silent", "--show-error", "--location",
            "--max-time", "120", "--connect-timeout", "12", "--range", f"{lo}-{hi}",
            "--max-filesize", str(hi-lo+1), "--write-out", "%{stderr}%{http_code} %header{content-range}",
            f"{url}?download=true&range_start={lo}&retry={attempt}"
        ], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        detail = proc.stderr.decode(errors="replace").strip()
        if proc.returncode == 0 and detail == expected and len(proc.stdout) == hi-lo+1:
            return proc.stdout
        print(f"Range {lo} retry {attempt+1}, curl={proc.returncode}, {detail[-160:]}", flush=True)
        time.sleep(min(2**attempt, 12))
    raise OSError(f"Invalid HTTP range {lo}-{hi}: {detail[-160:]}")


def download(url, part, total, source=None, workers=8):
    marker = Path(str(part)+".ranges.json")
    temp = Path(str(marker)+".tmp")
    if marker.exists():
        state = json.loads(marker.read_text())
        if state["url"] != url or state["size"] != total or not part.exists():
            raise ValueError("Range journal and destination disagree")
    else:
        prefix = part.stat().st_size if part.exists() else 0
        if prefix > total:
            raise ValueError("Partial file is larger than the shard")
        part.touch(exist_ok=True)
        state = dict(url=url, size=total, prefix=prefix, chunk=16*1024**2, done=[])

    actual_source=source or url
    state.setdefault("sources",[])
    if actual_source not in state["sources"]:
        state["sources"].append(actual_source)

    def commit():
        temp.write_text(json.dumps(state))
        for attempt in range(10):
            try:
                temp.replace(marker)
                return
            except PermissionError:
                if attempt==9:
                    raise
                # A Windows reader can temporarily hold the destination without FILE_SHARE_DELETE.
                time.sleep(.05*(attempt+1))
    commit()
    completed = set(state["done"])
    ranges = [(lo, min(total, lo+state["chunk"])-1) for lo in range(state["prefix"], total, state["chunk"]) if lo not in completed]
    jobs = iter(ranges)
    print(f"{part.name}: {len(ranges)} ranges remaining, prefix {state['prefix']:,} bytes", flush=True)
    with part.open("r+b", buffering=0) as out, concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        active = {}
        def submit():
            span = next(jobs, None)
            if span:
                active[pool.submit(fetch_range, actual_source, span, total)] = span
        for _ in range(workers):
            submit()
        while active:
            ready, _ = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in ready:
                lo, hi = active.pop(future)
                chunk = future.result()
                out.seek(lo)
                if out.write(chunk) != len(chunk):
                    raise OSError("Short file write")
                os.fsync(out.fileno())
                state["done"].append(lo)
                commit()
                if len(state["done"]) % 32 == 0:
                    print(f"Verified ranges: {len(state['done'])}; last offset {hi:,}", flush=True)
                submit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("part", type=Path)
    parser.add_argument("bytes", type=int)
    parser.add_argument("--source",help="Content-identical registry URL validated by the outer manifest verifier")
    parser.add_argument("--workers", type=int, choices=range(1, 25), default=8)
    args = parser.parse_args()
    with Path(str(args.part)+".lock").open("a+b") as lock:
        lock.seek(0)
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except PermissionError:
                time.sleep(2)
        download(args.url, args.part, args.bytes, args.source, args.workers)
