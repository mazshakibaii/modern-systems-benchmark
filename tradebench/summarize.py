#!/usr/bin/env python3
"""Print the tables in RESULTS.md from the committed raw data in results/."""
import json
import statistics
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"
FILLS = 582_198  # fills in `atomic 1000000`

NAMES = {
    "silk": "Silk", "silk-safe": "Silk (safe)", "kova": "Kova", "kova-safe": "Kova (safe)",
    "rust": "Rust", "rust-safe": "Rust (safe)", "blood": "Blood",
    "cpp-gcc": "C++ GCC", "cpp-clang": "C++ Clang", "cpp-ftlc": "C++ FTLC",
}


def table(header, rows):
    print("| " + " | ".join(header) + " |")
    print("|---" + "|---:" * (len(header) - 1) + "|")
    for row in rows:
        print("| " + " | ".join(row) + " |")
    print()


def atomic():
    containers = json.loads((RESULTS / "atomic.json").read_text())["containers"]
    keys = {"cpp-gcc-atomic": "C++ GCC", "cpp-clang-atomic": "C++ Clang", "cpp-ftlc-atomic": "C++ FTLC",
            "silk": "Silk", "kova": "Kova", "silk-safe": "Silk (safe)", "kova-safe": "Kova (safe)",
            "rust": "Rust (safe)", "blood": "Blood (safe)"}
    rows = []
    for key, name in keys.items():
        timings = [c["timings"][key] for c in containers]
        pooled = statistics.median(x for t in timings for x in t["raw_ms"])
        rows.append((pooled, name, [t["median_ms"] for t in timings]))
    rows.sort()
    best = rows[0][0]
    print("### atomic\n")
    table(["Build", "Median", "Messages/s", "vs. fastest", "Per fill", "Container medians"],
          [[name, f"{ms:.2f} ms", f"{1000 / ms:.1f}M", f"{ms / best:.2f}×", f"{ms * 1e6 / FILLS:.1f} ns",
            " / ".join(f"{m:.1f}" for m in per)] for ms, name, per in rows])


def suite():
    data = json.loads((RESULTS / "suite.json").read_text())
    modes = ["match", "settle", "exchange", "latency", "parse", "settle2"]
    order = ["cpp-gcc", "cpp-clang", "cpp-ftlc", "rust", "silk", "kova", "blood"]
    for title, keys in (("suite, optimised builds", order),
                        ("suite, safe builds", ["rust-safe", "silk-safe", "kova-safe", "blood"])):
        print(f"### {title}\n")
        best = {m: min(data["runtime_ms"][m][k]["median_ms"] for k in keys) for m in modes}
        rows = []
        for k in keys:
            cells = []
            for m in modes:
                ms = data["runtime_ms"][m][k]["median_ms"]
                cells.append(f"**{ms:.1f}**" if ms == best[m] else f"{ms:.1f}")
            rows.append([NAMES[k]] + cells)
        table(["Median ms"] + modes, rows)

    print("### per-order latency (ns)\n")
    pct = data["latency_percentiles_ns"]
    table(["Build", "p50", "p99", "p99.9", "p99.99"],
          [[NAMES[k]] + [f"{pct[k][p]:,}" for p in ("p50_ns", "p99_ns", "p999_ns", "p9999_ns")]
           for k in order + ["rust-safe", "silk-safe", "kova-safe"]])

    print("### peak memory (MB) and binary size (KB)\n")
    table(["Build", "match", "exchange", "settle2", "Binary"],
          [[NAMES[k]] + [f"{data['peak_rss_kb'][m][k] / 1024:.1f}" for m in ("match", "exchange", "settle2")]
           + [f"{data['binaries'][k]['bytes'] / 1000:.0f}"] for k in order + ["rust-safe", "silk-safe", "kova-safe"]])


if __name__ == "__main__":
    atomic()
    suite()
