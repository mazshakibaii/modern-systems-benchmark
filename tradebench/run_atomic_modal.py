#!/usr/bin/env python3
"""Time the `atomic` benchmark on Modal. Produces results/atomic.json.

    ./build.sh && ./build.sh memory-setup
    modal run run_atomic_modal.py

Uses the binaries already built in this directory. Each of 3 fresh containers
(Ubuntu 22.04, 4 vCPU) is pinned to CPU 0, checks every binary against the
reference outputs, then runs 31 rounds. Each round runs every binary once in a
shuffled order, so slow drift affects all of them equally.
"""
import json
import os
import pathlib
import platform
import random
import statistics
import subprocess
import time

import modal

HERE = pathlib.Path(__file__).resolve().parent
RESULTS_PATH = HERE / "results/atomic.json"
N = 1_000_000
WARMUPS = 2
ROUNDS = 31
VALIDATION_NS = (1, 23, 1000, 100000, 1000000)

BINARIES = {}
for cc in ("gcc", "clang", "ftlc"):
    BINARIES[f"cpp-{cc}-atomic"] = f"cpp/bin/tradebench-{cc}-atomic"
    BINARIES[f"cpp-{cc}-atomic-no-hugepage"] = f"cpp/bin/tradebench-{cc}-atomic-no-hugepage"
    BINARIES[f"cpp-{cc}-atomic-fill-links"] = f"cpp/bin/tradebench-{cc}-atomic-fill-links"
    BINARIES[f"cpp-{cc}-atomic-both"] = f"cpp/bin/tradebench-{cc}-atomic-both"
BINARIES.update({
    "rust": "rust/bin/tradebench-rust-atomic",
    "silk": "silk/bin/tradebench-silk-atomic",
    "silk-safe": "silk/bin/tradebench-silk-atomic-safe",
    "kova": "kova/bin/tradebench-kova-atomic",
    "kova-safe": "kova/bin/tradebench-kova-atomic-safe",
    "blood": "blood/bin/tradebench-blood-atomic",
})

app = modal.App("tradebench-atomic")
image = (
    modal.Image.from_registry("ubuntu:22.04", add_python="3.10")
    .run_commands("mkdir -p /root/tradebench")
    .add_local_dir(str(HERE), "/root/tradebench", copy=True)
)


def local_toolchains():
    cmds = {
        "gcc": [os.environ.get("GCC", "g++"), "--version"],
        "clang": ["clang++", "--version"],
        "ftlc": ["ftlc", "--version"],
        "rust": ["rustc", "--version"],
        "cargo": ["cargo", "--version"],
        "blood": ["blood", "--version"],
        "kova": ["kova", "--version"],
        "silk": ["silk", "--version"],
    }
    out = {}
    for name, cmd in cmds.items():
        try:
            p = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
            out[name] = (p.stdout or "").strip().splitlines()[0] if p.stdout.strip() else f"exit {p.returncode}"
        except Exception as e:
            out[name] = f"unavailable: {e}"
    return out


