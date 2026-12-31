#![forbid(unsafe_code)]
use std::env;
use std::process;
use std::time::Instant;

const P: u64 = 1_099_511_628_211;
const H0: u64 = 14_695_981_039_346_656_037;

#[inline(always)]
fn mix(h: u64, x: u64) -> u64 {
    (h ^ x).wrapping_mul(P)
}

const LEVELS: usize = 1024;
const BASE_PRICE: u64 = 10_000;

const ACCOUNTS: usize = 4096;
const BATCH: usize = 65_536;
const INITIAL_BALANCE: i64 = 1_000_000_000_000;

#[derive(Clone, Copy)]
struct BookEntry {
    id: u32,
    qty: u32,
}

#[inline(always)]
fn run_match(n: usize) -> (u64, u64, u64, u64) {
    assert!(n <= u32::MAX as usize);
    let cap = n / (2 * LEVELS) + 16;
    let mut bid_books: Vec<Vec<BookEntry>> = (0..LEVELS)
        .map(|_| Vec::with_capacity(cap))
        .collect();
    let mut ask_books: Vec<Vec<BookEntry>> = (0..LEVELS)
        .map(|_| Vec::with_capacity(cap))
        .collect();
    let mut bid_head = [0u32; LEVELS];
    let mut ask_head = [0u32; LEVELS];

    let mut best_bid: i32 = -1;
    let mut best_ask: i32 = LEVELS as i32;

    let mut trades: u64 = 0;
    let mut volume: u64 = 0;
    let mut notional: u64 = 0;
    let mut h: u64 = H0;

    let mut g_qty: u64 = 12_345;
    let mut g_level: u64 = 1_013_904_223;

    for idx in 0..n {
        let mut qty_i: u32 = (1 + ((g_qty >> 16) % 100)) as u32;
        let level = ((g_level >> 16) & (LEVELS as u64 - 1)) as usize;
        g_qty = g_qty.wrapping_add(1_103_515_245);
        g_level = g_level.wrapping_add(2_654_435_761);

        if idx & 1 == 0 {
            while qty_i > 0 && best_ask <= level as i32 {
                let ask = best_ask as usize;
                let head = ask_head[ask] as usize;
                let book = &mut ask_books[ask];
                let resting = book[head].qty;
                let fill = qty_i.min(resting);
                let trade_price = BASE_PRICE + ask as u64;
                trades = trades.wrapping_add(1);
                volume = volume.wrapping_add(fill as u64);
                notional = notional.wrapping_add((fill as u64).wrapping_mul(trade_price));
                h = (h ^ trade_price).wrapping_mul(P);
                h = (h ^ fill as u64).wrapping_mul(P);
                qty_i -= fill;
                let remaining = resting - fill;
                if remaining == 0 {
                    ask_head[ask] = (head + 1) as u32;
                } else {
                    book[head].qty = remaining;
                }
                let empty = ask_head[ask] as usize == book.len();
                if empty {
                    while best_ask < LEVELS as i32 {
                        let ba = best_ask as usize;
                        if ask_head[ba] as usize != ask_books[ba].len() {
                            break;
                        }
                        best_ask += 1;
                    }
                }
            }
            if qty_i > 0 {
                bid_books[level].push(BookEntry {
                    id: idx as u32,
                    qty: qty_i,
                });
                if level as i32 > best_bid {
                    best_bid = level as i32;
                }
            }
        } else {
            while qty_i > 0 && best_bid >= level as i32 {
                let bid = best_bid as usize;
                let head = bid_head[bid] as usize;
                let book = &mut bid_books[bid];
                let resting = book[head].qty;
                let fill = qty_i.min(resting);
                let trade_price = BASE_PRICE + bid as u64;
                trades = trades.wrapping_add(1);
                volume = volume.wrapping_add(fill as u64);
                notional = notional.wrapping_add((fill as u64).wrapping_mul(trade_price));
                h = (h ^ trade_price).wrapping_mul(P);
                h = (h ^ fill as u64).wrapping_mul(P);
                qty_i -= fill;
                let remaining = resting - fill;
                if remaining == 0 {
                    bid_head[bid] = (head + 1) as u32;
                } else {
                    book[head].qty = remaining;
                }
                let empty = bid_head[bid] as usize == book.len();
                if empty {
                    while best_bid >= 0 {
                        let bl = best_bid as usize;
                        if bid_head[bl] as usize != bid_books[bl].len() {
                            break;
                        }
                        best_bid -= 1;
                    }
                }
            }
            if qty_i > 0 {
                ask_books[level].push(BookEntry {
                    id: idx as u32,
                    qty: qty_i,
                });
                if (level as i32) < best_ask {
                    best_ask = level as i32;
                }
            }
        }
    }

    for level in 0..LEVELS {
        let book = &bid_books[level];
        let head = bid_head[level] as usize;
        for e in &book[head..] {
            h = (h ^ 1).wrapping_mul(P);
            h = (h ^ level as u64).wrapping_mul(P);
            h = (h ^ e.id as u64).wrapping_mul(P);
            h = (h ^ e.qty as u64).wrapping_mul(P);
        }
    }
    for level in 0..LEVELS {
        let book = &ask_books[level];
        let head = ask_head[level] as usize;
        for e in &book[head..] {
            h = (h ^ 2).wrapping_mul(P);
            h = (h ^ level as u64).wrapping_mul(P);
            h = (h ^ e.id as u64).wrapping_mul(P);
            h = (h ^ e.qty as u64).wrapping_mul(P);
        }
    }

    (trades, volume, notional, h)
}

