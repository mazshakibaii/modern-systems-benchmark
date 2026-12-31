#!/usr/bin/env python3
"""Build, check and time the wbolt implementations against worktrunk.

See README.md for setup. Needs g++, clang++, ftlc, rustc, cargo, blood, kova,
silk and git >= 2.43 on PATH. Everything is built and run inside $WBOLT_WORK
(default /tmp/wbolt), which must already hold the test repo from gen_repo.sh, a
worktrunk binary named `wt-real` and its source in `worktrunk-src`.

Results go to results.local.json (git-ignored) unless a path is given.
"""
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
WORK = os.environ.get("WBOLT_WORK", "/tmp/wbolt")
REPO = f"{WORK}/repo"
BIN = f"{WORK}/bin"
ENV = os.environ.copy()
ENV["NO_COLOR"] = "1"

CPP = f"{ROOT}/cpp/wbolt.cpp"
BLOOD_SRC = f"{ROOT}/blood"
RUST_SRC = f"{ROOT}/rust/src/main.rs"
RUST_DIR = f"{ROOT}/rust"
KOVA_SRC = f"{ROOT}/kova"
SILK_SRC = f"{ROOT}/silk/src/main.silk"

COMPILERS = {
    "cpp-gcc": (["g++", "-std=c++20", "-O3", CPP, "-o"], f"{BIN}/wbolt-gcc"),
    "cpp-clang": (["clang++", "-std=c++20", "-O3", CPP, "-o"], f"{BIN}/wbolt-clang"),
    "cpp-ftlc": (["ftlc", "-std=c++23", "-O3", CPP, "-o"], f"{BIN}/wbolt-ftlc"),
    "rust": (["rustc", "-O", "--edition", "2024", RUST_SRC, "-o"], f"{BIN}/wbolt-rust"),
}


def run(cmd, cwd=REPO, check=True):
    p = subprocess.run(cmd, cwd=cwd, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"command failed: {cmd}\n{p.stdout}\n{p.stderr}")
    return p