@app.function(image=image, cpu=4.0, memory=4096, timeout=900, single_use_containers=True)
def run_container(run_id: int):
    root = pathlib.Path("/root/tradebench")
    expected = json.loads((root / "reference/expected_atomic.json").read_text())

    affinity_before = sorted(os.sched_getaffinity(0))
    pinned_cpu = 0 if 0 in affinity_before else affinity_before[0]
    try:
        os.sched_setaffinity(0, {pinned_cpu})
    except OSError as e:
        return {"error": f"sched_setaffinity failed: {e}", "affinity_before": affinity_before}
    affinity_after = sorted(os.sched_getaffinity(0))
    pinning_confirmed = affinity_after == [pinned_cpu]
    if not pinning_confirmed:
        return {
            "error": "pinning did not take effect",
            "affinity_before": affinity_before,
            "requested_cpu": pinned_cpu,
            "affinity_after": affinity_after,
        }

    # Verify a child process inherits the one-CPU affinity too.
    try:
        child_aff = subprocess.run(
            ["python3", "-c", "import os; print(sorted(os.sched_getaffinity(0)))"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
        ).stdout.strip()
    except Exception as e:
        child_aff = f"check failed: {e}"

    thp = None
    thp_error = None
    try:
        thp = open("/sys/kernel/mm/transparent_hugepage/enabled").read().strip()
    except OSError as e:
        thp_error = str(e)

    cpuinfo = {}
    try:
        for line in open("/proc/cpuinfo"):
            if ":" in line:
                k, v = line.split(":", 1)
                k = k.strip()
                if k in ("model name", "vendor_id", "cpu MHz", "cache size", "cpu cores") and k not in cpuinfo:
                    cpuinfo[k] = v.strip()
    except OSError:
        pass

    env_info = {
        "run_id": run_id,
        "platform": platform.platform(),
        "uname": " ".join(os.uname()),
        "hostname": os.uname().nodename,
        "cpu_count": os.cpu_count(),
        "affinity_before": affinity_before,
        "requested_cpu": pinned_cpu,
        "affinity_after": affinity_after,
        "child_affinity_check": child_aff,
        "pinning_confirmed": pinning_confirmed,
        "transparent_hugepage_enabled": thp,
        "transparent_hugepage_error": thp_error,
        "cpuinfo": cpuinfo,
        "started_at_epoch_s": time.time(),
    }

    missing = [rel for rel in BINARIES.values() if not (root / rel).is_file()]
    if missing:
        return {"error": f"missing binaries: {missing}", "environment": env_info}

    paths = {name: str(root / rel) for name, rel in BINARIES.items()}

    # 1) Validate every binary at every required N before any timing.
    validation = {}
    for name, path in paths.items():
        for n in VALIDATION_NS:
            want = expected[f"atomic {n}"]
            p = subprocess.run([path, "atomic", str(n)], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            got = p.stdout.strip()
            if p.returncode != 0 or got != want:
                return {
                    "error": f"validation mismatch: {name} atomic {n}",
                    "environment": env_info,
                    "validation": validation,
                    "returncode": p.returncode,
                    "got": got,
                    "want": want,
                    "stderr": p.stderr[-2000:],
                }
        validation[name] = {"ok": True, "tested_n": list(VALIDATION_NS)}

    # 2) Two warm-ups per binary.
    for name in BINARIES:
        for _ in range(WARMUPS):
            subprocess.run([paths[name], "atomic", str(N)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    # 3) 31 rounds, each binary once per round, order shuffled per round.
    rng = random.Random(20261231 + run_id)
    labels = list(BINARIES.keys())
    raw_ms = {name: [] for name in labels}
    round_order = []
    for _ in range(ROUNDS):
        order = labels[:]
        rng.shuffle(order)
        round_order.append(order)
        for name in order:
            t0 = time.perf_counter()
            p = subprocess.run(
                [paths[name], "atomic", str(N)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            t1 = time.perf_counter()
            if p.returncode != 0:
                return {
                    "error": f"timed run failed: {name} exit {p.returncode}",
                    "environment": env_info,
                    "validation": validation,
                    "round_order_so_far": round_order,
                }
            raw_ms[name].append(round((t1 - t0) * 1000.0, 4))

    timings = {}
    for name, vals in raw_ms.items():
        sv = sorted(vals)
        timings[name] = {
            "median_ms": round(statistics.median(sv), 3),
            "min_ms": round(sv[0], 3),
            "p95_ms": round(sv[int(len(sv) * 0.95) - 1], 3),
            "raw_ms": vals,
        }

    return {
        "environment": env_info,
        "validation": {"ok": True, "checked_n": list(VALIDATION_NS), "binaries": len(labels)},
        "rounds": ROUNDS,
        "warmups": WARMUPS,
        "shuffle_seed": 20261231 + run_id,
        "round_order": round_order,
        "timings": timings,
    }


@app.local_entrypoint()
def main():
    print("Local build toolchains:")
    toolchains = local_toolchains()
    for k, v in toolchains.items():
        print(f"  {k}: {v}")

    doc = {
        "mode": "atomic",
        "n": N,
        "rounds": ROUNDS,
        "warmups": WARMUPS,
        "p95_rule": "sorted(int(n*0.95)-1) (matches run_suite.py)",
        "validation_ns": list(VALIDATION_NS),
        "setup": {
            "runner": "Modal",
            "image": "ubuntu:22.04 + Python 3.10",
            "cpu_vcpu": 4.0,
            "memory_mb": 4096,
            "single_use_containers": True,
            "affinity": "os.sched_setaffinity(0, {pinned_cpu}); read back and child-checked",
            "binaries": BINARIES,
        },
        "toolchains": toolchains,
        "containers": [],
    }
    for i in range(1, 4):
        print(f"Running container {i}/3 ...", flush=True)
        res = run_container.remote(i)
        if "error" in res:
            print(json.dumps(res, indent=2))
            raise SystemExit(f"stopped: {res['error']}")
        env = res["environment"]
        print(
            f"  host={env['hostname']} affinity_before={env['affinity_before']} "
            f"affinity_after={env['affinity_after']} child={env['child_affinity_check']} "
            f"thp={env['transparent_hugepage_enabled']!r}",
            flush=True,
        )
        doc["containers"].append(res)
    RESULTS_PATH.write_text(json.dumps(doc, indent=2) + "\n")
    print("wrote", RESULTS_PATH)