#[inline(always)]
fn run_settle(n: usize) -> (u64, u64, u64) {
    let mut balances = [INITIAL_BALANCE; ACCOUNTS];
    let mut pending = [0i64; ACCOUNTS];
    let mut settled_postings: u64 = 0;
    let mut netted_volume: u64 = 0;

    let mut g_buy: u64 = 17;
    let mut g_sell: u64 = 37;
    let mut g_amt: u64 = 12_345;

    let mut start = 0usize;
    while start < n {
        let end = (start + BATCH).min(n);
        for _ in start..end {
            let buyer = ((g_buy >> 16) & (ACCOUNTS as u64 - 1)) as usize;
            g_buy = g_buy.wrapping_add(2_654_435_761);
            let mut seller = ((g_sell >> 16) & (ACCOUNTS as u64 - 1)) as usize;
            g_sell = g_sell.wrapping_add(2_246_822_519);
            seller = (seller + (buyer == seller) as usize) & (ACCOUNTS - 1);
            let amount = (1 + ((g_amt >> 16) % 1_000_000)) as i64;
            g_amt = g_amt.wrapping_add(1_103_515_245);
            pending[buyer] -= amount;
            pending[seller] += amount;
        }

        for (bal, pen) in balances.iter_mut().zip(pending.iter_mut()) {
            let p = *pen;
            if p != 0 {
                *bal += p;
                if p > 0 {
                    netted_volume = netted_volume.wrapping_add(p as u64);
                }
                settled_postings = settled_postings.wrapping_add(1);
                *pen = 0;
            }
        }
        start = end;
    }

    let mut h: u64 = H0;
    for &bal in &balances {
        h = (h ^ bal as u64).wrapping_mul(P);
    }
    (settled_postings, netted_volume, h)
}

const X_SYMBOLS: usize = 8;
const X_LEVELS: usize = 256;
const X_ACCOUNTS: usize = 256;
const X_MAX_QTY: u64 = 1000;
const X_MAX_ORDER_NOTIONAL: u64 = 100_000_000;
const X_ACCOUNT_LIMIT: u64 = 1_000_000_000;

#[inline(always)]
fn x_price_of(sym: usize, level: usize) -> u64 {
    100_000 + sym as u64 * 10_000 + level as u64
}

const XQ_MASK: u32 = (1 << 10) - 1;
const X_SIDE_SHIFT: u32 = 13;
const X_ACTIVE_BIT: u32 = 1 << 14;
const X_ACCT_SHIFT: u32 = 15;
const X_LEVEL_SHIFT: u32 = 23;

#[derive(Clone, Copy)]
struct XOrder {
    prev: i32,
    next: i32,
    state: u32,
}

#[inline(always)]
fn x_qty_of(state: u32) -> u32 {
    state & XQ_MASK
}
#[inline(always)]
fn x_sym_of(state: u32) -> usize {
    ((state >> 10) & 7) as usize
}
#[inline(always)]
fn x_side_of(state: u32) -> u8 {
    ((state >> X_SIDE_SHIFT) & 1) as u8
}
#[inline(always)]
fn x_acct_of(state: u32) -> usize {
    ((state >> X_ACCT_SHIFT) & 255) as usize
}
#[inline(always)]
fn x_level_of(state: u32) -> usize {
    ((state >> X_LEVEL_SHIFT) & 255) as usize
}
#[inline(always)]
fn x_make_state(
    qty: u32,
    sym: usize,
    side: u8,
    active: bool,
    acct: usize,
    level: usize,
) -> u32 {
    qty | ((sym as u32) << 10)
        | ((side as u32) << X_SIDE_SHIFT)
        | ((active as u32) << 14)
        | ((acct as u32) << X_ACCT_SHIFT)
        | ((level as u32) << X_LEVEL_SHIFT)
}

struct Exchange {
    orders: Vec<XOrder>,
    bid_head: [i32; X_SYMBOLS * X_LEVELS],
    bid_tail: [i32; X_SYMBOLS * X_LEVELS],
    ask_head: [i32; X_SYMBOLS * X_LEVELS],
    ask_tail: [i32; X_SYMBOLS * X_LEVELS],
    best_bid: [i32; X_SYMBOLS],
    best_ask: [i32; X_SYMBOLS],
    open_notional: [u64; X_ACCOUNTS],
    accepted: u64,
    rejected: u64,
    fills: u64,
    cancelled: u64,
    replaced: u64,
    stp: u64,
    volume: u64,
    notional: u64,
    h: u64,
    md: u64,
}

