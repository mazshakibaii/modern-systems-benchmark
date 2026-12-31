# `exchange`, `latency`, `parse` and `settle2`

> The output is what must match. Implementations may use different data
> structures from each other.

This extends [`baseline.md`](baseline.md) (`match` and `settle`) with four commands
that model more of an exchange / settlement stack:

```
tradebench exchange [N]   # default N = 1_000_000
tradebench latency  [N]   # default N = 1_000_000
tradebench parse    [N]   # default N = 1_000_000
tradebench settle2  [N]   # default N = 5_000_000
```

All arithmetic is fixed-width integer; all `*%`/hash math wraps modulo 2^64.
`P = 1099511628211`, `H0 = 14695981039346656037`,
`mix(h, x) = (h ^ x) *% P`. Output lines must match [`expected_exchange.json`](../reference/expected_exchange.json) at
N=1000/100000; `latency` must match the `match` checksum for the same N.
[`reference/exchange.py`](../reference/exchange.py) is the Python reference for small N.

## `exchange [N]`

Models a multi-symbol order lifecycle with pre-trade risk checks, limit /
market / IOC orders, cancel / replace, self-trade prevention, exposure tracking,
and market-data best-bid/ask checksum update after every message.

### Constants and generation

```
SYMBOLS = 8, LEVELS = 256, ACCOUNTS = 256
MAX_QTY = 1000
MAX_ORDER_NOTIONAL = 100_000_000
ACCOUNT_LIMIT = 1_000_000_000
price_of(sym, level) = 100000 + sym * 10000 + level
```

For message `i` in `0..N-1` (all generation in wrapping u64):

```
h0 = i * 2654435761 + 1013904223
kind = (h0 >> 16) % 100
sym = ((i * 2246822519 + 37) >> 16) % 8
side = i & 1                 // 0 buy, 1 sell
qty = 1 + (h0 % MAX_QTY)     // 1..1000
level = ((i * 1103515245 + 12345) >> 16) % LEVELS
acct = ((i * 3266489917 + 17) >> 16) % ACCOUNTS
target = (i > 0) ? (((i * 1664525 + 1013904223) >> 16) % i) : -1
```

`kind` mapping:
- `0..54`: NEW_LIMIT (uses `sym, side, qty, level, acct`)
- `55..64`: MARKET (uses `sym, side, qty, acct`; price ignored; IOC)
- `65..79`: CANCEL (uses `target`)
- `80..89`: REPLACE (uses `target`, plus new `level, qty`; symbol/side/account
  stay those of the target order)
- `90..94`: IOC_LIMIT (uses `sym, side, qty, level, acct`)
- `95..99`: INVALID_NEW (always reject with reason 1)

Book storage: per symbol per level FIFO doubly linked list of resting orders.
Per-order arrays (`N`): `osym, oside, oacct, olevel, oqty, oprev, onext, active`.
Level arrays (`SYMBOLS * LEVELS`): `bid_head, bid_tail, ask_head, ask_tail = -1`.
`best_bid[sym] = -1`, `best_ask[sym] = LEVELS`.
`open_notional[ACCOUNTS] = 0` (resting exposure only), i64/u64 sufficient.

### Operations

**Matching** `match_order(id, sym, side, acct, limit_level, qty)` loops while
`qty > 0`:
- buy: best ask `lvl = best_ask[sym]`; stop if `lvl >= LEVELS || lvl > limit_level`.
  Sell: best bid `lvl = best_bid[sym]`; stop if `lvl < 0 || lvl < limit_level`.
  (Market orders use `limit_level = LEVELS` for buys, `-1` for sells.)
- `k = head[sym, lvl]` (resting order).
- **STP:** if `oacct[k] == acct`, remove `k` from book/active, release
  `open_notional[oacct[k]] -= remaining_qty * price_of(sym,lvl)`, clear
  `oqty[k]=0`, `stp += 1`, `h = mix(h,7); h = mix(h,k); h = mix(h,rem_qty)`,
  continue.
- Else `fill = min(qty, oqty[k])`, `tp = price_of(sym,lvl)`,
  `fills += 1; volume += fill; notional += fill*tp`,
  `h = mix(h,8); mix(h,k); mix(h,tp); mix(h,fill)`,
  `qty -= fill`, `oqty[k] -= fill`,
  `open_notional[oacct[k]] -= fill * tp`; if `oqty[k]==0` remove `k` from
  book/active and clear `oqty[k]=0`.
- Return residual `qty`.

