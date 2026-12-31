#!/usr/bin/env python3
"""Check and time every tradebench binary that has been built.

    python3 run_suite.py            check outputs, then time everything
    python3 run_suite.py --check    only check outputs against the references
    python3 run_suite.py --pin 0    run everything on CPU 0 (Linux only)

Results go to results/local.json (git-ignored) unless --out is given.
"""
import argparse
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# mode -> (N, timed runs)
SUITE_MODES = {
    "match": (5_000_000, 11),
    "settle": (5_000_000, 15),
    "exchange": (1_000_000, 9),
    "latency": (1_000_000, 7),
    "parse": (1_000_000, 9),
    "settle2": (5_000_000, 11),
}
ATOMIC_MODES = {"atomic": (1_000_000, 9)}

# "-safe" builds have no unsafe code and keep bounds checks on. The Blood source
# is already safe, and so is the Rust atomic source, so they have one build each.
SUITE_BINARIES = {
    "cpp-gcc": "cpp/bin/tradebench-gcc",
    "cpp-clang": "cpp/bin/tradebench-clang",
    "cpp-ftlc": "cpp/bin/tradebench-ftlc",
    "rust": "rust/bin/tradebench-rust",
    "rust-safe": "rust/bin/tradebench-rust-safe",
    "silk": "silk/bin/tradebench-silk",
    "silk-safe": "silk/bin/tradebench-silk-safe",
    "kova": "kova/bin/tradebench-kova",
    "kova-safe": "kova/bin/tradebench-kova-safe",
    "blood": "blood/bin/tradebench-blood",
}
ATOMIC_BINARIES = {
    "cpp-gcc-atomic": "cpp/bin/tradebench-gcc-atomic",
    "cpp-clang-atomic": "cpp/bin/tradebench-clang-atomic",
    "cpp-ftlc-atomic": "cpp/bin/tradebench-ftlc-atomic",
    "rust-atomic": "rust/bin/tradebench-rust-atomic",
    "silk-atomic": "silk/bin/tradebench-silk-atomic",
    "silk-atomic-safe": "silk/bin/tradebench-silk-atomic-safe",
    "kova-atomic": "kova/bin/tradebench-kova-atomic",
    "kova-atomic-safe": "kova/bin/tradebench-kova-atomic-safe",
    "blood-atomic": "blood/bin/tradebench-blood-atomic",
}

LATENCY_RE = re.compile(
    r"p50_ns=(\d+) p99_ns=(\d+) p999_ns=(\d+) p9999_ns=(\d+) checksum=(\d+)"
)


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"failed: {cmd}\n{p.stdout}\n{p.stderr}")
    return p.stdout.strip()


def load_expected():
    expected = {}
    for name in ("baseline", "exchange", "atomic"):
        expected.update(json.loads((ROOT / f"reference/expected_{name}.json").read_text()))
    return expected


def parse_latency(out):
    m = LATENCY_RE.search(out)
    if not m:
        raise RuntimeError(f"unexpected latency output: {out}")
    keys = ("p50_ns", "p99_ns", "p999_ns", "p9999_ns", "checksum")
    return dict(zip(keys, map(int, m.groups())))


def check(path, expected, mode, n):
    """Return None if the output matches the reference, else a description."""
    out = run([path, mode, str(n)])
    if mode == "latency":  # only the checksum is deterministic; it equals match N
        got = parse_latency(out)["checksum"]
        want = int(expected[f"match {n}"].split("checksum=")[1])
    else:
        got, want = out, expected[f"{mode} {n}"]
    return None if got == want else f"{mode} {n}:\n   got: {got}\n  want: {want}"