impl Exchange {
    #[inline(always)]
    fn remove_resting(&mut self, j: usize, o: XOrder) {
        let st = o.state;
        let sym = x_sym_of(st);
        let side = x_side_of(st);
        let level = x_level_of(st);
        let idx = sym * X_LEVELS + level;
        let p = o.prev;
        let q = o.next;
        if side == 0 {
            if p == -1 {
                self.bid_head[idx] = q;
            } else {
                self.orders[p as usize].next = q;
            }
            if q == -1 {
                self.bid_tail[idx] = p;
            } else {
                self.orders[q as usize].prev = p;
            }
            if self.bid_head[idx] == -1 {
                let mut bb = self.best_bid[sym];
                if bb == level as i32 {
                    bb -= 1;
                    while bb >= 0 && self.bid_head[sym * X_LEVELS + bb as usize] == -1 {
                        bb -= 1;
                    }
                    self.best_bid[sym] = bb;
                }
            }
        } else {
            if p == -1 {
                self.ask_head[idx] = q;
            } else {
                self.orders[p as usize].next = q;
            }
            if q == -1 {
                self.ask_tail[idx] = p;
            } else {
                self.orders[q as usize].prev = p;
            }
            if self.ask_head[idx] == -1 {
                let mut ba = self.best_ask[sym];
                if ba == level as i32 {
                    ba += 1;
                    while ba < X_LEVELS as i32
                        && self.ask_head[sym * X_LEVELS + ba as usize] == -1
                    {
                        ba += 1;
                    }
                    self.best_ask[sym] = ba;
                }
            }
        }
        self.orders[j] = XOrder {
            prev: o.prev,
            next: o.next,
            state: st & !(XQ_MASK | X_ACTIVE_BIT),
        };
    }

    #[inline(always)]
    fn rest_order(
        &mut self,
        j: usize,
        sym: usize,
        side: u8,
        acct: usize,
        level: usize,
        qty: u32,
    ) {
        let idx = sym * X_LEVELS + level;
        let prev;
        if side == 0 {
            prev = self.bid_tail[idx];
            if prev == -1 {
                self.bid_head[idx] = j as i32;
            } else {
                self.orders[prev as usize].next = j as i32;
            }
            self.bid_tail[idx] = j as i32;
            if level as i32 > self.best_bid[sym] {
                self.best_bid[sym] = level as i32;
            }
        } else {
            prev = self.ask_tail[idx];
            if prev == -1 {
                self.ask_head[idx] = j as i32;
            } else {
                self.orders[prev as usize].next = j as i32;
            }
            self.ask_tail[idx] = j as i32;
            if (level as i32) < self.best_ask[sym] {
                self.best_ask[sym] = level as i32;
            }
        }
        self.orders[j] = XOrder {
            prev,
            next: -1,
            state: x_make_state(qty, sym, side, true, acct, level),
        };
        let add = qty as u64 * x_price_of(sym, level);
        self.open_notional[acct] = self.open_notional[acct].wrapping_add(add);
    }

    #[inline(always)]
    fn reject(&mut self, reason: u64) {
        self.rejected += 1;
        self.h = mix(self.h, 1);
        self.h = mix(self.h, reason);
    }

    #[inline(always)]
    fn match_order(
        &mut self,
        sym: usize,
        side: u8,
        acct: usize,
        limit_level: i32,
        mut qty: u32,
    ) -> u32 {
        while qty > 0 {
            let lvl: i32;
            let k: usize;
            if side == 0 {
                lvl = self.best_ask[sym];
                if lvl >= X_LEVELS as i32 || lvl > limit_level {
                    break;
                }
                k = self.ask_head[sym * X_LEVELS + lvl as usize] as usize;
            } else {
                lvl = self.best_bid[sym];
                if lvl < 0 || lvl < limit_level {
                    break;
                }
                k = self.bid_head[sym * X_LEVELS + lvl as usize] as usize;
            }
            let price = x_price_of(sym, lvl as usize);
            let o = self.orders[k];
            let st = o.state;
            let kacct = x_acct_of(st);
            if kacct == acct {
                let rem = x_qty_of(st);
                self.remove_resting(k, o);
                self.open_notional[kacct] = self.open_notional[kacct]
                    .wrapping_sub(rem as u64 * price);
                self.stp += 1;
                self.h = mix(self.h, 7);
                self.h = mix(self.h, k as u64);
                self.h = mix(self.h, rem as u64);
                continue;
            }
            let resting = x_qty_of(st);
            let fill = qty.min(resting);
            self.fills += 1;
            self.volume = self.volume.wrapping_add(fill as u64);
            self.notional = self.notional
                .wrapping_add((fill as u64).wrapping_mul(price));
            self.h = mix(self.h, 8);
            self.h = mix(self.h, k as u64);
            self.h = mix(self.h, price);
            self.h = mix(self.h, fill as u64);
            qty -= fill;
            let remaining = resting - fill;
            self.open_notional[kacct] = self.open_notional[kacct]
                .wrapping_sub(fill as u64 * price);
            if remaining == 0 {
                self.remove_resting(k, o);
            } else {
                self.orders[k].state = (st & !XQ_MASK) | remaining;
            }
        }
        qty
    }
}

