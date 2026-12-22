"""Run the test suite as several pytest processes at once (no extra packages).

Usage (any venv python that has hotwell's dev dependencies):
  python scripts/run_tests.py                    # default gate
  python scripts/run_tests.py -m slow            # slow set
  python scripts/run_tests.py -j 8 tests/test_golden_hashes.py -k load_step

-j N       concurrent pytest processes (default: half the CPUs, at most 16)
-m, -k     as in pytest
--out DIR  where the per-process logs go (default: a new temporary directory)
Any other option (for example -s) is passed to every pytest process.

The tests are collected once and dealt out to the processes, longest first,
using the durations measured by the previous run (.test_durations.json in the
repo root, not tracked). Tests with no recorded duration are assumed to take
1 s. A test always runs whole in one process, so the wall time cannot go below
the longest single test.

The checkout containing this script is what gets tested: its src/ is put first
on PYTHONPATH, ahead of any editable install, and collection stops if hotwell
is imported from anywhere else.

Exit status is 0 only if every process succeeded AND every collected test
reported exactly one result; a test lost to a crashed process is a failure.
"""
from __future__ import annotations

import argparse
import heapq
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DURATIONS = ROOT / ".test_durations.json"


def environment() -> dict[str, str]:
    path = str(ROOT / "src")
    if os.environ.get("PYTHONPATH"):
        path += os.pathsep + os.environ["PYTHONPATH"]
    return dict(os.environ, PYTHONPATH=path, PYTHONDONTWRITEBYTECODE="1")


def check_source(env: dict[str, str]) -> None:
    where = subprocess.run([sys.executable, "-c", "import hotwell; print(hotwell.__file__)"],
                           cwd=ROOT, env=env, capture_output=True, text=True, check=True)
    found = Path(where.stdout.strip()).resolve()
    if not found.is_relative_to(ROOT / "src"):
        sys.exit(f"hotwell is imported from {found}, not from {ROOT / 'src'}")


def collect(select: list[str], paths: list[str], env: dict[str, str]) -> tuple[list[str], str]:
    p = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider",
                        "--collect-only", "-q", *select, *paths],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"collection failed (status {p.returncode}):\n{p.stdout}{p.stderr}")
    lines = p.stdout.strip().splitlines()
    return [ln for ln in lines if "::" in ln], lines[-1]


def deal(ids: list[str], n: int, seconds: dict[str, float]) -> list[list[str]]:
    """Longest first, each to the process with the least work so far."""
    heap = [(0.0, k) for k in range(n)]
    shards: list[list[str]] = [[] for _ in range(n)]
    for i in sorted(ids, key=lambda i: -seconds.get(i, 1.0)):
        load, k = heapq.heappop(heap)
        shards[k].append(i)
        heapq.heappush(heap, (load + seconds.get(i, 1.0), k))
    return [s for s in shards if s]


def read_results(xml: Path) -> list[tuple[str, str, float]]:
    """(node id, outcome, seconds) of every test in a junit file."""
    out = []
    for case in ET.parse(xml).getroot().iter("testcase"):
        outcome = "passed"
        for tag in ("skipped", "failure", "error"):   # the last one found wins
            if case.find(tag) is not None:
                outcome = {"failure": "failed"}.get(tag, tag)
        node = case.get("classname").replace(".", "/") + ".py::" + case.get("name")
        out.append((node, outcome, float(case.get("time"))))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="*")
    ap.add_argument("-j", type=int, default=max(1, min(16, (os.cpu_count() or 2) // 2)))
    ap.add_argument("-m")
    ap.add_argument("-k")
    ap.add_argument("--out", type=Path)
    args, extra = ap.parse_known_args()
    select = [a for flag, v in (("-m", args.m), ("-k", args.k)) if v is not None
              for a in (flag, v)]
    out = (args.out or Path(tempfile.mkdtemp(prefix="hotwell-tests-"))).resolve()
    out.mkdir(parents=True, exist_ok=True)

    env = environment()
    check_source(env)
    ids, collected = collect(select, args.paths, env)
    seconds = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else {}
    shards = deal(ids, args.j, seconds)
    print(f"{collected}; {len(shards)} processes; logs in {out}", flush=True)

    def run(k: int) -> tuple[int, int, float]:
        t0 = time.perf_counter()
        (out / f"{k:02d}.xml").unlink(missing_ok=True)
        with open(out / f"{k:02d}.log", "w") as log:
            # A temporary directory per process: concurrent pytest processes
            # sharing the default one can delete each other's files.
            p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                f"--basetemp={out / f'tmp{k:02d}'}",
                                f"--junitxml={out / f'{k:02d}.xml'}",
                                *select, *extra, *shards[k]],
                               cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        return k, p.returncode, time.perf_counter() - t0

    t0 = time.perf_counter()
    results: list[tuple[str, str, float]] = []
    bad = []
    with ThreadPoolExecutor(len(shards)) as pool:
        for f in as_completed([pool.submit(run, k) for k in range(len(shards))]):
            k, status, dt = f.result()
            text = (out / f"{k:02d}.log").read_text()
            print(f"  [{k:02d}] {dt:7.1f} s  {(text.strip().splitlines() or ['no output'])[-1]}",
                  flush=True)
            if status != 0:
                bad.append((k, status, text))
            if (out / f"{k:02d}.xml").exists():
                results += read_results(out / f"{k:02d}.xml")
    wall = time.perf_counter() - t0

    for k, status, text in sorted(bad):
        print(f"\n===== process {k:02d}, status {status} =====\n{text}")
    seen = Counter(node for node, _, _ in results)
    wrong = sorted(set(ids) ^ set(seen)) + sorted(n for n, c in seen.items() if c > 1)
    for node in wrong:
        print(f"NOT RUN EXACTLY ONCE: {node} (collected {node in ids}, results {seen[node]})")
    for node, outcome, _ in sorted(results):
        if outcome in ("failed", "error"):
            print(f"{outcome.upper()} {node}")
    seconds.update({node: round(dt, 3) for node, _, dt in results})
    DURATIONS.write_text(json.dumps(seconds, indent=0, sort_keys=True) + "\n")
    longest = max(results, key=lambda r: r[2], default=("none", "", 0.0))
    counts = Counter(outcome for _, outcome, _ in results)
    print(f"{', '.join(f'{n} {o}' for o, n in sorted(counts.items()))} of {len(ids)} collected "
          f"in {wall:.1f} s wall, {sum(r[2] for r in results):.1f} s of tests; "
          f"longest {longest[0]} {longest[2]:.1f} s")
    return 1 if bad or wrong or not ids else 0


if __name__ == "__main__":
    sys.exit(main())
