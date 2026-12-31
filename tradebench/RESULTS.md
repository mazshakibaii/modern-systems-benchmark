# tradebench results

Lower times are better. All tables come from the raw data in [`results/`](results/)
and can be reprinted with `python3 summarize.py`. See
[METHODOLOGY.md](METHODOLOGY.md) for how it was measured.

## `atomic`: the like-for-like comparison

Every language uses the same algorithm and memory layout, so this is the fairest
view of the languages and compilers. Each run processes 1 million order messages
and settles 582,198 trades.

| Build | Median | Messages/s | vs. fastest | Per fill | Container medians |
|---|---:|---:|---:|---:|---:|
| Silk | 32.56 ms | 30.7M | 1.00× | 55.9 ns | 32.6 / 31.8 / 34.4 |
| Silk (safe) | 34.88 ms | 28.7M | 1.07× | 59.9 ns | 33.8 / 34.5 / 37.1 |
| C++ FTLC | 36.52 ms | 27.4M | 1.12× | 62.7 ns | 36.5 / 35.7 / 38.6 |
| C++ Clang | 37.50 ms | 26.7M | 1.15× | 64.4 ns | 36.9 / 36.1 / 40.5 |
| C++ GCC | 40.88 ms | 24.5M | 1.26× | 70.2 ns | 39.7 / 39.1 / 43.8 |
| Kova | 41.36 ms | 24.2M | 1.27× | 71.0 ns | 41.0 / 40.6 / 43.3 |
| Kova (safe) | 42.75 ms | 23.4M | 1.31× | 73.4 ns | 42.5 / 41.6 / 44.5 |
| Rust (safe) | 45.34 ms | 22.1M | 1.39× | 77.9 ns | 44.3 / 44.0 / 50.1 |
| Blood (safe) | 54.80 ms | 18.2M | 1.68× | 94.1 ns | 54.2 / 51.3 / 60.2 |

"Per fill" is the runtime divided by the number of trades. It is an average, not
a latency.

- **Silk leads in both modes.** Safe Silk is 7% slower than unchecked Silk and
  still slightly ahead of the best C++ build.
- **FTLC and Clang are close to level**, 12 to 15% behind Silk.
- **Kova is level with GCC.** Turning its checks on costs 3%.
- **Rust is 6% behind safe Kova** and 24% behind C++ with FTLC.
- **Blood is slowest**, 68% behind Silk.

### Does memory setup explain Rust's gap to C++?

No. The C++ version asks Linux for huge memory pages, and the Rust version does
not. Rust also fills two arrays with -1 up front, which C++ skips. To see if that
mattered, the C++ was also built to match Rust on both. Rust took 44.3 / 44.0 /
50.1 ms in the same three containers.

| Container medians | C++ as published | C++ with Rust's memory setup |
|---|---:|---:|
| C++ GCC | 39.7 / 39.1 / 43.8 ms | 40.4 / 39.2 / 43.6 ms |
| C++ Clang | 36.9 / 36.1 / 40.5 ms | 37.4 / 36.6 / 40.2 ms |
| C++ FTLC | 36.5 / 35.7 / 38.6 ms | 36.8 / 35.4 / 40.7 ms |

The changes go both ways and are within noise. This was tested only under Modal's
gVisor sandbox, where huge pages may behave differently from bare metal.

### Do the winners hold up?

Yes. Silk won both modes in this run, in an earlier three-container run with older
compilers, and in the short `atomic` run in `results/suite.json`. Closely matched
pairs, such as GCC and Kova, do swap places from run to run.

## The six-kernel suite

These six fix the output but let each language choose its data structures. They
show what a tuned program in each language can do, **not** how the languages
compare on equal terms.

### Optimised builds

| Median ms | match | settle | exchange | latency | parse | settle2 |
|---|---:|---:|---:|---:|---:|---:|
| C++ GCC | 185.6 | 13.4 | 36.4 | 117.8 | 45.6 | **32.9** |
| C++ Clang | 197.6 | 15.1 | 35.0 | 122.4 | 41.0 | 39.7 |
| C++ FTLC | 174.8 | **12.2** | 33.0 | 111.6 | 37.8 | 38.3 |
| Rust | 342.7 | 15.2 | 36.5 | 113.4 | 39.6 | 65.1 |
| Silk | **60.2** | 13.4 | **23.3** | **88.4** | **30.6** | 47.0 |
| Kova | 250.2 | 13.6 | 36.4 | 122.9 | 50.1 | 33.2 |
| Blood | 286.7 | 15.3 | 36.1 | 162.5 | 33.2 | 56.6 |