fn run_exchange(n: usize) -> String {
    let mut ex = Exchange {
        orders: vec![
            XOrder {
                prev: 0,
                next: 0,
                state: 0,
            };
            n
        ],
        bid_head: [-1; X_SYMBOLS * X_LEVELS],
        bid_tail: [-1; X_SYMBOLS * X_LEVELS],
        ask_head: [-1; X_SYMBOLS * X_LEVELS],
        ask_tail: [-1; X_SYMBOLS * X_LEVELS],
        best_bid: [-1; X_SYMBOLS],
        best_ask: [X_LEVELS as i32; X_SYMBOLS],
        open_notional: [0; X_ACCOUNTS],
        accepted: 0,
        rejected: 0,
        fills: 0,
        cancelled: 0,
        replaced: 0,
        stp: 0,
        volume: 0,
        notional: 0,
        h: H0,
        md: H0,
    };

    let mut g_h0: u64 = 1_013_904_223;
    let mut g_sym: u64 = 37;
    let mut g_level: u64 = 12_345;
    let mut g_acct: u64 = 17;
    let mut g_target: u64 = 1_013_904_223;

    #[inline(always)]
    fn x_qty(h0: u64) -> u32 {
        (1 + (h0 % X_MAX_QTY)) as u32
    }

    for idx in 0..n {
        let i = idx as u64;
        let h0 = g_h0;
        g_h0 = g_h0.wrapping_add(2_654_435_761);
        let kind = (h0 >> 16) % 100;
        let sym = ((g_sym >> 16) & 7) as usize;
        g_sym = g_sym.wrapping_add(2_246_822_519);
        let side = (idx & 1) as u8;
        let level = ((g_level >> 16) & 255) as usize;
        g_level = g_level.wrapping_add(1_103_515_245);
        let acct = ((g_acct >> 16) & 255) as usize;
        g_acct = g_acct.wrapping_add(3_266_489_917);
        let target_hi = g_target >> 16;
        g_target = g_target.wrapping_add(1_664_525);

        if kind < 55 {
            // NEW_LIMIT
            let qty = x_qty(h0);
            if qty < 1 || qty as u64 > X_MAX_QTY || level >= X_LEVELS || acct >= X_ACCOUNTS {
                ex.reject(1);
            } else {
                let price = x_price_of(sym, level);
                let q = qty as u64;
                if q * price > X_MAX_ORDER_NOTIONAL
                    || ex.open_notional[acct]
                        .wrapping_add(q * price)
                        > X_ACCOUNT_LIMIT
                {
                    ex.reject(5);
                } else {
                    ex.accepted += 1;
                    ex.h = mix(ex.h, 2);
                    ex.h = mix(ex.h, i);
                    ex.h = mix(ex.h, price);
                    ex.h = mix(ex.h, q);
                    ex.h = mix(ex.h, acct as u64);
                    ex.h = mix(ex.h, (sym * 2 + side as usize) as u64);
                    let rem = ex.match_order(sym, side, acct, level as i32, qty);
                    if rem > 0 {
                        ex.rest_order(idx, sym, side, acct, level, rem);
                    }
                }
            }
        } else if kind < 65 {
            // MARKET
            let qty = x_qty(h0);
            ex.accepted += 1;
            ex.h = mix(ex.h, 3);
            ex.h = mix(ex.h, i);
            ex.h = mix(ex.h, qty as u64);
            ex.h = mix(ex.h, (sym * 2 + side as usize) as u64);
            let lim = if side == 0 { X_LEVELS as i32 } else { -1 };
            let rem = ex.match_order(sym, side, acct, lim, qty);
            if rem > 0 {
                ex.h = mix(ex.h, 9);
                ex.h = mix(ex.h, i);
                ex.h = mix(ex.h, rem as u64);
            }
        } else if kind < 80 {
            // CANCEL
            let target: i64 = if idx > 0 {
                (target_hi % i) as i64
            } else {
                -1
            };
            if target < 0 || ex.orders[target as usize].state & X_ACTIVE_BIT == 0 {
                ex.reject(2);
            } else {
                let k = target as usize;
                let o = ex.orders[k];
                let st = o.state;
                let oldq = x_qty_of(st);
                let sym2 = x_sym_of(st);
                let oldp = x_price_of(sym2, x_level_of(st));
                let oldacct = x_acct_of(st);
                ex.remove_resting(k, o);
                ex.open_notional[oldacct] = ex.open_notional[oldacct]
                    .wrapping_sub(oldq as u64 * oldp);
                ex.cancelled += 1;
                ex.h = mix(ex.h, 6);
                ex.h = mix(ex.h, k as u64);
                ex.h = mix(ex.h, oldq as u64);
                ex.h = mix(ex.h, oldp);
            }
        } else if kind < 90 {
            // REPLACE
            let target: i64 = if idx > 0 {
                (target_hi % i) as i64
            } else {
                -1
            };
            if target < 0 || ex.orders[target as usize].state & X_ACTIVE_BIT == 0 {
                ex.reject(3);
            } else {
                let k = target as usize;
                let o = ex.orders[k];
                let st = o.state;
                let oldq = x_qty_of(st);
                let base_sym = x_sym_of(st);
                let base_side = x_side_of(st);
                let oldp = x_price_of(base_sym, x_level_of(st));
                let oldacct = x_acct_of(st);
                let new_price = x_price_of(base_sym, level);
                let base_open = ex.open_notional[oldacct]
                    .wrapping_sub(oldq as u64 * oldp);
                let qty = x_qty(h0);
                let qq = qty as u64;
                if qq * new_price > X_MAX_ORDER_NOTIONAL
                    || base_open.wrapping_add(qq * new_price) > X_ACCOUNT_LIMIT
                {
                    ex.reject(4);
                } else {
                    ex.remove_resting(k, o);
                    ex.open_notional[oldacct] = base_open;
                    ex.replaced += 1;
                    ex.h = mix(ex.h, 5);
                    ex.h = mix(ex.h, k as u64);
                    ex.h = mix(ex.h, new_price);
                    ex.h = mix(ex.h, qq);
                    let rem = ex.match_order(
                        base_sym,
                        base_side,
                        oldacct,
                        level as i32,
                        qty,
                    );
                    if rem > 0 {
                        ex.rest_order(k, base_sym, base_side, oldacct, level, rem);
                    }
                }
            }
        } else if kind < 95 {
            // IOC_LIMIT
            let qty = x_qty(h0);
            let price = x_price_of(sym, level);
            let q = qty as u64;
            if q * price > X_MAX_ORDER_NOTIONAL
                || ex.open_notional[acct]
                    .wrapping_add(q * price)
                    > X_ACCOUNT_LIMIT
            {
                ex.reject(5);
            } else {
                ex.accepted += 1;
                ex.h = mix(ex.h, 4);
                ex.h = mix(ex.h, i);
                ex.h = mix(ex.h, price);
                ex.h = mix(ex.h, q);
                ex.h = mix(ex.h, acct as u64);
                ex.h = mix(ex.h, (sym * 2 + side as usize) as u64);
                let rem = ex.match_order(sym, side, acct, level as i32, qty);
                if rem > 0 {
                    ex.h = mix(ex.h, 9);
                    ex.h = mix(ex.h, i);
                    ex.h = mix(ex.h, rem as u64);
                }
            }
        } else {
            // INVALID_NEW
            ex.reject(1);
        }

        ex.md = mix(ex.md, sym as u64 + 1);
        ex.md = mix(ex.md, (ex.best_bid[sym] + 1) as u64);
        ex.md = mix(ex.md, ex.best_ask[sym] as u64);
    }

    format!(
        "exchange {n} accepted={} rejected={} fills={} cancelled={} replaced={} stp={} volume={} notional={} md={} checksum={}",
        ex.accepted,
        ex.rejected,
        ex.fills,
        ex.cancelled,
        ex.replaced,
        ex.stp,
        ex.volume,
        ex.notional,
        ex.md,
        ex.h
    )
}

