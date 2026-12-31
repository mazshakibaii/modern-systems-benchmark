#!/usr/bin/env python3
"""Reference for `exchange`, `parse` and `settle2` (specs/exchange.md). Slow; use small N."""
import sys

P = 1099511628211
H0 = 14695981039346656037
M = (1 << 64) - 1


def w(x):
    return x & M


def mix(h, x):
    return w((h ^ w(x)) * P)


# ---------------- exchange ----------------
SYMBOLS = 8
LEVELS = 256
ACCOUNTS = 256
MAX_QTY = 1000
MAX_ORDER_NOTIONAL = 100_000_000
ACCOUNT_LIMIT = 1_000_000_000


def price_of(sym, level):
    return 100000 + sym * 10000 + level


def run_exchange(n):
    osym = [0] * n
    oside = [0] * n
    oacct = [0] * n
    olevel = [0] * n
    oqty = [0] * n
    oprev = [-1] * n
    onext = [-1] * n
    active = [0] * n
    total_levels = SYMBOLS * LEVELS
    bid_head = [-1] * total_levels
    bid_tail = [-1] * total_levels
    ask_head = [-1] * total_levels
    ask_tail = [-1] * total_levels
    best_bid = [-1] * SYMBOLS
    best_ask = [LEVELS] * SYMBOLS
    open_notional = [0] * ACCOUNTS
    accepted = rejected = fills = cancelled = replaced = stp = 0
    volume = notional = 0
    h = H0
    md = H0

    def remove_resting(j):
        sym = osym[j]
        side = oside[j]
        level = olevel[j]
        idx = sym * LEVELS + level
        p = oprev[j]
        q = onext[j]
        if side == 0:
            if p == -1:
                bid_head[idx] = q
            else:
                onext[p] = q
            if q == -1:
                bid_tail[idx] = p
            else:
                oprev[q] = p
            if bid_head[idx] == -1:
                bb = best_bid[sym]
                if bb == level:
                    bb -= 1
                    while bb >= 0 and bid_head[sym * LEVELS + bb] == -1:
                        bb -= 1
                    best_bid[sym] = bb
        else:
            if p == -1:
                ask_head[idx] = q
            else:
                onext[p] = q
            if q == -1:
                ask_tail[idx] = p
            else:
                oprev[q] = p
            if ask_head[idx] == -1:
                ba = best_ask[sym]
                if ba == level:
                    ba += 1
                    while ba < LEVELS and ask_head[sym * LEVELS + ba] == -1:
                        ba += 1
                    best_ask[sym] = ba
        active[j] = 0

    def rest_order(j, sym, side, acct, level, qty):
        osym[j] = sym
        oside[j] = side
        oacct[j] = acct
        olevel[j] = level
        oqty[j] = qty
        active[j] = 1
        idx = sym * LEVELS + level
        if side == 0:
            prev = bid_tail[idx]
            oprev[j] = prev
            onext[j] = -1
            if prev == -1:
                bid_head[idx] = j
            else:
                onext[prev] = j
            bid_tail[idx] = j
            if level > best_bid[sym]:
                best_bid[sym] = level
        else:
            prev = ask_tail[idx]
            oprev[j] = prev
            onext[j] = -1
            if prev == -1:
                ask_head[idx] = j
            else:
                onext[prev] = j
            ask_tail[idx] = j
            if level < best_ask[sym]:
                best_ask[sym] = level
        open_notional[acct] += qty * price_of(sym, level)

    def match_order(j, sym, side, acct, limit_level, qty):
        nonlocal fills, stp, volume, notional, h
        while qty > 0:
            if side == 0:
                lvl = best_ask[sym]
                if lvl >= LEVELS or lvl > limit_level:
                    break
                idx = sym * LEVELS + lvl
                k = ask_head[idx]
            else:
                lvl = best_bid[sym]
                if lvl < 0 or lvl < limit_level:
                    break
                idx = sym * LEVELS + lvl
                k = bid_head[idx]
            # STP
            if oacct[k] == acct:
                rem = oqty[k]
                price = price_of(sym, lvl)
                remove_resting(k)
                oqty[k] = 0
                open_notional[oacct[k]] -= rem * price
                stp += 1
                h = mix(h, 7)
                h = mix(h, k)
                h = mix(h, rem)
                continue
            fill = qty if qty < oqty[k] else oqty[k]
            price = price_of(sym, lvl)
            fills += 1
            volume += fill
            notional += fill * price
            h = mix(h, 8)
            h = mix(h, k)
            h = mix(h, price)
            h = mix(h, fill)
            qty -= fill
            oqty[k] -= fill
            open_notional[oacct[k]] -= fill * price
            if oqty[k] == 0:
                remove_resting(k)
                oqty[k] = 0
        return qty

    def reject(reason):
        nonlocal rejected, h
        rejected += 1
        h = mix(h, 1)
        h = mix(h, reason)

    for i in range(n):
        h0 = w(w(i) * 2654435761 + 1013904223)
        kind = (h0 >> 16) % 100
        sym = w(w(i) * 2246822519 + 37) >> 16
        sym = sym % 8
        side = i & 1
        qty = 1 + (h0 % MAX_QTY)
        level = (w(w(i) * 1103515245 + 12345) >> 16) % LEVELS
        acct = (w(w(i) * 3266489917 + 17) >> 16) % ACCOUNTS
        target = -1
        if i > 0:
            target = (w(w(i) * 1664525 + 1013904223) >> 16) % i

        if kind < 55:
            # new limit
            if qty < 1 or qty > MAX_QTY or level >= LEVELS or acct >= ACCOUNTS:
                reject(1)
            else:
                price = price_of(sym, level)
                if qty * price > MAX_ORDER_NOTIONAL or open_notional[acct] + qty * price > ACCOUNT_LIMIT:
                    reject(5)
                else:
                    accepted += 1
                    h = mix(h, 2)
                    h = mix(h, i)
                    h = mix(h, price)
                    h = mix(h, qty)
                    h = mix(h, acct)
                    h = mix(h, sym * 2 + side)
                    rem = match_order(i, sym, side, acct, level, qty)
                    if rem > 0:
                        rest_order(i, sym, side, acct, level, rem)
        elif kind < 65:
            # market
            accepted += 1
            h = mix(h, 3)
            h = mix(h, i)
            h = mix(h, qty)
            h = mix(h, sym * 2 + side)
            lim = LEVELS if side == 0 else -1
            rem = match_order(i, sym, side, acct, lim, qty)
            if rem > 0:
                h = mix(h, 9)
                h = mix(h, i)
                h = mix(h, rem)
        elif kind < 80:
            # cancel
            if target < 0 or active[target] == 0:
                reject(2)
            else:
                k = target
                oldq = oqty[k]
                oldp = price_of(osym[k], olevel[k])
                oldacct = oacct[k]
                remove_resting(k)
                oqty[k] = 0
                open_notional[oldacct] -= oldq * oldp
                cancelled += 1
                h = mix(h, 6)
                h = mix(h, k)
                h = mix(h, oldq)
                h = mix(h, oldp)
        elif kind < 90:
            # replace
            if target < 0 or active[target] == 0:
                reject(3)
            else:
                k = target
                oldq = oqty[k]
                oldp = price_of(osym[k], olevel[k])
                oldacct = oacct[k]
                base_sym = osym[k]
                base_side = oside[k]
                new_price = price_of(base_sym, level)
                base_open = open_notional[oldacct] - oldq * oldp
                if qty * new_price > MAX_ORDER_NOTIONAL or base_open + qty * new_price > ACCOUNT_LIMIT:
                    reject(4)
                else:
                    remove_resting(k)
                    oqty[k] = 0
                    open_notional[oldacct] = base_open
                    replaced += 1
                    h = mix(h, 5)
                    h = mix(h, k)
                    h = mix(h, new_price)
                    h = mix(h, qty)
                    rem = match_order(k, base_sym, base_side, oldacct, level, qty)
                    if rem > 0:
                        rest_order(k, base_sym, base_side, oldacct, level, rem)
        elif kind < 95:
            # IOC limit
            price = price_of(sym, level)
            if qty * price > MAX_ORDER_NOTIONAL or open_notional[acct] + qty * price > ACCOUNT_LIMIT:
                reject(5)
            else:
                accepted += 1
                h = mix(h, 4)
                h = mix(h, i)
                h = mix(h, price)
                h = mix(h, qty)
                h = mix(h, acct)
                h = mix(h, sym * 2 + side)
                rem = match_order(i, sym, side, acct, level, qty)
                if rem > 0:
                    h = mix(h, 9)
                    h = mix(h, i)
                    h = mix(h, rem)
        else:
            # invalid new: qty 0 or MAX_QTY+1
            reject(1)

        # market-data hash after every message for generated sym
        md = mix(md, sym + 1)
        md = mix(md, best_bid[sym] + 1)
        md = mix(md, best_ask[sym])

    return (
        f"exchange {n} accepted={accepted} rejected={rejected} fills={fills} "
        f"cancelled={cancelled} replaced={replaced} stp={stp} volume={volume} "
        f"notional={notional} md={md} checksum={h}"
    )