Removing a resting order unlinks it from its level, sets `active=0`, and if it
was head and the level became empty advances `best_bid[sym]` downward /
`best_ask[sym]` upward to the next non-empty level (or -1 / LEVELS).
Resting an order at `(sym, side, level)` appends at tail, sets metadata and
`active=1`, updates best bid/ask, and adds
`open_notional[acct] += qty * price_of(sym, level)`.

**Reject reasons:** `1` invalid fields / INVALID_NEW; `2` cancel target
missing/inactive; `3` replace target missing/inactive; `4` replace risk/terms
invalid; `5` new/IOC risk limit exceeded. A reject does:
`rejected += 1; h = mix(h,1); h = mix(h,reason)`.

**Message processing and hash sequence:**

- **NEW_LIMIT:** validate `1<=qty<=1000`, `level<256`, `acct<256` else reject(1);
  `price = price_of(sym,level)`; if `qty*price > MAX_ORDER_NOTIONAL` or
  `open_notional[acct] + qty*price > ACCOUNT_LIMIT` reject(5). Otherwise:
  `accepted += 1; h=mix(h,2); mix(h,i); mix(h,price); mix(h,qty); mix(h,acct); mix(h,sym*2+side)`.
  `rem = match_order(i,sym,side,acct,level,qty)`; if `rem>0` rest order `i` with
  `rem` (which adds exposure). Note full order notional is checked before
  matching, but only resting residual is added to exposure.
- **MARKET:** `accepted += 1; h=mix(h,3); mix(h,i); mix(h,qty); mix(h,sym*2+side)`;
  `rem = match_order(i,sym,side,acct,(side==0?LEVELS:-1),qty)`;
  if `rem>0`: `h=mix(h,9); mix(h,i); mix(h,rem)` (residual cancelled, no rest).
- **IOC_LIMIT:** `price=price_of(sym,level)`; if `qty*price > MAX_ORDER_NOTIONAL`
  or `open_notional[acct]+qty*price > ACCOUNT_LIMIT` reject(5); else
  `accepted += 1; h=mix(h,4); mix(h,i); mix(h,price); mix(h,qty); mix(h,acct); mix(h,sym*2+side)`;
  `rem = match_order(i,sym,side,acct,level,qty)`; if `rem>0` mix residual cancel
  `9, i, rem`; no rest.
- **CANCEL:** if `target<0 || !active[target]` reject(2); else capture
  `old_qty=oqty[target]`, `old_price=price_of(osym[target],olevel[target])`,
  `old_acct=oacct[target]`; remove target; clear `oqty[target]=0`;
  `open_notional[old_acct] -= old_qty*old_price`; `cancelled += 1;
  h=mix(h,6); mix(h,target); mix(h,old_qty); mix(h,old_price)`.
- **REPLACE:** if `target<0 || !active[target]` reject(3); else keep target's
  `sym, side, acct`; old qty/price; `new_price=price_of(sym,level)`;
  `base_open = open_notional[acct] - old_qty*old_price`; if
  `qty*new_price > MAX_ORDER_NOTIONAL` or
  `base_open + qty*new_price > ACCOUNT_LIMIT` reject(4) and leave old order
  untouched. Else remove old, clear `oqty[target]=0`, set
  `open_notional[acct]=base_open`, `replaced += 1;
  h=mix(h,5); mix(h,target); mix(h,new_price); mix(h,qty)`;
  `rem = match_order(target,sym,side,acct,level,qty)`; if `rem>0` rest the same
  `target` id with `rem` (new priority at tail; may cross).
- **INVALID_NEW:** reject(1).

**Market data** after every message `i` (even rejected), using the generated
`sym` of message `i`:

```
md = mix(md, sym + 1)
md = mix(md, best_bid[sym] + 1)   // -1 becomes 0
md = mix(md, best_ask[sym])       // LEVELS stays 256
```

(`md` starts at `H0`.) Output exactly:

```
exchange {N} accepted={accepted} rejected={rejected} fills={fills} cancelled={cancelled} replaced={replaced} stp={stp} volume={volume} notional={notional} md={md} checksum={h}
```

## `latency [N]`

Runs the **exact `match` algorithm from `baseline.md`** for `N` orders (default
`N = 1_000_000`), but wraps each order's processing (generation + matching +
resting) in monotonic clock calls and stores the elapsed nanoseconds per order
in a `u64[N]` sample array. Then sort the samples ascending and compute
nearest-rank percentiles at indices:

```
i50   = (N * 50   + 99)   / 100   - 1
i99   = (N * 99   + 99)   / 100   - 1
i999  = (N * 999  + 999)  / 1000  - 1
i9999 = (N * 9999 + 9999) / 10000 - 1
```