fn run_latency(n: usize) -> (String, u64) {
    assert!(n <= u32::MAX as usize);
    let cap = n / (2 * LEVELS) + 16;
    let mut bid_books: Vec<Vec<BookEntry>> = (0..LEVELS)
        .map(|_| Vec::with_capacity(cap))
        .collect();
    let mut ask_books: Vec<Vec<BookEntry>> = (0..LEVELS)
        .map(|_| Vec::with_capacity(cap))
        .collect();
    let mut bid_head = [0u32; LEVELS];
    let mut ask_head = [0u32; LEVELS];
    let mut samples: Vec<u64> = vec![0; n];

    let mut best_bid: i32 = -1;
    let mut best_ask: i32 = LEVELS as i32;

    let mut trades: u64 = 0;
    let mut volume: u64 = 0;
    let mut notional: u64 = 0;
    let mut h: u64 = H0;

    let mut g_qty: u64 = 12_345;
    let mut g_level: u64 = 1_013_904_223;
    let mut start = Instant::now();

    for idx in 0..n {
        let mut qty_i: u32 = (1 + ((g_qty >> 16) % 100)) as u32;
        let level = ((g_level >> 16) & (LEVELS as u64 - 1)) as usize;
        g_qty = g_qty.wrapping_add(1_103_515_245);
        g_level = g_level.wrapping_add(2_654_435_761);

        if idx & 1 == 0 {
            while qty_i > 0 && best_ask <= level as i32 {
                let ask = best_ask as usize;
                let head = ask_head[ask] as usize;
                let book = &mut ask_books[ask];
                let resting = book[head].qty;
                let fill = qty_i.min(resting);
                let trade_price = BASE_PRICE + ask as u64;
                trades = trades.wrapping_add(1);
                volume = volume.wrapping_add(fill as u64);
                notional = notional.wrapping_add((fill as u64).wrapping_mul(trade_price));
                h = (h ^ trade_price).wrapping_mul(P);
                h = (h ^ fill as u64).wrapping_mul(P);
                qty_i -= fill;
                let remaining = resting - fill;
                if remaining == 0 {
                    ask_head[ask] = (head + 1) as u32;
                } else {
                    book[head].qty = remaining;
                }
                let empty = ask_head[ask] as usize == book.len();
                if empty {
                    while best_ask < LEVELS as i32 {
                        let ba = best_ask as usize;
                        if ask_head[ba] as usize != ask_books[ba].len() {
                            break;
                        }
                        best_ask += 1;
                    }
                }
            }
            if qty_i > 0 {
                bid_books[level].push(BookEntry {
                    id: idx as u32,
                    qty: qty_i,
                });
                if level as i32 > best_bid {
                    best_bid = level as i32;
                }
            }
        } else {
            while qty_i > 0 && best_bid >= level as i32 {
                let bid = best_bid as usize;
                let head = bid_head[bid] as usize;
                let book = &mut bid_books[bid];
                let resting = book[head].qty;
                let fill = qty_i.min(resting);
                let trade_price = BASE_PRICE + bid as u64;
                trades = trades.wrapping_add(1);
                volume = volume.wrapping_add(fill as u64);
                notional = notional.wrapping_add((fill as u64).wrapping_mul(trade_price));
                h = (h ^ trade_price).wrapping_mul(P);
                h = (h ^ fill as u64).wrapping_mul(P);
                qty_i -= fill;
                let remaining = resting - fill;
                if remaining == 0 {
                    bid_head[bid] = (head + 1) as u32;
                } else {
                    book[head].qty = remaining;
                }
                let empty = bid_head[bid] as usize == book.len();
                if empty {
                    while best_bid >= 0 {
                        let bl = best_bid as usize;
                        if bid_head[bl] as usize != bid_books[bl].len() {
                            break;
                        }
                        best_bid -= 1;
                    }
                }
            }
            if qty_i > 0 {
                ask_books[level].push(BookEntry {
                    id: idx as u32,
                    qty: qty_i,
                });
                if (level as i32) < best_ask {
                    best_ask = level as i32;
                }
            }
        }
        let end = Instant::now();
        samples[idx] = end.duration_since(start).as_nanos() as u64;
        start = end;
    }

    for level in 0..LEVELS {
        let book = &bid_books[level];
        let head = bid_head[level] as usize;
        for e in &book[head..] {
            h = (h ^ 1).wrapping_mul(P);
            h = (h ^ level as u64).wrapping_mul(P);
            h = (h ^ e.id as u64).wrapping_mul(P);
            h = (h ^ e.qty as u64).wrapping_mul(P);
        }
    }
    for level in 0..LEVELS {
        let book = &ask_books[level];
        let head = ask_head[level] as usize;
        for e in &book[head..] {
            h = (h ^ 2).wrapping_mul(P);
            h = (h ^ level as u64).wrapping_mul(P);
            h = (h ^ e.id as u64).wrapping_mul(P);
            h = (h ^ e.qty as u64).wrapping_mul(P);
        }
    }

    let _ = (trades, volume, notional);
    if n == 0 {
        return (
            format!("latency {n} p50_ns=0 p99_ns=0 p999_ns=0 p9999_ns=0 checksum={h}"),
            h,
        );
    }
    samples.sort_unstable();
    let nn = n as u64;
    let i50 = ((nn * 50 + 99) / 100 - 1) as usize;
    let i99 = ((nn * 99 + 99) / 100 - 1) as usize;
    let i999 = ((nn * 999 + 999) / 1000 - 1) as usize;
    let i9999 = ((nn * 9999 + 9999) / 10000 - 1) as usize;
    (
        format!(
            "latency {n} p50_ns={} p99_ns={} p999_ns={} p9999_ns={} checksum={h}",
            samples[i50], samples[i99], samples[i999], samples[i9999]
        ),
        h,
    )
}