def check_all(suite, atomic, expected):
    # settle2 23 ends on a rejected transfer, so it covers the final batch flush.
    suite_cases = [
        (m, n) for n in (1_000, 100_000)
        for m in ("match", "settle", "exchange", "parse", "settle2")
    ] + [("settle2", 23)] + [(m, n) for m, (n, _) in SUITE_MODES.items()]
    atomic_cases = [("atomic", n) for n in (1, 23, 1_000, 100_000, 1_000_000)]

    ok = {}
    for binaries, cases in ((suite, suite_cases), (atomic, atomic_cases)):
        for name, path in binaries.items():
            errors = [e for m, n in cases if (e := check(path, expected, m, n))]
            ok[name] = not errors
            print(f"{'ok  ' if ok[name] else 'FAIL'} {name} ({len(cases)} checks)")
            for e in errors:
                print("  " + e)
    return ok


def timed(cmd, runs, warmup=2):
    """Wall-clock time of whole processes, in milliseconds."""
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    for _ in range(warmup):
        subprocess.run(cmd, **quiet)
    ts = []
    for _ in range(runs):
        t0 = time.perf_counter()
        subprocess.run(cmd, **quiet)
        ts.append((time.perf_counter() - t0) * 1000.0)
    ts.sort()
    return {
        "median_ms": round(statistics.median(ts), 3),
        "min_ms": round(ts[0], 3),
        "p95_ms": round(ts[int(len(ts) * 0.95) - 1], 3),
        "runs": runs,
    }


def build_rusage():
    out = ROOT / "bin/rusage"
    if not out.exists():
        out.parent.mkdir(exist_ok=True)
        subprocess.run(["g++", "-O2", str(ROOT.parent / "tools/rusage.cpp"), "-o", str(out)], check=True)
    return str(out)


def measure(suite, atomic):
    rusage = build_rusage()
    runtime, rss, percentiles = {}, {}, {}
    for binaries, modes in ((suite, SUITE_MODES), (atomic, ATOMIC_MODES)):
        for mode, (n, runs) in modes.items():
            runtime[mode], rss[mode] = {}, {}
            for name, path in binaries.items():
                cmd = [path, mode, str(n)]
                runtime[mode][name] = timed(cmd, runs)
                rss[mode][name] = int(run([rusage] + cmd))
                print(f"{mode:9s} {name:18s} {runtime[mode][name]['median_ms']:9.2f} ms")
                if mode == "latency":
                    samples = [parse_latency(run(cmd)) for _ in range(3)]
                    percentiles[name] = {
                        k: int(statistics.median(s[k] for s in samples))
                        for k in ("p50_ns", "p99_ns", "p999_ns", "p9999_ns")
                    }
    return {"runtime_ms": runtime, "peak_rss_kb": rss, "latency_percentiles_ns": percentiles}


def environment():
    env = {
        "platform": platform.platform(),
        "uname": " ".join(os.uname()),
        "cpu_count": os.cpu_count(),
    }
    if hasattr(os, "sched_getaffinity"):
        env["affinity"] = sorted(os.sched_getaffinity(0))
    return env


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="check outputs without timing")
    ap.add_argument("--out", type=Path, default=ROOT / "results/local.json")
    ap.add_argument("--pin", type=int, metavar="CPU", help="pin this process and its children to one CPU")
    args = ap.parse_args()
    if args.pin is not None:
        os.sched_setaffinity(0, {args.pin})

    def built(binaries):
        found = {k: str(ROOT / v) for k, v in binaries.items() if (ROOT / v).exists()}
        if missing := sorted(set(binaries) - set(found)):
            print("not built:", ", ".join(missing))
        return found

    suite, atomic = built(SUITE_BINARIES), built(ATOMIC_BINARIES)
    if not suite and not atomic:
        sys.exit("nothing to run: build something first with ./build.sh")

    correct = check_all(suite, atomic, load_expected())
    if not all(correct.values()):
        sys.exit("some outputs do not match the references; not timing")
    if args.check:
        return

    results = {
        "modes": {**SUITE_MODES, **ATOMIC_MODES},
        "environment": environment(),
        "correct": correct,
        **measure(suite, atomic),
        "binaries": {k: {"bytes": os.path.getsize(v)} for k, v in {**suite, **atomic}.items()},
    }
    args.out.write_text(json.dumps(results, indent=2) + "\n")
    print("wrote", args.out)


if __name__ == "__main__":
    main()
