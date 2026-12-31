# `atomic`: trading and settlement venue

This is the **fair canonical benchmark**: every language implements the same
algorithm, memory layout, work sequence, and safety invariants. The goal is to
compare language/toolchain efficiency rather than data-structure choices. It
also models an atomic trading-and-settlement venue: every message either leaves
both the order book and the double-entry ledger unchanged (reject/STP/cancel/
invalid), or applies order-book changes and delivery-versus-payment settlement
together with pre-trade holds. There is no window where a trade exists without
its cash/position settlement.

CLI:

```text
tradebench atomic [N]    # default N = 1_000_000
```

All arithmetic is fixed-width wrapping modulo 2^64 where stated.
`P = 1099511628211`, `H0 = 14695981039346656037`,
`mix(h, x) = (h ^ x) *% P`.

## Canonical data layout (mandatory)

Implementations MUST use these arrays (same element widths and semantics; no
maps/nested containers/per-message allocation):

```
SYMBOLS = 8, LEVELS = 256, USERS = 255, ACCOUNTS = 256, FEE = 255
MAX_QTY = 1000, FEE_DIV = 1000, TOTAL_LEVELS = SYMBOLS * LEVELS = 2048
INITIAL_CASH = 1_000_000_000 (i64), INITIAL_POS = 1_000_000 (i64)
price_of(sym, level) = 100000 + sym * 10000 + level
```

Per-message order arrays of length N (order id = message index `i`, except
replace reuses target id):

```
ometa[N]   u32
oqty[N]    u32
ohold[N]   u64
oprev[N]   i32
onext[N]   i32
oactive[N] u8
```

`ometa` packing (exact):

```
ometa = sym | (side << 3) | (level << 4) | (acct << 12)
sym    = meta & 7
side   = (meta >> 3) & 1       // 0 buy, 1 sell
level  = (meta >> 4) & 255
acct   = meta >> 12
```

Book arrays, all initialized: head/tail = `-1`, bitsets = `0`,
`best_bid[8] = -1`, `best_ask[8] = 256`:

```
bid_head[2048], bid_tail[2048], ask_head[2048], ask_tail[2048]  i32
bid_bits[32], ask_bits[32]  u64       // 4 words per symbol, 256 levels
best_bid[8], best_ask[8]    i32
```

Level `idx = sym * LEVELS + level`; bit word `base + (level >> 6)` with
`base = sym * 4`, bit `level & 63`.

Ledger arrays (index `acct * SYMBOLS + sym` for positions):

```
cash[256]      i64   // users 0..254 start INITIAL_CASH; FEE 255 starts 0
cash_hold[256] i64   // start 0
pos[2048]      i64   // users 0..254 start INITIAL_POS for every symbol; FEE 0
pos_hold[2048] i64   // start 0
```

Invariants that must hold at all times: all balances/holds >= 0;
`sum(cash)+sum(cash_hold) == USERS*INITIAL_CASH`;
`sum(pos)+sum(pos_hold) == USERS*SYMBOLS*INITIAL_POS`.

## Message generation (same as exchange)

For `i = 0..N-1`, wrapping u64:

```
h0 = i * 2654435761 + 1013904223
kind = (h0 >> 16) % 100
sym = ((i * 2246822519 + 37) >> 16) % 8
side = i & 1
qty = 1 + (h0 % 1000)
level = ((i * 1103515245 + 12345) >> 16) % 256
acct = ((i * 3266489917 + 17) >> 16) % 255
target = (i > 0) ? (((i * 1664525 + 1013904223) >> 16) % i) : -1
```

Kinds: `0..54` NEW_LIMIT, `55..64` MARKET, `65..79` CANCEL, `80..89`
REPLACE, `90..94` IOC_LIMIT, `95..99` INVALID_NEW.

## Book operations

**rest_order(j, sym, side, level, qty)**: append `j` to FIFO tail of that
side/level (doubly linked with `oprev`/`onext`), set `oqty[j]=qty`,
`oactive[j]=1`, set level bit, update `best_bid`/`best_ask` if better.

**remove_book(j)**: unlink from level using `oprev`/`onext`, update head/tail.
If level becomes empty clear level bit; if it was `best_bid[sym]` (bid) or
`best_ask[sym]` (ask), find the next set bit via the bitset:
- bid: highest set level < current; `-1` if none.
- ask: lowest set level > current; `LEVELS` if none.
Set `oactive[j]=0`.

**release_hold(j)**: decode `ometa[j]`, `acct`, `sym`, `side`, `q=oqty[j]`.
- buy: refund `ohold[j]` from `cash_hold[acct]` to `cash[acct]`; set `ohold[j]=0`.
- sell: add `q` to `pos[acct*8+sym]` and subtract from `pos_hold[...]`.
Set `oqty[j]=0`.

## Matching + atomic settlement

`match_order(in_id, sym, side, acct, limit_level, qty)` loops while `qty > 0`:
- buy: `lvl = best_ask[sym]`; stop if `lvl >= 256 || lvl > limit_level`;
  `k = ask_head[sym*256+lvl]`.
- sell: `lvl = best_bid[sym]`; stop if `lvl < 0 || lvl < limit_level`;
  `k = bid_head[sym*256+lvl]`.

Decode `k`'s `kside`, `kacct`.
- **STP:** if `kacct == acct`: `remk=oqty[k]`; `release_hold(k)`;
  `remove_book(k)`; `stp++`; `h=mix(h,7); mix(h,k); mix(h,remk)`; continue.