Median ms. **Bold** is the fastest in each column. No language wins everything:

- **Silk** leads four of the six. Its 3× lead in `match` comes mostly from a
  better order book layout, not from the language.
- **C++** leads the two settlement kernels: FTLC on `settle`, GCC on `settle2`,
  with Kova level with GCC.
- **Blood** is level with Silk on `parse`, within the noise of this suite.

### Safe builds

| Median ms | match | settle | exchange | latency | parse | settle2 |
|---|---:|---:|---:|---:|---:|---:|
| Rust (safe) | 326.8 | 14.8 | 32.7 | 117.4 | 38.5 | 60.4 |
| Silk (safe) | **64.5** | **12.6** | **26.6** | **91.7** | 44.1 | 45.6 |
| Kova (safe) | 220.3 | 13.3 | 35.7 | 130.9 | 58.2 | **35.2** |
| Blood | 286.7 | 15.3 | 36.1 | 162.5 | **33.2** | 56.6 |

Blood appears in both tables because it only has a safe build. Most safe builds are
within noise of their optimised versions, and a few even came out faster. The one
clear cost is `parse`, which takes 44% longer for Silk.

### Per-order latency

Time to handle one order inside `match`, in nanoseconds. It includes reading the
clock, which is a large part of the 30 to 40 ns medians.

| Build | p50 | p99 | p99.9 | p99.99 |
|---|---:|---:|---:|---:|
| C++ GCC | 40 | 261 | 1,163 | 4,689 |
| C++ Clang | 31 | 311 | 2,164 | 8,777 |
| C++ FTLC | 40 | 241 | 521 | 4,158 |
| Rust | 40 | 390 | 3,216 | 20,990 |
| Silk | 40 | 71 | 111 | 3,767 |
| Kova | 40 | 381 | 2,434 | 4,248 |
| Blood | 40 | 401 | 3,076 | 13,476 |
| Rust (safe) | 40 | 310 | 3,337 | 20,971 |
| Silk (safe) | 40 | 71 | 2,274 | 3,838 |
| Kova (safe) | 40 | 340 | 2,495 | 5,040 |

Silk has by far the lowest p99, again helped by its order book layout. Beyond that
the figures are unstable and depend heavily on the sandbox and scheduler.

### Memory and binary size

| Build | match | exchange | settle2 | Binary |
|---|---:|---:|---:|---:|
| C++ GCC | 22.4 | 14.8 | 8.1 | 345 |
| C++ Clang | 24.6 | 17.0 | 10.4 | 42 |
| C++ FTLC | 19.4 | 11.8 | 5.2 | 47 |
| Rust | 51.9 | 14.5 | 7.8 | 326 |
| Silk | 12.9 | 16.3 | 6.3 | 73 |
| Kova | 26.3 | 14.4 | 6.4 | 217 |
| Blood | 22.0 | 18.9 | 7.7 | 297 |
| Rust (safe) | 52.0 | 14.4 | 7.8 | 328 |
| Silk (safe) | 41.3 | 16.2 | 6.3 | 83 |
| Kova (safe) | 22.4 | 14.5 | 6.5 | 225 |

Memory is the peak in MB for three of the kernels. Binary size is in KB. Kova's
binaries are fully static, and GCC's include a static copy of libstdc++.

## Which would you use for a real trading system?

Speed is only part of it. For a system that has to be correct, audited and
maintained for years, this is the order we would pick them in:

1. **Rust.** Memory-safe by default, mature tooling and a deep library ecosystem,
   including `i128` for large money values. It gives up some speed for that.
2. **C++ with GCC or Clang.** Fast, with the most mature low-latency ecosystem,
   but memory bugs in a ledger are a real risk. FTLC is quick to compile and
   close to Clang here, but too new for production.
3. **Silk.** The fastest, and its safe mode costs little. It is still alpha, so
   not something to trust a ledger to yet.
4. **Kova.** Good speed, small static binaries and helpful error messages. It is
   early beta, has no `i128`, and has few libraries.
5. **Blood.** Interesting ownership and effects model, but pre-alpha and slowest
   on the like-for-like test.
