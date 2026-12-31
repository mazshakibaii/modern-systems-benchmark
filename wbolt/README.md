# wbolt

A small command-line tool written in five languages, to compare how they feel to
build and run day to day: compile time, startup, memory, binary size and speed.

The tool lists the [git worktrees](https://git-scm.com/docs/git-worktree) of a
repo. It is a tiny subset of [worktrunk](https://github.com/max-sixty/worktrunk),
a full worktree manager in Rust, which is included for scale.

- `wbolt list` finds every worktree and counts its files and bytes.
- `wbolt hash` does the same, then reads every file and hashes it (FNV-1a).

All seven builds print identical rows, totals and hashes.

## Results

Measured on an AMD EPYC 9645 (8 virtual CPUs) with Ubuntu 22.04, on a repo with
21 worktrees, 2,540 files and 2.3 MB. Raw data: [`results.json`](results.json).

Versions: GCC 11.4, Clang 22.1, FTLC 0.5.8, Rust 1.97.1, Silk 0.1.0-dev.13357,
Kova 0.3.3 and Blood 0.0.20. These are older than the ones used for `tradebench`.

### Running it

| | `list` | `hash` | Startup | Peak memory (`list`) |
|---|---:|---:|---:|---:|
| Silk | 5.8 ms | **14.2 ms** | 0.19 ms | 0.9 MB |
| Kova | **5.2 ms** | 17.5 ms | 0.26 ms | 0.9 MB |
| Blood | 5.6 ms | 16.4 ms | 0.59 ms | 1.6 MB |
| C++ FTLC | 5.7 ms | 16.8 ms | **0.16 ms** | **0.7 MB** |
| Rust | 6.1 ms | 17.2 ms | 0.74 ms | 2.1 MB |
| C++ GCC | 8.3 ms | 24.8 ms | 1.35 ms | 3.9 MB |
| C++ Clang | 8.6 ms | 25.4 ms | not measured | 3.8 MB |
| worktrunk, minimal list | 18.3 ms | | 16.19 ms | 15.1 MB |
| worktrunk, full list | 69.9 ms | | | 16.7 MB |

Medians of 60 runs for `list`, 40 for `hash` and 80 for startup. Startup is `list`
on a repo with one file. `list` varies by 1 to 2 ms between runs, so the top five
are tied.

### Building it

| | Clean build | After an edit | Binary |
|---|---:|---:|---:|
| Silk | **32 ms** | **2 ms** | 99 KB |
| C++ FTLC | 46 ms | same as clean | **90 KB**, static |
| Kova | 47 ms | 43 ms | 277 KB, static |
| Rust (`cargo build --release`) | 481 ms | 428 ms | 504 KB |
| Blood | 734 ms | 45 ms | 277 KB |
| C++ Clang | 1,558 ms | same as clean | 73 KB, dynamic |
| C++ GCC | 2,180 ms | same as clean | 103 KB, dynamic |

### What to take from it

- **The new toolchains are very fast to build with.** Silk, FTLC and Kova finish a
  clean optimised build in under 50 ms. GCC and Clang take around 2 seconds, mostly
  because of `<filesystem>`.
- **`list` is mostly about system calls, not the language.** With GCC and Clang,
  `std::filesystem` asks the system about every file separately. Most of the others
  get the file type along with the directory listing.
- **FTLC beats GCC and Clang on the same source**, by about a third on `hash`.
- **worktrunk is not a like-for-like comparison.** It does far more, including git
  status for every worktree.

### Writing it

| | Lines of code | Notes |
|---|---:|---|
| C++ | 160 | Compiled first time with all three compilers |
| Rust | 184 | Compiled first time, no dependencies |
| Kova | 217 | Strict, but the best error messages: each one suggested a fix |
| Blood | 219 | Clear errors. Integer overflow traps unless you opt out |
| Silk | 300 | The most verbose. Strict borrow checking, clear error locations |

## Run it

You need all of `g++`, `clang++`, `ftlc`, `rustc`, `cargo`, `silk`, `kova`, `blood`
and git 2.43 or later on your `PATH`, plus worktrunk 0.86.0:

```sh
export WBOLT_WORK=/tmp/wbolt
./gen_repo.sh                   # create the test repo
git clone --depth 1 --branch v0.86.0 \
  https://github.com/max-sixty/worktrunk "$WBOLT_WORK/worktrunk-src"
# download the worktrunk v0.86.0 release binary to $WBOLT_WORK/wt-real
python3 run_bench.py            # writes results.local.json
```

To try a single version without the benchmark:

```sh
g++ -std=c++20 -O3 cpp/wbolt.cpp -o /tmp/wbolt-cpp
cd "$WBOLT_WORK/repo" && /tmp/wbolt-cpp list
```