def timed_runs(cmd, cwd, runs, warmup=3):
    for _ in range(warmup):
        subprocess.run(cmd, cwd=cwd, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        p = subprocess.run(cmd, cwd=cwd, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t1 = time.perf_counter()
        if p.returncode != 0:
            raise RuntimeError(f"nonzero exit {p.returncode}: {cmd}")
        times.append((t1 - t0) * 1000.0)
    times.sort()
    return {
        "median_ms": round(statistics.median(times), 3),
        "min_ms": round(times[0], 3),
        "p95_ms": round(times[int(len(times) * 0.95) - 1], 3),
        "runs": runs,
    }


RUSAGE = f"{BIN}/rusage"


def ensure_rusage():
    os.makedirs(BIN, exist_ok=True)
    if not os.path.exists(RUSAGE):
        run(["g++", "-O2", f"{ROOT}/../tools/rusage.cpp", "-o", RUSAGE])


def peak_rss_kb(cmd, cwd):
    p = run([RUSAGE] + cmd, cwd=cwd)
    return int(p.stdout.strip())


def build_all():
    os.makedirs(BIN, exist_ok=True)
    ensure_rusage()
    comp = {}
    # C++: time fresh compiles (5 runs each, median)
    for name, (prefix, out) in COMPILERS.items():
        runs = []
        for i in range(5):
            t0 = time.perf_counter()
            run(prefix + [f"{out}.{i}"])
            runs.append((time.perf_counter() - t0) * 1000.0)
        runs.sort()
        shutil.copyfile(f"{out}.{4}", out)
        os.chmod(out, 0o755)
        for i in range(5):
            os.unlink(f"{out}.{i}")
        comp[name] = {"compile_ms_median": round(statistics.median(runs), 2),
                      "compile_ms_min": round(runs[0], 2),
                      "runs_ms": [round(x, 2) for x in runs]}
    # Blood: cold (no .blood store) and warm/incremental builds
    cold_times, warm_times, inc_times, check_times = [], [], [], []
    cold_dir = f"{WORK}/blood-cold"
    for i in range(3):
        shutil.rmtree(cold_dir, ignore_errors=True)
        os.makedirs(cold_dir)
        for f in ("main.blood", "package.blood"):
            shutil.copyfile(f"{BLOOD_SRC}/{f}", f"{cold_dir}/{f}")
        t0 = time.perf_counter()
        run(["blood", "build", "--release"], cwd=cold_dir)
        cold_times.append((time.perf_counter() - t0) * 1000.0)
        t0 = time.perf_counter()
        run(["blood", "build", "--release"], cwd=cold_dir)
        warm_times.append((time.perf_counter() - t0) * 1000.0)
        with open(f"{cold_dir}/main.blood", "a") as fh:
            fh.write("\n// bench touch\n")
        t0 = time.perf_counter()
        run(["blood", "build", "--release"], cwd=cold_dir)
        inc_times.append((time.perf_counter() - t0) * 1000.0)
        with open(f"{cold_dir}/main.blood", "a") as fh:
            fh.write("\n// bench check touch\n")
        t0 = time.perf_counter()
        run(["blood", "check"], cwd=cold_dir)
        check_times.append((time.perf_counter() - t0) * 1000.0)
    shutil.copyfile(f"{cold_dir}/wbolt", f"{BIN}/wbolt-blood")
    os.chmod(f"{BIN}/wbolt-blood", 0o755)
    store_bytes = 0
    for dp, _, fns in os.walk(f"{cold_dir}/.blood"):
        for fn in fns:
            try:
                store_bytes += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
    comp["blood"] = {
        "cold_build_ms_median": round(statistics.median(cold_times), 2),
        "warm_noop_ms_median": round(statistics.median(warm_times), 2),
        "incremental_edit_ms_median": round(statistics.median(inc_times), 2),
        "check_after_edit_ms_median": round(statistics.median(check_times), 2),
        "cold_runs_ms": [round(x, 1) for x in cold_times],
        "store_disk_bytes": store_bytes,
    }
    # also measure --dev cold build once
    dev_dir = f"{WORK}/blood-dev"
    shutil.rmtree(dev_dir, ignore_errors=True)
    os.makedirs(dev_dir)
    for f in ("main.blood", "package.blood"):
        shutil.copyfile(f"{BLOOD_SRC}/{f}", f"{dev_dir}/{f}")
    t0 = time.perf_counter()
    run(["blood", "build", "--dev"], cwd=dev_dir)
    comp["blood"]["dev_cold_build_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    comp["blood"]["dev_binary_bytes"] = os.path.getsize(f"{dev_dir}/wbolt")
    # warm blood test run
    run(["blood", "test"], cwd=cold_dir)
    test_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        run(["blood", "test"], cwd=cold_dir)
        test_times.append((time.perf_counter() - t0) * 1000.0)
    comp["blood"]["test_warm_ms_median"] = round(statistics.median(test_times), 2)
    # rustc stripped binary size (same source, -C strip=symbols)
    run(["rustc", "-O", "--edition", "2024", "-C", "strip=symbols", RUST_SRC, "-o", f"{BIN}/wbolt-rust-stripped"])
    comp["rust"]["stripped_binary_bytes"] = os.path.getsize(f"{BIN}/wbolt-rust-stripped")
    # cargo project build: cold, incremental release, cargo check
    rust_cold = f"{WORK}/rust-cold"
    rust_target = f"{WORK}/rust-target"
    shutil.rmtree(rust_cold, ignore_errors=True)
    shutil.rmtree(rust_target, ignore_errors=True)
    shutil.copytree(RUST_DIR, rust_cold, ignore=shutil.ignore_patterns("target"))
    cenv = ENV.copy()
    cenv["CARGO_TARGET_DIR"] = rust_target
    cargo_cmds = {}
    def cargo_run(args, cwd=rust_cold):
        return subprocess.run(["cargo"] + args, cwd=cwd, env=cenv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    t0 = time.perf_counter()
    p = cargo_run(["build", "--release"])
    if p.returncode != 0:
        raise RuntimeError(p.stderr)
    cargo_cmds["cold_build_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    t0 = time.perf_counter()
    p = cargo_run(["build", "--release"])
    cargo_cmds["warm_noop_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    os.utime(f"{rust_cold}/src/main.rs", None)
    t0 = time.perf_counter()
    p = cargo_run(["build", "--release"])
    cargo_cmds["incremental_edit_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    os.utime(f"{rust_cold}/src/main.rs", None)
    t0 = time.perf_counter()
    p = cargo_run(["check"])
    cargo_cmds["check_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    cargo_cmds["binary_bytes"] = os.path.getsize(f"{rust_target}/release/wbolt")
    du = subprocess.run(["du", "-sb", rust_target], capture_output=True, text=True).stdout.split()[0]
    cargo_cmds["target_disk_bytes"] = int(du)
    comp["rust"]["cargo"] = cargo_cmds
    # Kova package build: cold release, warm no-op, edit/incremental, no-cache, check, test
    kova_cold = f"{WORK}/kova-cold"
    def copy_kova(dst):
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst)
        shutil.copyfile(f"{KOVA_SRC}/kova.toml", f"{dst}/kova.toml")
        shutil.copytree(f"{KOVA_SRC}/src", f"{dst}/src")
    def kova_build_ms(cwd, extra=()):
        t0 = time.perf_counter()
        run(["kova", "build", "--release"] + list(extra), cwd=cwd)
        return (time.perf_counter() - t0) * 1000.0
    kova_cold_times = []
    for i in range(5):
        copy_kova(f"{WORK}/kova-cold-{i}")
        kova_cold_times.append(kova_build_ms(f"{WORK}/kova-cold-{i}"))
    copy_kova(kova_cold)
    kova_cold_times_median = statistics.median(kova_cold_times)
    kova_nocache_times = []
    for i in range(5):
        kova_nocache_times.append(kova_build_ms(kova_cold, ["--no-cache"]))
    # warm no-op build
    kova_warm_times = [kova_build_ms(kova_cold) for _ in range(3)]
    # incremental edit
    kova_inc_times = []
    for _ in range(3):
        with open(f"{kova_cold}/src/main.kova", "a") as fh:
            fh.write("\n// bench touch\n")
        kova_inc_times.append(kova_build_ms(kova_cold))
    # check --release on a fresh copy
    kova_check_times = []
    for i in range(3):
        cdir = f"{WORK}/kova-check-{i}"
        copy_kova(cdir)
        t0 = time.perf_counter()
        run(["kova", "check", "--release"], cwd=cdir)
        kova_check_times.append((time.perf_counter() - t0) * 1000.0)
    # test: cold --no-cache (real compile+run) and warm cached
    t0 = time.perf_counter()
    run(["kova", "test", "--no-cache"], cwd=kova_cold)
    kova_test_cold_ms = (time.perf_counter() - t0) * 1000.0
    kova_test_warm_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        run(["kova", "test"], cwd=kova_cold)
        kova_test_warm_times.append((time.perf_counter() - t0) * 1000.0)
    shutil.copyfile(f"{kova_cold}/kova-out/release/wbolt", f"{BIN}/wbolt-kova")
    os.chmod(f"{BIN}/wbolt-kova", 0o755)
    comp["kova"] = {
        "cold_build_ms_median": round(kova_cold_times_median, 2),
        "cold_build_ms_min": round(min(kova_cold_times), 2),
        "cold_runs_ms": [round(x, 2) for x in kova_cold_times],
        "nocache_build_ms_median": round(statistics.median(kova_nocache_times), 2),
        "warm_noop_ms_median": round(statistics.median(kova_warm_times), 2),
        "incremental_edit_ms_median": round(statistics.median(kova_inc_times), 2),
        "check_release_ms_median": round(statistics.median(kova_check_times), 2),
        "test_cold_nocache_ms": round(kova_test_cold_ms, 2),
        "test_warm_ms_median": round(statistics.median(kova_test_warm_times), 2),
    }
    # Silk: project build (direct backend, release) with and without compiler cache
    silk_cold = f"{WORK}/silk-cold"
    def copy_silk(dst):
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(f"{dst}/src")
        shutil.copyfile(SILK_SRC, f"{dst}/src/main.silk")
    copy_silk(silk_cold)
    run(["silk", "build", "--release", "--no-cache"], cwd=silk_cold)
    silk_nocache_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        run(["silk", "build", "--release", "--no-cache"], cwd=silk_cold)
        silk_nocache_times.append((time.perf_counter() - t0) * 1000.0)
    shutil.copyfile(f"{silk_cold}/.silk-cache/out/app", f"{BIN}/wbolt-silk")
    os.chmod(f"{BIN}/wbolt-silk", 0o755)
    silk_warm_times = []
    for _ in range(3):
        t0 = time.perf_counter()
        run(["silk", "build", "--release"], cwd=silk_cold)
        silk_warm_times.append((time.perf_counter() - t0) * 1000.0)
    silk_inc_times = []
    for _ in range(3):
        with open(f"{silk_cold}/src/main.silk", "a") as fh:
            fh.write("\n// bench touch\n")
        t0 = time.perf_counter()
        run(["silk", "build", "--release"], cwd=silk_cold)
        silk_inc_times.append((time.perf_counter() - t0) * 1000.0)
    # fresh project copy with global cache (normal cold project)
    silk_fresh = f"{WORK}/silk-fresh"
    copy_silk(silk_fresh)
    silk_fresh_times = []
    for i in range(3):
        c = f"{WORK}/silk-fresh-{i}"
        copy_silk(c)
        t0 = time.perf_counter()
        run(["silk", "build", "--release"], cwd=c)
        silk_fresh_times.append((time.perf_counter() - t0) * 1000.0)
    comp["silk"] = {
        "nocache_build_ms_median": round(statistics.median(silk_nocache_times), 2),
        "nocache_build_ms_min": round(min(silk_nocache_times), 2),
        "nocache_runs_ms": [round(x, 2) for x in silk_nocache_times],
        "cold_project_ms_median": round(statistics.median(silk_fresh_times), 2),
        "cold_project_runs_ms": [round(x, 2) for x in silk_fresh_times],
        "warm_noop_ms_median": round(statistics.median(silk_warm_times), 2),
        "incremental_edit_ms_median": round(statistics.median(silk_inc_times), 2),
    }
    return comp


def correctness():
    outs = {}
    for name in ("wbolt-gcc", "wbolt-clang", "wbolt-ftlc", "wbolt-rust", "wbolt-blood", "wbolt-kova", "wbolt-silk"):
        p = run([f"{BIN}/{name}", "list"])
        outs[name] = sorted(p.stdout.strip().splitlines())
    listing = {k: v for k, v in outs.items()}
    same = all(v == listing["wbolt-gcc"] for v in listing.values())
    hashes = {}
    for name in ("wbolt-gcc", "wbolt-clang", "wbolt-ftlc", "wbolt-rust", "wbolt-blood", "wbolt-kova", "wbolt-silk"):
        p = run([f"{BIN}/{name}", "hash"])
        hashes[name] = p.stdout.strip().splitlines()[-1]
    return {
        "list_output_identical": same,
        "rows": len(listing["wbolt-gcc"]),
        "summary": listing["wbolt-gcc"][-1],
        "hash": hashes,
        "hash_identical": len(set(hashes.values())) == 1,
    }


def main():
    comp = build_all()
    results = {"compilers": comp, "correctness": correctness()}
    # validate worktrunk output
    wt = f"{WORK}/wt-real"
    wt_min = run([wt, "list", "--minimal"]).stdout
    wt_full = run([wt, "list"]).stdout
    results["worktrunk"] = {
        "minimal_lines": len(wt_min.strip().splitlines()),
        "full_lines": len(wt_full.strip().splitlines()),
    }

    binaries = {
        "cpp-gcc": f"{BIN}/wbolt-gcc",
        "cpp-clang": f"{BIN}/wbolt-clang",
        "cpp-ftlc": f"{BIN}/wbolt-ftlc",
        "rust": f"{BIN}/wbolt-rust",
        "rust-stripped": f"{BIN}/wbolt-rust-stripped",
        "blood": f"{BIN}/wbolt-blood",
        "kova": f"{BIN}/wbolt-kova",
        "silk": f"{BIN}/wbolt-silk",
        "worktrunk": wt,
    }
    results["artifacts"] = {
        k: {
            "bytes": os.path.getsize(v),
            "file": run(["file", "-b", v], cwd=WORK, check=False).stdout.strip(),
        } for k, v in binaries.items()
    }

    workloads = {
        "list": {
            "cpp-gcc": [f"{BIN}/wbolt-gcc", "list"],
            "cpp-clang": [f"{BIN}/wbolt-clang", "list"],
            "cpp-ftlc": [f"{BIN}/wbolt-ftlc", "list"],
            "rust": [f"{BIN}/wbolt-rust", "list"],
            "blood": [f"{BIN}/wbolt-blood", "list"],
            "kova": [f"{BIN}/wbolt-kova", "list"],
            "silk": [f"{BIN}/wbolt-silk", "list"],
            "worktrunk-minimal": [wt, "list", "--minimal"],
            "worktrunk-full": [wt, "list"],
            "git-worktree-list": ["git", "worktree", "list", "--porcelain"],
        },
        "hash": {
            "cpp-gcc": [f"{BIN}/wbolt-gcc", "hash"],
            "cpp-clang": [f"{BIN}/wbolt-clang", "hash"],
            "cpp-ftlc": [f"{BIN}/wbolt-ftlc", "hash"],
            "rust": [f"{BIN}/wbolt-rust", "hash"],
            "blood": [f"{BIN}/wbolt-blood", "hash"],
            "kova": [f"{BIN}/wbolt-kova", "hash"],
            "silk": [f"{BIN}/wbolt-silk", "hash"],
        },
    }
    results["runtime_ms"] = {}
    results["peak_rss_kb"] = {}
    for wname, cmds in workloads.items():
        results["runtime_ms"][wname] = {}
        results["peak_rss_kb"][wname] = {}
        for name, cmd in cmds.items():
            runs = 60 if wname == "list" else 40
            results["runtime_ms"][wname][name] = timed_runs(cmd, REPO, runs)
            results["peak_rss_kb"][wname][name] = peak_rss_kb(cmd, REPO)

    # tiny repo: startup + minimal work
    tiny = f"{WORK}/tiny"
    shutil.rmtree(tiny, ignore_errors=True)
    os.makedirs(tiny)
    run(["git", "init", "-q", "-b", "main"], cwd=tiny)
    run(["git", "config", "user.email", "b@e.c"], cwd=tiny)
    run(["git", "config", "user.name", "b"], cwd=tiny)
    open(f"{tiny}/x.txt", "w").write("x\n")
    run(["git", "add", "."], cwd=tiny)
    run(["git", "commit", "-qm", "init"], cwd=tiny)
    results["tiny_repo_ms"] = {
        "cpp-gcc": timed_runs([f"{BIN}/wbolt-gcc", "list"], tiny, 80),
        "cpp-ftlc": timed_runs([f"{BIN}/wbolt-ftlc", "list"], tiny, 80),
        "rust": timed_runs([f"{BIN}/wbolt-rust", "list"], tiny, 80),
        "blood": timed_runs([f"{BIN}/wbolt-blood", "list"], tiny, 80),
        "kova": timed_runs([f"{BIN}/wbolt-kova", "list"], tiny, 80),
        "silk": timed_runs([f"{BIN}/wbolt-silk", "list"], tiny, 80),
        "worktrunk-minimal": timed_runs([wt, "list", "--minimal"], tiny, 80),
    }

    # LOC metrics
    def count_loc(path):
        raw = nonblank = code = 0
        block = False
        with open(path) as f:
            for line in f:
                raw += 1
                s = line.strip()
                if not s:
                    continue
                nonblank += 1
                if block:
                    if "*/" in s:
                        block = False
                    continue
                if s.startswith("//"):
                    continue
                if s.startswith("/*"):
                    if "*/" not in s:
                        block = True
                    continue
                code += 1
        return {"raw": raw, "nonblank": nonblank, "code_like": code}

    loc = {
        "cpp_wbolt": count_loc(CPP),
        "rust_wbolt": count_loc(RUST_SRC),
        "blood_wbolt": count_loc(f"{BLOOD_SRC}/main.blood"),
        "kova_wbolt": count_loc(f"{KOVA_SRC}/src/main.kova"),
        "silk_wbolt": count_loc(SILK_SRC),
    }
    rs_files = []
    for dp, _, fns in os.walk(f"{WORK}/worktrunk-src/src"):
        for fn in fns:
            if fn.endswith(".rs"):
                rs_files.append(os.path.join(dp, fn))
    rs = {"raw": 0, "nonblank": 0, "code_like": 0, "files": len(rs_files)}
    for f in rs_files:
        c = count_loc(f)
        for k in ("raw", "nonblank", "code_like"):
            rs[k] += c[k]
    lock = open(f"{WORK}/worktrunk-src/Cargo.lock").read()
    loc["worktrunk_src_rs"] = rs
    loc["worktrunk_locked_packages"] = lock.count("[[package]]")
    results["loc"] = loc

    results["environment"] = {
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "versions": {
            tool: (run([tool, "--version"], cwd=WORK, check=False).stdout.strip().splitlines() or ["unknown"])[0]
            for tool in ("g++", "clang++", "ftlc", "rustc", "blood", "kova", "silk", "git")
        },
    }

    out_path = sys.argv[1] if len(sys.argv) > 1 else f"{ROOT}/results.local.json"
    with open(out_path, "w") as f:
        json.dump(results, f, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