Output exactly:

```
latency {N} p50_ns={sample[i50]} p99_ns={sample[i99]} p999_ns={sample[i999]} p9999_ns={sample[i9999]} checksum={match_checksum_for_N}
```

Percentile values are machine/language dependent; the harness validates the
`checksum` equals `match N` and collects percentile info separately. Timer
call overhead is included (a few tens of ns per sample on this machine) and
must be noted when comparing to production exchange latency numbers.

## `parse [N]`

Gateway binary-protocol encode + strict decode/validation kernel. Pre-generate
a `N * 24` byte buffer as little-endian messages (fixed 24 bytes):

```
byte 0: type (1=new, 2=cancel); generated 2 if i%5==0 else 1; set 0 if i%13==12
byte 1: side (i & 1)
byte 2: sym = (((i*2654435761) wrapping) >> 16) % 8
byte 3: reserved 0
bytes 4..7: order_id = i as u32 LE
bytes 8..11: price = 100000 + sym*10000 + (((i*1103515245 wrapping)>>16)%256)
             set 0 if i%19==18
bytes 12..15: qty = 1 + (((i*3266489917 wrapping)>>16)%1000)
             set 0 if i%17==16
bytes 16..19: account = (((i*2246822519 wrapping)>>16)%256) as u32 LE
bytes 20..23: FNV-1a 32-bit checksum of bytes 0..19:
  c = 2166136261; for k in 0..19: c = (c ^ b[k]) *% 16777619 (u32 wrapping);
  stored LE; if i%10==9 increment checksum by 1 (u32 wrapping) to corrupt it.
```

Parse all `N` messages, validate:
- stored checksum == recomputed FNV-1a32 over bytes 0..19,
- `type in {1,2}`, `side in {0,1}`, `sym < 8`, `account < 256`,
  `qty in 1..1000`, `price in 100000..170255`.
Rejected messages increment `rejected`. Accepted messages increment `accepted`,
`new` if type 1 else `cancel`, and update:

```
h = mix(h, type); mix(h, side); mix(h, sym); mix(h, account);
mix(h, order_id); mix(h, price); mix(h, qty)
```

Output exactly:

```
parse {N} accepted={accepted} rejected={rejected} new={new} cancel={cancel} checksum={h}
```

## `settle2 [N]`

Extended double-entry settlement with idempotency/dedup, fee pocket,
insufficient-funds validation, batching, netting and reconciliation checksum.

```
ACCOUNTS = 4096 (user accounts 0..4094, fee account 4095)
BATCH = 65536
INITIAL_BALANCE = 1_000_000 (i64)
seen[N]: u8 initialized 0
balances[4096] = INITIAL_BALANCE; pending[4096] = 0
accepted = rejected = duplicates = insufficient = self = 0
postings = netted = 0
```

For `i` in `0..N-1`:
1. `txn_id = (i > 0 && i % 23 == 22) ? i - 1 : i`.
   If `seen[txn_id] != 0`: `duplicates += 1; rejected += 1`; skip to step 6.
   Else set `seen[txn_id] = 1` and continue to step 2.
2. Generate (wrapping u64):
   `buyer = ((i*2654435761+17)>>16) % 4095`,
   `seller = ((i*2246822519+37)>>16) % 4095`,
   `amount = 1 + ((i*1103515245+12345)>>16) % 1_000_000`.
3. If `buyer == seller`: `self += 1; rejected += 1`; skip to step 6.
4. `fee = amount / 1000` (integer floor), `total = amount + fee`.
   `available = balances[buyer] + pending[buyer]` (i64). If `available < total`:
   `insufficient += 1; rejected += 1`; skip to step 6.
5. Otherwise `pending[buyer] -= total; pending[seller] += amount; pending[4095] += fee; accepted += 1`.
6. Always execute after step 1–5 for every `i`: at the end of every batch of
   65536 (and at the final transaction), regardless of whether that message
   was accepted, dropped as a duplicate, or rejected:
   for `a in 0..4095`: if `pending[a] != 0`:
   `balances[a] += pending[a]`; if `pending[a] > 0`: `netted += pending[a]`;
   `postings += 1`; `pending[a] = 0`.

After all transactions: `h = H0`; for `a in 0..4095`:
`h = mix(h, balances[a] as u64)`. Output exactly:

```
settle2 {N} accepted={accepted} rejected={rejected} duplicates={duplicates} insufficient={insufficient} self={self} postings={postings} netted={netted} checksum={h}
```

Accepted + rejected = N, and rejected = duplicates + insufficient + self.