#[inline(always)]
fn fnv1a32(data: &[u8; 20]) -> u32 {
    let mut c: u32 = 2_166_136_261;
    for &b in data {
        c = (c ^ b as u32).wrapping_mul(16_777_619);
    }
    c
}

struct ParseGen {
    g_sym: u64,
    g_price: u64,
    g_qty: u64,
    g_acct: u64,
    r10: u32,
    r13: u32,
    r17: u32,
    r19: u32,
}

impl ParseGen {
    #[inline(always)]
    fn next(&mut self, idx: usize, rec: &mut [u8; 20]) -> bool {
        let mut typ: u8 = if self.r10 == 0 || self.r10 == 5 { 2 } else { 1 };
        let side: u8 = (idx & 1) as u8;
        let sym = ((self.g_sym >> 16) & 7) as u32;
        self.g_sym = self.g_sym.wrapping_add(2_654_435_761);
        let acct = ((self.g_acct >> 16) & 255) as u32;
        self.g_acct = self.g_acct.wrapping_add(2_246_822_519);
        let oid = idx as u32;
        let mut price =
            100_000 + sym * 10_000 + ((self.g_price >> 16) & 255) as u32;
        self.g_price = self.g_price.wrapping_add(1_103_515_245);
        let mut qty = (1 + ((self.g_qty >> 16) % 1000)) as u32;
        self.g_qty = self.g_qty.wrapping_add(3_266_489_917);
        if self.r13 == 12 {
            typ = 0;
        }
        if self.r17 == 16 {
            qty = 0;
        }
        if self.r19 == 18 {
            price = 0;
        }
        rec[0] = typ;
        rec[1] = side;
        rec[2] = sym as u8;
        rec[3] = 0;
        rec[4..8].copy_from_slice(&oid.to_le_bytes());
        rec[8..12].copy_from_slice(&price.to_le_bytes());
        rec[12..16].copy_from_slice(&qty.to_le_bytes());
        rec[16..20].copy_from_slice(&acct.to_le_bytes());
        let corrupt = self.r10 == 9;
        self.r10 = if self.r10 == 9 { 0 } else { self.r10 + 1 };
        self.r13 = if self.r13 == 12 { 0 } else { self.r13 + 1 };
        self.r17 = if self.r17 == 16 { 0 } else { self.r17 + 1 };
        self.r19 = if self.r19 == 18 { 0 } else { self.r19 + 1 };
        corrupt
    }
}

