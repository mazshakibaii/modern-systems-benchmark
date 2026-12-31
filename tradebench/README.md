# tradebench

Small trading and settlement programs, written in C++, Rust, Silk, Kova and
Blood. Each is deterministic, single-threaded and does no I/O while it runs, so
the timings compare compute speed and nothing else.

- [RESULTS.md](RESULTS.md): the numbers and what they mean
- [METHODOLOGY.md](METHODOLOGY.md): how it is measured, and its limits

## The benchmarks

| Command | What it does | Default size | Spec |
|---|---|---:|---|
| `atomic` | Trading venue where every trade settles as it happens | 1M messages | [atomic](specs/atomic.md) |
| `match` | Limit order book matching | 5M orders | [baseline](specs/baseline.md) |
| `settle` | Batched ledger netting | 5M transfers | [baseline](specs/baseline.md) |
| `exchange` | Order lifecycle on 8 symbols, with risk checks | 1M messages | [exchange](specs/exchange.md) |
| `latency` | Per-order timing of `match` | 1M orders | [exchange](specs/exchange.md) |
| `parse` | Decoding and validating 24-byte binary messages | 1M messages | [exchange](specs/exchange.md) |
| `settle2` | Ledger with fees, duplicates and insufficient funds | 5M transfers | [exchange](specs/exchange.md) |

**`atomic` is the one to compare languages with.** Its spec fixes the algorithm
and memory layout for everyone. The other six only fix the output, so each
language is free to use whatever data structure it likes.

## Build and run

```sh
./build.sh                      # every compiler on PATH; others are skipped
./build.sh gcc rust             # or just some of them
python3 run_suite.py --check    # check outputs only
python3 run_suite.py            # check, then time; writes results/local.json
python3 summarize.py            # print the RESULTS.md tables from the raw data
```

The compilers are `g++`, `clang++`, `ftlc`, `cargo`, `silk`, `kova` and `blood`.

Each binary has the same command line, with an optional size:

```sh
rust/bin/tradebench-rust-atomic atomic 1000
```

To repeat the published `atomic` run on [Modal](https://modal.com):

```sh
export GCC=g++-16 GCC_PORTABLE=1   # only if your GCC is newer than Ubuntu 22.04
./build.sh && ./build.sh memory-setup
modal run run_atomic_modal.py   # overwrites results/atomic.json
```

## Files

| Path | Contents |
|---|---|
| `specs/` | Exact algorithm and output format for each command |
| `reference/` | Slow Python versions, and the expected outputs |
| `results/atomic.json` | Raw timings for `atomic` |
| `results/suite.json` | Medians for the other six, plus a short `atomic` run |
| `cpp/`, `rust/`, `silk/`, `kova/`, `blood/` | The implementations |

| Language | Six-kernel suite | Suite, safe build | `atomic` | `atomic`, safe build |
|---|---|---|---|---|
| C++ | `cpp/tradebench.cpp` | none | `cpp/tradebench_atomic.cpp` | none |
| Rust | `rust/src/main.rs` | `rust/src/main_safe.rs` | none | `rust/src/main_atomic.rs` |
| Silk | `silk/src/main.silk` | `silk/src/main_safe.silk` | `silk/src/main_atomic.silk` | `silk/src/main_atomic_safe.silk` |
| Kova | `kova/src/` | `kova/safe/` | `kova/atomic/` | `kova/atomic_safe/` |
| Blood | none | `blood/main.blood` | none | `blood/atomic/` |

C++ has no safe build because the language has no enforced memory-safe mode.
Blood's code, and Rust's `atomic`, were only written in safe form.
