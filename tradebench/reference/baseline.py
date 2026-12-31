#!/usr/bin/env python3
"""Reference for `match` and `settle` (specs/baseline.md). Slow; use small N."""
import sys

P = 1099511628211
H0 = 14695981039346656037
M = (1 << 64) - 1
LEVELS = 1024
BASE_PRICE = 10000


def wrap(x):
    return x & M


def run_match(n):
    qty = [0] * n
    nxt = [-1] * n
    bid_head = [-1] * LEVELS
    bid_tail = [-1] * LEVELS
    ask_head = [-1] * LEVELS
    ask_tail = [-1] * LEVELS
    best_bid = -1
    best_ask = LEVELS
    trades = 0
    volume = 0
    notional = 0
    h = H0
    for i in range(n):
        q = 1 + wrap(wrap(wrap(i) * 1103515245 + 12345) >> 16) % 100
        level = wrap(wrap(wrap(i) * 2654435761 + 1013904223) >> 16) % LEVELS
        if (i & 1) == 0:
            while q > 0 and best_ask < LEVELS and best_ask <= level:
                lvl = best_ask
                j = ask_head[lvl]
                fill = q if q < qty[j] else qty[j]
                tp = BASE_PRICE + lvl
                trades += 1
                volume += fill
                notional += fill * tp
                h = wrap((h ^ tp) * P)
                h = wrap((h ^ fill) * P)
                q -= fill
                qty[j] -= fill
                if qty[j] == 0:
                    ask_head[lvl] = nxt[j]
                    if ask_head[lvl] == -1:
                        ask_tail[lvl] = -1
                        while best_ask < LEVELS and ask_head[best_ask] == -1:
                            best_ask += 1
            if q > 0:
                qty[i] = q
                nxt[i] = -1
                prev = bid_tail[level]
                if prev != -1:
                    nxt[prev] = i
                else:
                    bid_head[level] = i
                bid_tail[level] = i
                if level > best_bid:
                    best_bid = level
        else:
            while q > 0 and best_bid >= 0 and best_bid >= level:
                lvl = best_bid
                j = bid_head[lvl]
                fill = q if q < qty[j] else qty[j]
                tp = BASE_PRICE + lvl
                trades += 1
                volume += fill
                notional += fill * tp
                h = wrap((h ^ tp) * P)
                h = wrap((h ^ fill) * P)
                q -= fill
                qty[j] -= fill
                if qty[j] == 0:
                    bid_head[lvl] = nxt[j]
                    if bid_head[lvl] == -1:
                        bid_tail[lvl] = -1
                        while best_bid >= 0 and bid_head[best_bid] == -1:
                            best_bid -= 1
            if q > 0:
                qty[i] = q
                nxt[i] = -1
                prev = ask_tail[level]
                if prev != -1:
                    nxt[prev] = i
                else:
                    ask_head[level] = i
                ask_tail[level] = i
                if level < best_ask:
                    best_ask = level
    for lvl in range(LEVELS):
        j = bid_head[lvl]
        while j != -1:
            h = wrap((h ^ 1) * P)
            h = wrap((h ^ lvl) * P)
            h = wrap((h ^ j) * P)
            h = wrap((h ^ qty[j]) * P)
            j = nxt[j]
    for lvl in range(LEVELS):
        j = ask_head[lvl]
        while j != -1:
            h = wrap((h ^ 2) * P)
            h = wrap((h ^ lvl) * P)
            h = wrap((h ^ j) * P)
            h = wrap((h ^ qty[j]) * P)
            j = nxt[j]
    return f"match {n} trades={trades} volume={volume} notional={notional} checksum={h}"


def run_settle(n):
    accounts = 4096
    batch = 65536
    bal0 = 1000000000000
    balances = [bal0] * accounts
    pending = [0] * accounts
    settled_postings = 0
    netted_volume = 0
    i = 0
    while i < n:
        end = min(n, i + batch)
        while i < end:
            buyer = wrap(wrap(wrap(i) * 2654435761 + 17) >> 16) % accounts
            seller = wrap(wrap(wrap(i) * 2246822519 + 37) >> 16) % accounts
            if buyer == seller:
                seller = (seller + 1) % accounts
            amount = 1 + wrap(wrap(wrap(i) * 1103515245 + 12345) >> 16) % 1000000
            pending[buyer] -= amount
            pending[seller] += amount
            i += 1
        for a in range(accounts):
            if pending[a] != 0:
                balances[a] += pending[a]
                if pending[a] > 0:
                    netted_volume += pending[a]
                settled_postings += 1
                pending[a] = 0
    h = H0
    for a in range(accounts):
        h = wrap((h ^ (balances[a] & M)) * P)
    return f"settle {n} postings={settled_postings} netted={netted_volume} checksum={h}"


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "match"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    print(run_match(n) if mode == "match" else run_settle(n))
