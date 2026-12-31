# modern-systems-benchmark

How fast are the newest native languages next to C++ and Rust? This repo
implements the same programs in each of them, checks that every version produces
identical output, and times them.

![Balls bouncing across a lane per language, each at the speed that language runs the benchmark](assets/atomic-benchmark.gif)

<sub>Speeds in the animation are rounded by up to 3% so it loops cleanly. The numbers are exact.
[Still image](assets/atomic-benchmark.png)</sub>

## Results

Time to process 1 million order messages through a small trading and settlement
engine. Every language uses the same algorithm and memory layout.

**Unsafe mode** (raw pointers, or bounds checks off)

| | Runtime | Messages/s | vs. fastest |
|---|---:|---:|---:|
| **Silk** | **32.56 ms** | **30.7M** | **1.00×** |
| C++ (FTLC) | 36.52 ms | 27.4M | 1.12× |
| C++ (Clang) | 37.50 ms | 26.7M | 1.15× |
| C++ (GCC) | 40.88 ms | 24.5M | 1.26× |
| Kova | 41.36 ms | 24.2M | 1.27× |

**Safe mode** (no unsafe code, bounds checks on)

| | Runtime | Messages/s | vs. fastest |
|---|---:|---:|---:|
| **Silk** | **34.88 ms** | **28.7M** | **1.07×** |
| Kova | 42.75 ms | 23.4M | 1.31× |
| Rust | 45.34 ms | 22.1M | 1.39× |
| Blood | 54.80 ms | 18.2M | 1.68× |

Median of 93 single-threaded runs across 3 Modal containers, pinned to one CPU.

What to take from it:

- **Silk is fastest in both modes**, and its safe build is slightly ahead of every
  unchecked C++ build.
- **Safety is cheap here.** It costs Silk 7% and Kova 3%.
- **Gaps of a few percent are noise.** FTLC and Clang are level, and so are GCC
  and Kova.
- **This is one small, synthetic program.** It says nothing about ecosystem or
  maturity, where C++ and Rust are far ahead.

More kernels, latency, memory use and the full analysis are in
[tradebench/RESULTS.md](tradebench/RESULTS.md).

## The languages

| | Version | What it is |
|---|---|---|
| [Silk](https://github.com/silk-lang/silk) | 0.1.0-dev.13447 | New language, alpha. Borrow checking, optional bounds checks |
| [Kova](https://github.com/kovalang-org/kova) | 0.4.0 | New language, early beta. Single-owner memory model |
| Blood | 0.0.28 | New language, pre-alpha. Ownership, effects and contracts |
| C++ with FTLC | 0.5.10 | New, experimental C++ compiler |
| C++ with GCC and Clang | GCC 16.2, Clang 23.1 | Mature baselines |
| Rust | 1.101.0 | Mature baseline, standard library only |

These are the versions behind the results above. `wbolt` was measured earlier with
older ones, listed in [its README](wbolt/README.md).

## What's in the repo

| Folder | What it measures |
|---|---|
| [`tradebench/`](tradebench/) | Trading and settlement kernels. The results above are its `atomic` benchmark |
| [`wbolt/`](wbolt/) | A small command-line tool that lists git worktrees: build time, startup, binary size and speed |
| `tools/` | Helper that reads a program's peak memory |
| `assets/` | Images used in this README |

## Run it

You need Linux on x86-64, Python 3.10 or later, and at least one of the
compilers. Anything not on your `PATH` is skipped.

```sh
cd tradebench
./build.sh                      # build with every compiler found
python3 run_suite.py --check    # check outputs against the references
python3 run_suite.py            # check, then time everything
```

See [tradebench/README.md](tradebench/README.md) for the details and
[wbolt/README.md](wbolt/README.md) for the other benchmark.

## Licence

[MIT](LICENSE)