# ---------------- parse ----------------
def fnv1a32(data):
    c = 2166136261
    for b in data:
        c = w((c ^ b) * 16777619) & 0xFFFFFFFF
    return c


def run_parse(n):
    buf = bytearray(n * 24)
    for i in range(n):
        typ = 2 if i % 5 == 0 else 1
        side = i & 1
        sym = ((w(i) * 2654435761) >> 16) % 8
        acct = ((w(i) * 2246822519) >> 16) % 256
        oid = i & 0xFFFFFFFF
        price = 100000 + sym * 10000 + (((w(i) * 1103515245) >> 16) % 256)
        qty = 1 + (((w(i) * 3266489917) >> 16) % 1000)
        if i % 13 == 12:
            typ = 0
        if i % 17 == 16:
            qty = 0
        if i % 19 == 18:
            price = 0
        rec = bytearray(20)
        rec[0] = typ
        rec[1] = side
        rec[2] = sym
        rec[3] = 0
        rec[4:8] = oid.to_bytes(4, "little")
        rec[8:12] = price.to_bytes(4, "little")
        rec[12:16] = qty.to_bytes(4, "little")
        rec[16:20] = acct.to_bytes(4, "little")
        c = fnv1a32(rec)
        if i % 10 == 9:
            c = (c + 1) & 0xFFFFFFFF
        off = i * 24
        buf[off:off + 20] = rec
        buf[off + 20:off + 24] = c.to_bytes(4, "little")
    accepted = rejected = newc = cancelc = 0
    h = H0
    for i in range(n):
        off = i * 24
        rec = buf[off:off + 20]
        stored = int.from_bytes(buf[off + 20:off + 24], "little")
        c = fnv1a32(rec)
        typ = buf[off]
        side = buf[off + 1]
        sym = buf[off + 2]
        acct = int.from_bytes(buf[off + 16:off + 20], "little")
        oid = int.from_bytes(buf[off + 4:off + 8], "little")
        price = int.from_bytes(buf[off + 8:off + 12], "little")
        qty = int.from_bytes(buf[off + 12:off + 16], "little")
        ok = (c == stored and typ in (1, 2) and side <= 1 and sym < 8 and
              acct < 256 and qty >= 1 and qty <= 1000 and
              100000 <= price <= 170255)
        if not ok:
            rejected += 1
            continue
        accepted += 1
        if typ == 1:
            newc += 1
        else:
            cancelc += 1
        h = mix(h, typ)
        h = mix(h, side)
        h = mix(h, sym)
        h = mix(h, acct)
        h = mix(h, oid)
        h = mix(h, price)
        h = mix(h, qty)
    return f"parse {n} accepted={accepted} rejected={rejected} new={newc} cancel={cancelc} checksum={h}"


