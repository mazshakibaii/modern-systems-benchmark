# `match` and `settle`

> The output is what must match. Implementations may store the book differently
> from the layout described here, and several do.

A small, deterministic, self-contained benchmark for comparing language/toolchain
implementations of two finance-engine kernels:

1. `match` — a price-time-priority limit order book matching engine.
2. `settle` — a batched double-entry ledger netting/settlement engine.

All arithmetic is fixed-width integer (no floating point). Every language must
produce the **exact same output** for the same `N`. All 64-bit hashing
arithmetic wraps modulo 2^64.

## CLI

```
tradebench match [N]      # default N = 5_000_000
tradebench settle [N]     # default N = 5_000_000
```

Only stdout matters; no progress/debug output. Exit code 0 on success.

## `match` algorithm

Constants:

- `LEVELS = 1024`
- `BASE_PRICE = 10000`
- `P = 1099511628211` (64-bit multiplier)
- `H0 = 14695981039346656037` (FNV-1a offset)
- all generation products/sums use **unsigned 64-bit wrapping** arithmetic.

Storage (per order index `i` in `0..N-1`):

- `qty[i]: u32` — residual quantity while resting
- `next[i]: i32` — next order index in the same price level FIFO (`-1` end)
- per level arrays of `i64`/`i32`: `bid_head[1024]`, `bid_tail[1024]`,
  `ask_head[1024]`, `ask_tail[1024]`, all initialized to `-1`
- `best_bid = -1`, `best_ask = 1024`
- `trades: u64 = 0`, `volume: u64 = 0`, `notional: u64 = 0`, `h: u64 = H0`

For each order `i` from 0 to N-1:

```
qty_i   = 1 + ((i * 1103515245 + 12345) >> 16) % 100
level   = ((i * 2654435761 + 1013904223) >> 16) % 1024
side    = i & 1          // 0 = buy, 1 = sell
price   = BASE_PRICE + level
```

(All of the above are computed in wrapping u64, then truncated to the target
width where needed.)

For **buy** (`side == 0`), while `qty_i > 0 && best_ask < 1024 && best_ask <= level`:

```
j = ask_head[best_ask]
fill = min(qty_i, qty[j])
trade_price = BASE_PRICE + best_ask
trades += 1
volume += fill
notional += fill * trade_price          // u64, no overflow at benchmark sizes
h = (h ^ trade_price) *% P               // *% = wrap to u64
h = (h ^ fill) *% P
qty_i -= fill
qty[j] -= fill
if qty[j] == 0:
    ask_head[best_ask] = next[j]
    if ask_head[best_ask] == -1:
        ask_tail[best_ask] = -1
        while best_ask < 1024 && ask_head[best_ask] == -1:
            best_ask += 1
```

After matching, if `qty_i > 0`: append order `i` at the tail of `bid[level]`
(link previous tail via `next[prev] = i`, set `next[i] = -1`, set `qty[i] = qty_i`,
preserve FIFO), updating head/tail and `best_bid = max(best_bid, level)`.

For **sell** (`side == 1`), symmetric while
`qty_i > 0 && best_bid >= 0 && best_bid >= level`:

```
j = bid_head[best_bid]
fill = min(qty_i, qty[j])
trade_price = BASE_PRICE + best_bid
trades += 1
volume += fill
notional += fill * trade_price
h = (h ^ trade_price) *% P
h = (h ^ fill) *% P
qty_i -= fill
qty[j] -= fill
if qty[j] == 0:
    bid_head[best_bid] = next[j]
    if bid_head[best_bid] == -1:
        bid_tail[best_bid] = -1
        while best_bid >= 0 && bid_head[best_bid] == -1:
            best_bid -= 1
```

After matching, if `qty_i > 0`: append order `i` at tail of `ask[level]`,
update `best_ask = min(best_ask, level)`.

After all orders, fold the resting book into the checksum:

```
for level in 0..1023:
  j = bid_head[level]
  while j != -1:
    h = (h ^ 1) *% P
    h = (h ^ level) *% P
    h = (h ^ (j as u64)) *% P
    h = (h ^ (qty[j] as u64)) *% P
    j = next[j]
for level in 0..1023:
  j = ask_head[level]
  while j != -1:
    h = (h ^ 2) *% P
    h = (h ^ level) *% P
    h = (h ^ (j as u64)) *% P
    h = (h ^ (qty[j] as u64)) *% P
    j = next[j]
```

Output exactly:

```
match {N} trades={trades} volume={volume} notional={notional} checksum={h}
```

## `settle` algorithm

Constants:

- `ACCOUNTS = 4096`
- `BATCH = 65536`
- `INITIAL_BALANCE = 1_000_000_000_000` (i64)
- `P = 1099511628211`, `H0 = 14695981039346656037`

State: `balances[4096]: i64 = INITIAL_BALANCE`, `pending[4096]: i64 = 0`,
`settled_postings: u64 = 0`, `netted_volume: u64 = 0`.

Process transactions `i` in `0..N-1` in batches of `BATCH`; settle after each batch:

Per transaction (generation in wrapping u64, then use as unsigned value):

```
buyer  = ((i * 2654435761 + 17) >> 16) % 4096
seller = ((i * 2246822519 + 37) >> 16) % 4096
if buyer == seller: seller = (seller + 1) % 4096
amount = 1 + ((i * 1103515245 + 12345) >> 16) % 1000000
pending[buyer]  -= (i64)amount
pending[seller] += (i64)amount
```

After each batch (including a partial final batch), settle:

```
for a in 0..4095:
  if pending[a] != 0:
    balances[a] += pending[a]
    if pending[a] > 0:
      netted_volume += (u64)pending[a]
    settled_postings += 1
    pending[a] = 0
```

After all batches, compute:

```
h = H0
for a in 0..4095:
  h = (h ^ (balances[a] as u64)) *% P
```

Output exactly:

```
settle {N} postings={settled_postings} netted={netted_volume} checksum={h}
```

`balances` fit in i64 for N up to tens of millions; `pending` per batch fits i64.

## Validation values

Use `N` small (e.g. 1000, 100000) to compare against the reference outputs; the
harness records reference outputs and requires all implementations to match on
every tested N. `tradebench match 1000`, `settle 1000`, `match 5000000`,
`settle 5000000` outputs are checked.