- **Fill:** `fill=min(qty, oqty[k])`; `tp=price_of(sym,lvl)`;
  `nt=fill*tp`; `fee=nt/1000`; `total=nt+fee`.
  Determine `buyer/seller`: buy incoming -> buyer=acct, seller=kacct; sell
  incoming -> buyer=kacct, seller=acct.
  - Decrement buyer's order hold: if incoming buy `ohold[in_id]-=total`;
    else (resting buy) `ohold[k]-=total`.
  - `cash_hold[buyer]-=total`; `cash[seller]+=nt`; `cash[FEE]+=fee`;
    `fees+=fee`.
  - `pos_hold[seller*8+sym]-=fill`; `pos[buyer*8+sym]+=fill`.
  - `fills+=1; volume+=fill; notional+=nt`.
  - `h=mix(h,8); mix(h,k); mix(h,tp); mix(h,fill); mix(h,nt); mix(h,fee);
     mix(h,buyer); mix(h,seller)`.
  - `qty-=fill; oqty[k]-=fill`.
  - If `oqty[k]==0`: if resting buy had leftover `ohold[k]`, refund it to
    `cash[kacct]`/`cash_hold[kacct]` and clear `ohold[k]`; `remove_book(k)`.
- After loop set `oqty[in_id]=qty`; return `qty`.

`reject(reason)`: `rejected++`; `h=mix(h,1); mix(h,reason)`.

## Pre-trade holds and message handling

All reservation/risk checks happen before any mutation. Buy reserve for a
limit price `price`:
`req = qty*price + (qty*price)/1000`.
Reserve: `cash[acct]-=req; cash_hold[acct]+=req; ohold[id]=req`.
Sell reserve: require `pos[acct*8+sym] >= qty`; then
`pos[...]-=qty; pos_hold[...]+=qty; ohold[id]=0`.

For NEW_LIMIT / MARKET / IOC_LIMIT / REPLACE failures, reject with reason 5
(insufficient cash/position risk) or 1/2/3/4 as below; leave old state
untouched.

**NEW_LIMIT (kind < 55)**: `price=price_of(sym,level)`.
- buy: if `cash[acct] < req` reject(5); else reserve.
- sell: if `pos[acct*8+sym] < qty` reject(5); else reserve.
Then accepted++, hash:
`h=mix(h,2); mix(h,i); mix(h,price); mix(h,qty); mix(h,acct);
 mix(h,sym*2+side)`.
Set `ometa[i]=encode(sym,side,level,acct); oqty[i]=qty`.
`rem=match_order(i,sym,side,acct,level,qty)`.
If `rem>0` rest order `i` at level with `rem`; else `release_hold(i)`.

**MARKET (55..64)**: buy uses `maxp=price_of(sym,255)` for reserve req;
sell reserves qty position. On failure reject(5). Then accepted++,
`h=mix(h,3); mix(h,i); mix(h,qty); mix(h,sym*2+side)`.
`rem=match_order(i,sym,side,acct,side==0?256:-1,qty)`.
If `rem>0`: `h=mix(h,9); mix(h,i); mix(h,rem)`. Then `release_hold(i)`.

**CANCEL (65..79)**: if `target<0 || !oactive[target]` reject(2); else
`oldq=oqty[target]`; `olp=price_of(target_sym,target_level)`;
`release_hold(target)`; `remove_book(target)`; `cancelled++`;
`h=mix(h,6); mix(h,target); mix(h,oldq); mix(h,olp)`.

**REPLACE (80..89)**: if `target<0 || !oactive[target]` reject(3); else
decode target `sym/side/acct`; `oldq=oqty[target]`; `oldhold=ohold[target]`
for buy; `newp=price_of(sym,level)`.
Buy feasibility: `req=qty*newp+(qty*newp)/1000`; require
`cash[acct]+oldhold >= req`; else reject(4). Sell feasibility: require
`pos[acct*8+sym]+oldq >= qty`; else reject(4).
On success: `release_hold(target)`; `remove_book(target)`; reserve new
(using `req` for buy or qty position for sell); set
`ometa[target]=encode(sym,side,level,acct); oqty[target]=qty`;
`replaced++`; `h=mix(h,5); mix(h,target); mix(h,newp); mix(h,qty)`.
`rem=match_order(target,sym,side,acct,level,qty)`;
if `rem>0` rest `target` at new level, else `release_hold(target)`.

**IOC_LIMIT (90..94)**: risk check/reserve like NEW_LIMIT using `price`.
Then accepted++, `h=mix(h,4); mix(h,i); mix(h,price); mix(h,qty);
mix(h,acct); mix(h,sym*2+side)`. `rem=match_order(...)`;
if `rem>0`: `h=mix(h,9); mix(h,i); mix(h,rem)`. Then `release_hold(i)`.

**INVALID_NEW (95..99)**: reject(1).

After every message `i` (even rejects), update market data with generated
`sym`:

```
md = mix(md, sym + 1)
md = mix(md, best_bid[sym] + 1)
md = mix(md, best_ask[sym])
```

## Final reconciliation hashes and output

`ledger = H0`; for `a=0..255`: mix `cash[a]`, `cash_hold[a]`; for
`s=0..7`: mix `pos[a*8+s]`, `pos_hold[a*8+s]`.

`book = H0`; for `j=0..N-1`: if `oactive[j]`: mix `j`, `ometa[j]`,
`oqty[j]`, `ohold[j]`.

Output exactly:

```text
atomic {N} accepted={accepted} rejected={rejected} fills={fills} cancelled={cancelled} replaced={replaced} stp={stp} volume={volume} notional={notional} fees={fees} md={md} ledger={ledger} book={book} checksum={h}
```

[`reference/atomic.py`](../reference/atomic.py) is the independent Python reference.
[`reference/expected_atomic.json`](../reference/expected_atomic.json) holds expected outputs at N=1, 23, 1000, 100000 and 1,000,000. A correct
implementation must match all of them, including the ledger/book hashes and
the atomic-state invariants enforced by the reference.