# ---------------- settle2 ----------------
def run_settle2(n):
    ACCOUNTS = 4096
    FEE = 4095
    USERS = 4095
    BATCH = 65536
    INITIAL = 1_000_000
    balances = [INITIAL] * ACCOUNTS
    pending = [0] * ACCOUNTS
    seen = bytearray(n)
    accepted = rejected = duplicates = insufficient = selfx = 0
    postings = netted = 0
    for i in range(n):
        txn_id = i - 1 if (i > 0 and i % 23 == 22) else i
        duplicate = bool(seen[txn_id])
        if duplicate:
            duplicates += 1
            rejected += 1
        else:
            seen[txn_id] = 1
            buyer = ((w(w(i) * 2654435761 + 17)) >> 16) % USERS
            seller = ((w(w(i) * 2246822519 + 37)) >> 16) % USERS
            amount = 1 + ((w(w(i) * 1103515245 + 12345)) >> 16) % 1_000_000
            if buyer == seller:
                selfx += 1
                rejected += 1
            else:
                fee = amount // 1000
                total = amount + fee
                avail = balances[buyer] + pending[buyer]
                if avail < total:
                    insufficient += 1
                    rejected += 1
                else:
                    pending[buyer] -= total
                    pending[seller] += amount
                    pending[FEE] += fee
                    accepted += 1
        # Batch/final flush runs after every message in the sequence,
        # even when the boundary message was rejected or a duplicate.
        if (i + 1) % BATCH == 0 or i == n - 1:
            for a in range(ACCOUNTS):
                if pending[a] != 0:
                    balances[a] += pending[a]
                    if pending[a] > 0:
                        netted += pending[a]
                    postings += 1
                    pending[a] = 0
    h = H0
    for a in range(ACCOUNTS):
        h = mix(h, balances[a] & M)
    return (f"settle2 {n} accepted={accepted} rejected={rejected} duplicates={duplicates} "
            f"insufficient={insufficient} self={selfx} postings={postings} netted={netted} checksum={h}")


if __name__ == "__main__":
    mode = sys.argv[1]
    n = int(sys.argv[2])
    if mode == "exchange":
        print(run_exchange(n))
    elif mode == "parse":
        print(run_parse(n))
    elif mode == "settle2":
        print(run_settle2(n))