#[inline(always)]
fn parse_validate_one(
    rec: &[u8; 20],
    stored: u32,
    c: u32,
    accepted: &mut u64,
    rejected: &mut u64,
    newc: &mut u64,
    cancelc: &mut u64,
    h: &mut u64,
) {
    let typ = rec[0];
    let side = rec[1];
    let sym = rec[2];
    let oid = u32::from_le_bytes([rec[4], rec[5], rec[6], rec[7]]);
    let price = u32::from_le_bytes([rec[8], rec[9], rec[10], rec[11]]);
    let qty = u32::from_le_bytes([rec[12], rec[13], rec[14], rec[15]]);
    let acct = u32::from_le_bytes([rec[16], rec[17], rec[18], rec[19]]);
    let ok = (c == stored)
        & ((typ == 1) | (typ == 2))
        & (side <= 1)
        & (sym < 8)
        & (acct < 256)
        & (qty >= 1)
        & (qty <= 1000)
        & (price >= 100_000)
        & (price <= 170_255);
    if ok {
        *accepted += 1;
        if typ == 1 {
            *newc += 1;
        } else {
            *cancelc += 1;
        }
        let mut hh = *h;
        hh = mix(hh, typ as u64);
        hh = mix(hh, side as u64);
        hh = mix(hh, sym as u64);
        hh = mix(hh, acct as u64);
        hh = mix(hh, oid as u64);
        hh = mix(hh, price as u64);
        hh = mix(hh, qty as u64);
        *h = hh;
    } else {
        *rejected += 1;
    }
}

fn run_parse(n: usize) -> String {
    let total = n.checked_mul(24).expect("parse buffer size overflow");
    let mut buf: Vec<u8> = vec![0u8; total];

    let mut gen = ParseGen {
        g_sym: 0,
        g_price: 0,
        g_qty: 0,
        g_acct: 0,
        r10: 0,
        r13: 0,
        r17: 0,
        r19: 0,
    };

    for (idx, chunk) in buf.chunks_exact_mut(24).enumerate() {
        let (rec_bytes, tail) = chunk.split_at_mut(20);
        let rec: &mut [u8; 20] = rec_bytes.try_into().expect("20-byte record");
        let corrupt = gen.next(idx, rec);
        let mut c = fnv1a32(rec);
        if corrupt {
            c = c.wrapping_add(1);
        }
        tail[0..4].copy_from_slice(&c.to_le_bytes());
    }

    let mut accepted: u64 = 0;
    let mut rejected: u64 = 0;
    let mut newc: u64 = 0;
    let mut cancelc: u64 = 0;
    let mut h: u64 = H0;

    for chunk in buf.chunks_exact(24) {
        let rec_bytes = &chunk[..20];
        let rec: &[u8; 20] = rec_bytes.try_into().expect("20-byte record");
        let stored = u32::from_le_bytes([chunk[20], chunk[21], chunk[22], chunk[23]]);
        let c = fnv1a32(rec);
        parse_validate_one(
            rec, stored, c, &mut accepted, &mut rejected, &mut newc, &mut cancelc, &mut h,
        );
    }

    format!(
        "parse {n} accepted={accepted} rejected={rejected} new={newc} cancel={cancelc} checksum={h}"
    )
}

