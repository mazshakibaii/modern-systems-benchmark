# How tradebench is measured

## Correctness first

Nothing is timed until its output matches. Each command prints totals and a
checksum, and these must equal the output of an independent Python version in
[`reference/`](reference/) at small sizes, and the stored expected output at full
size. For `atomic`, the checksums cover every event, the final ledger and the
orders still in the book. All builds in the published results match.

## What is timed

The time is wall-clock for the whole process, from launch to exit, with output
sent to `/dev/null`. That includes process startup and memory allocation. The
exception is `latency`, which reads a clock around each order inside the program.

| | `atomic` | The other six |
|---|---|---|
| Raw data | [`results/atomic.json`](results/atomic.json) | [`results/suite.json`](results/suite.json) |
| Where | 3 Modal containers | 1 Modal container |
| Timed runs | 31 per container, 93 in total | 7 to 15, depending on the command |
| Order | Shuffled every round | One build at a time |
| Pinned to one CPU | Yes, confirmed | Yes, confirmed |

All containers ran Ubuntu 22.04 with 4 virtual CPUs under Modal's gVisor sandbox,
which can add overhead that bare metal would not have. Published figures are
medians. For `atomic`, that is the median of all 93 runs together.

Versions: GCC 16.2.0, Clang 23.1.8, FTLC 0.5.10, Rust 1.101.0, Silk
0.1.0-dev.13447, Kova 0.4.0 and Blood 0.0.28. GCC 16 came from Homebrew, so its
builds link libstdc++ statically to run on Ubuntu 22.04.

The suite ran in Modal through a small wrapper that is not in this repo. Its
timing and checks are the same as `run_suite.py --pin 0`.

## Safe and unsafe builds

A **safe** build has no `unsafe` code or raw pointers, and keeps bounds checks on.

| Language | Safe build | Unsafe build |
|---|---|---|
| Rust | `#![forbid(unsafe_code)]` | Unchecked indexing in hot loops (six-kernel suite only) |
| Silk | No `unsafe`, compiled with `-fbounds-checks` | Raw pointer arrays, no bounds checks |
| Kova | Default checks, no raw pointers | `[release] checks = false` |
| Blood | Bounds checks and contracts | None |
| C++ | None | All builds |

Safe here means memory safety. Integer overflow is a separate matter: the specs
call for wrapping arithmetic, so most builds use explicit wrapping operations and
overflow checks play little part.

## Known limits

- **Only `atomic` compares like with like.** The other six fix the output but not
  the data structure. The clearest case is `match`: Silk keeps each price level in
  contiguous chunks and finds the next price with a bitset, while C++ follows a
  linked list and scans level by level. Silk's 3× lead there is mostly that choice.
- **Small gaps are noise.** Between the three `atomic` containers, the median for
  a single build moved by 7% to 17%. All builds tend to move together, so the order
  is steadier than the times, but treat gaps of a few percent as ties.
- **The suite is noisier than `atomic`.** It ran in one container, one build at a
  time. The same Blood program was timed twice, as `blood` and `blood-safe`, and
  differed by up to 13%. Treat suite gaps under about 15% as ties.
- **Don't compare times between runs.** An earlier run with older compilers was 3%
  to 7% slower on `atomic`. Clang was the same version in both and still moved by
  5%, so that is mostly the machine, not the compilers.
- **The programs are synthetic.** There is no network, disk, concurrency, crash
  recovery or real market data. A real venue does far more work per order.
- **These are not exchange latencies.** Dividing the runtime by the number of
  messages gives an average compute cost per message. It can't be compared with
  the order-to-acknowledgement times that exchanges publish.