const S2_ACCOUNTS: usize = 4096;
const S2_FEE: usize = 4095;
const S2_USERS: u64 = 4095;
const S2_BATCH: usize = 65_536;
const S2_INITIAL: i64 = 1_000_000;

#[derive(Clone, Copy)]
struct S2Account {
    bal: i64,
    pend: i64,
}

fn run_settle2(n: usize) -> String {
    let mut accts = [S2Account { bal: S2_INITIAL, pend: 0 }; S2_ACCOUNTS];
    let mut seen: Vec<u8> = vec![0u8; n];
    let mut accepted: u64 = 0;
    let mut rejected: u64 = 0;
    let mut duplicates: u64 = 0;
    let mut insufficient: u64 = 0;
    let mut selfx: u64 = 0;
    let mut postings: u64 = 0;
    let mut netted: u64 = 0;

    let mut g_buy: u64 = 17;
    let mut g_sell: u64 = 37;
    let mut g_amt: u64 = 12_345;
    let mut r23: u32 = 0;

    let mut start = 0usize;
    while start < n {
        let end = (start + S2_BATCH).min(n);
        for idx in start..end {
            let buyer_raw = g_buy;
            g_buy = g_buy.wrapping_add(2_654_435_761);
            let seller_raw = g_sell;
            g_sell = g_sell.wrapping_add(2_246_822_519);
            let amount_raw = g_amt;
            g_amt = g_amt.wrapping_add(1_103_515_245);

            let is_dup = r23 == 22;
            r23 = if is_dup { 0 } else { r23 + 1 };
            let txn_id = if is_dup { idx - 1 } else { idx };
            if seen[txn_id] != 0 {
                duplicates += 1;
                rejected += 1;
                continue;
            }
            seen[txn_id] = 1;
            let buyer = ((buyer_raw >> 16) % S2_USERS) as usize;
            let seller = ((seller_raw >> 16) % S2_USERS) as usize;
            let amount = (1 + ((amount_raw >> 16) % 1_000_000)) as i64;
            if buyer == seller {
                selfx += 1;
                rejected += 1;
                continue;
            }
            let fee = amount / 1000;
            let total = amount + fee;
            let available = accts[buyer].bal + accts[buyer].pend;
            let ok = available >= total;
            let mask = 0i64.wrapping_sub(ok as i64);
            accts[buyer].pend -= total & mask;
            accts[seller].pend += amount & mask;
            accts[S2_FEE].pend += fee & mask;
            accepted += ok as u64;
            let no = !ok as u64;
            insufficient += no;
            rejected += no;
        }
        for acct in accts.iter_mut() {
            let p = acct.pend;
            if p != 0 {
                acct.bal += p;
                if p > 0 {
                    netted = netted.wrapping_add(p as u64);
                }
                postings += 1;
                acct.pend = 0;
            }
        }
        start = end;
    }

    let mut h = H0;
    for acct in &accts {
        h = mix(h, acct.bal as u64);
    }
    format!(
        "settle2 {n} accepted={accepted} rejected={rejected} duplicates={duplicates} insufficient={insufficient} self={selfx} postings={postings} netted={netted} checksum={h}"
    )
}

fn main() {
    let mut args = env::args().skip(1);
    let Some(cmd) = args.next() else {
        eprintln!("usage: tradebench <match|settle|exchange|latency|parse|settle2> [N]");
        process::exit(2);
    };
    let default_n = match cmd.as_str() {
        "match" | "settle" | "settle2" => 5_000_000usize,
        "exchange" | "latency" | "parse" => 1_000_000usize,
        _ => 5_000_000usize,
    };
    let n: usize = match args.next() {
        Some(s) => match s.parse() {
            Ok(v) => v,
            Err(_) => {
                eprintln!("invalid N: {s}");
                process::exit(2);
            }
        },
        None => default_n,
    };

    match cmd.as_str() {
        "match" => {
            let (trades, volume, notional, h) = run_match(n);
            println!("match {n} trades={trades} volume={volume} notional={notional} checksum={h}");
        }
        "settle" => {
            let (postings, netted, h) = run_settle(n);
            println!("settle {n} postings={postings} netted={netted} checksum={h}");
        }
        "exchange" => {
            println!("{}", run_exchange(n));
        }
        "latency" => {
            let (line, _) = run_latency(n);
            println!("{line}");
        }
        "parse" => {
            println!("{}", run_parse(n));
        }
        "settle2" => {
            println!("{}", run_settle2(n));
        }
        _ => {
            eprintln!("unknown command: {cmd}");
            process::exit(2);
        }
    }
}
