#!/usr/bin/env python3
"""Reference for `atomic` (specs/atomic.md). Slow; use small N.
"""
import sys

P = 1099511628211
H0 = 14695981039346656037
M = (1 << 64) - 1

SYMBOLS = 8
LEVELS = 256
USERS = 255
ACCOUNTS = 256
FEE = 255
MAX_QTY = 1000
INITIAL_CASH = 1_000_000_000
INITIAL_POS = 1_000_000
FEE_DIV = 1000
TOTAL_LEVELS = SYMBOLS * LEVELS


def w(x):
    return x & M


def mix(h, x):
    return w((h ^ w(x)) * P)


def price_of(sym, level):
    return 100000 + sym * 10000 + level


def encode_meta(sym, side, level, acct):
    return sym | (side << 3) | (level << 4) | (acct << 12)


def run_atomic(n):
    ometa = [0] * n
    oqty = [0] * n
    ohold = [0] * n
    oprev = [-1] * n
    onext = [-1] * n
    oactive = bytearray(n)

    bid_head = [-1] * TOTAL_LEVELS
    bid_tail = [-1] * TOTAL_LEVELS
    ask_head = [-1] * TOTAL_LEVELS
    ask_tail = [-1] * TOTAL_LEVELS
    best_bid = [-1] * SYMBOLS
    best_ask = [LEVELS] * SYMBOLS
    bid_bits = [0] * (SYMBOLS * 4)
    ask_bits = [0] * (SYMBOLS * 4)

    cash = [0] * ACCOUNTS
    cash_hold = [0] * ACCOUNTS
    pos = [0] * (ACCOUNTS * SYMBOLS)
    pos_hold = [0] * (ACCOUNTS * SYMBOLS)
    for a in range(USERS):
        cash[a] = INITIAL_CASH
        base = a * SYMBOLS
        for s in range(SYMBOLS):
            pos[base + s] = INITIAL_POS

    accepted = rejected = fills = cancelled = replaced = stp = 0
    volume = notional = fees = 0
    h = H0
    md = H0

    def set_bit(bits, sym, level):
        bits[sym * 4 + (level >> 6)] |= 1 << (level & 63)

    def clear_bit(bits, sym, level):
        bits[sym * 4 + (level >> 6)] &= ~(1 << (level & 63))

    def next_ask_level(sym, level):
        base = sym * 4
        start = level + 1
        if start >= LEVELS:
            return LEVELS
        wi = start >> 6
        word = ask_bits[base + wi] & (M ^ ((1 << (start & 63)) - 1))
        while True:
            if word:
                return (wi << 6) + ((word & -word).bit_length() - 1)
            wi += 1
            if wi >= 4:
                return LEVELS
            word = ask_bits[base + wi]

    def next_bid_level(sym, level):
        base = sym * 4
        start = level - 1
        if start < 0:
            return -1
        wi = start >> 6
        mask = (1 << ((start & 63) + 1)) - 1
        word = bid_bits[base + wi] & mask
        while True:
            if word:
                return (wi << 6) + (word.bit_length() - 1)
            wi -= 1
            if wi < 0:
                return -1
            word = bid_bits[base + wi]

    def remove_book(j):
        meta = ometa[j]
        sym = meta & 7
        side = (meta >> 3) & 1
        level = (meta >> 4) & 255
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
                clear_bit(bid_bits, sym, level)
                if best_bid[sym] == level:
                    best_bid[sym] = next_bid_level(sym, level)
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
                clear_bit(ask_bits, sym, level)
                if best_ask[sym] == level:
                    best_ask[sym] = next_ask_level(sym, level)
        oactive[j] = 0

    def rest_order(j, sym, side, level, qty):
        idx = sym * LEVELS + level
        oqty[j] = qty
        oactive[j] = 1
        if side == 0:
            prev = bid_tail[idx]
            oprev[j] = prev
            onext[j] = -1
            if prev == -1:
                bid_head[idx] = j
            else:
                onext[prev] = j
            bid_tail[idx] = j
            set_bit(bid_bits, sym, level)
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
            set_bit(ask_bits, sym, level)
            if level < best_ask[sym]:
                best_ask[sym] = level

    def release_hold(j):
        meta = ometa[j]
        sym = meta & 7
        side = (meta >> 3) & 1
        acct = meta >> 12
        q = oqty[j]
        if side == 0:
            hd = ohold[j]
            if hd:
                cash[acct] += hd
                cash_hold[acct] -= hd
                ohold[j] = 0
        else:
            if q:
                k = acct * SYMBOLS + sym
                pos[k] += q
                pos_hold[k] -= q
        oqty[j] = 0

    def reject(reason):
        nonlocal rejected, h
        rejected += 1
        h = mix(h, 1)
        h = mix(h, reason)

    def match_order(in_id, sym, side, acct, limit_level, qty):
        nonlocal fills, volume, notional, fees, stp, h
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
            kmeta = ometa[k]
            kside = (kmeta >> 3) & 1
            kacct = kmeta >> 12
            if kacct == acct:  # self-trade prevention: cancel resting
                remk = oqty[k]
                release_hold(k)
                remove_book(k)
                stp += 1
                h = mix(h, 7)
                h = mix(h, k)
                h = mix(h, remk)
                continue
            kq = oqty[k]
            fill = qty if qty < kq else kq
            tp = price_of(sym, lvl)
            nt = fill * tp
            fee = nt // FEE_DIV
            total = nt + fee
            if side == 0:
                buyer = acct
                seller = kacct
                ohold[in_id] -= total
            else:
                buyer = kacct
                seller = acct
                ohold[k] -= total
            cash_hold[buyer] -= total
            cash[seller] += nt
            cash[FEE] += fee
            fees += fee
            pidx_seller = seller * SYMBOLS + sym
            pidx_buyer = buyer * SYMBOLS + sym
            pos_hold[pidx_seller] -= fill
            pos[pidx_buyer] += fill
            fills += 1
            volume += fill
            notional += nt
            h = mix(h, 8)
            h = mix(h, k)
            h = mix(h, tp)
            h = mix(h, fill)
            h = mix(h, nt)
            h = mix(h, fee)
            h = mix(h, buyer)
            h = mix(h, seller)
            qty -= fill
            kq -= fill
            oqty[k] = kq
            if kq == 0:
                if kside == 0 and ohold[k]:
                    hd = ohold[k]
                    cash[kacct] += hd
                    cash_hold[kacct] -= hd
                    ohold[k] = 0
                remove_book(k)
        oqty[in_id] = qty
        return qty

    for i in range(n):
        h0 = w(i * 2654435761 + 1013904223)
        kind = (h0 >> 16) % 100
        sym = ((w(i * 2246822519 + 37)) >> 16) % SYMBOLS
        side = i & 1
        qty = 1 + (h0 % MAX_QTY)
        level = ((w(i * 1103515245 + 12345)) >> 16) % LEVELS
        acct = ((w(i * 3266489917 + 17)) >> 16) % USERS
        target = -1
        if i > 0:
            target = ((w(i * 1664525 + 1013904223)) >> 16) % i

        if kind < 55:  # NEW_LIMIT
            price = price_of(sym, level)
            if side == 0:
                req = qty * price + (qty * price) // FEE_DIV
                if cash[acct] < req:
                    reject(5)
                else:
                    cash[acct] -= req
                    cash_hold[acct] += req
                    ohold[i] = req
                    ometa[i] = encode_meta(sym, side, level, acct)
                    oqty[i] = qty
                    accepted += 1
                    h = mix(h, 2)
                    h = mix(h, i)
                    h = mix(h, price)
                    h = mix(h, qty)
                    h = mix(h, acct)
                    h = mix(h, sym * 2 + side)
                    rem = match_order(i, sym, side, acct, level, qty)
                    if rem > 0:
                        rest_order(i, sym, side, level, rem)
                    else:
                        release_hold(i)
            else:
                pidx = acct * SYMBOLS + sym
                if pos[pidx] < qty:
                    reject(5)
                else:
                    pos[pidx] -= qty
                    pos_hold[pidx] += qty
                    ohold[i] = 0
                    ometa[i] = encode_meta(sym, side, level, acct)
                    oqty[i] = qty
                    accepted += 1
                    h = mix(h, 2)
                    h = mix(h, i)
                    h = mix(h, price)
                    h = mix(h, qty)
                    h = mix(h, acct)
                    h = mix(h, sym * 2 + side)
                    rem = match_order(i, sym, side, acct, level, qty)
                    if rem > 0:
                        rest_order(i, sym, side, level, rem)
                    else:
                        release_hold(i)
        elif kind < 65:  # MARKET
            if side == 0:
                maxp = price_of(sym, LEVELS - 1)
                req = qty * maxp + (qty * maxp) // FEE_DIV
                if cash[acct] < req:
                    reject(5)
                else:
                    cash[acct] -= req
                    cash_hold[acct] += req
                    ohold[i] = req
                    ometa[i] = encode_meta(sym, side, level, acct)
                    oqty[i] = qty
                    accepted += 1
                    h = mix(h, 3)
                    h = mix(h, i)
                    h = mix(h, qty)
                    h = mix(h, sym * 2 + side)
                    rem = match_order(i, sym, side, acct, LEVELS, qty)
                    if rem > 0:
                        h = mix(h, 9)
                        h = mix(h, i)
                        h = mix(h, rem)
                    release_hold(i)
            else:
                pidx = acct * SYMBOLS + sym
                if pos[pidx] < qty:
                    reject(5)
                else:
                    pos[pidx] -= qty
                    pos_hold[pidx] += qty
                    ohold[i] = 0
                    ometa[i] = encode_meta(sym, side, level, acct)
                    oqty[i] = qty
                    accepted += 1
                    h = mix(h, 3)
                    h = mix(h, i)
                    h = mix(h, qty)
                    h = mix(h, sym * 2 + side)
                    rem = match_order(i, sym, side, acct, -1, qty)
                    if rem > 0:
                        h = mix(h, 9)
                        h = mix(h, i)
                        h = mix(h, rem)
                    release_hold(i)
        elif kind < 80:  # CANCEL
            if target < 0 or oactive[target] == 0:
                reject(2)
            else:
                oldq = oqty[target]
                tmeta = ometa[target]
                tsym = tmeta & 7
                tlevel = (tmeta >> 4) & 255
                olp = price_of(tsym, tlevel)
                release_hold(target)
                remove_book(target)
                cancelled += 1
                h = mix(h, 6)
                h = mix(h, target)
                h = mix(h, oldq)
                h = mix(h, olp)
        elif kind < 90:  # REPLACE
            if target < 0 or oactive[target] == 0:
                reject(3)
            else:
                tmeta = ometa[target]
                tsym = tmeta & 7
                tside = (tmeta >> 3) & 1
                tacct = tmeta >> 12
                oldq = oqty[target]
                oldhold = ohold[target] if tside == 0 else 0
                newp = price_of(tsym, level)
                ok = True
                if tside == 0:
                    req = qty * newp + (qty * newp) // FEE_DIV
                    if cash[tacct] + oldhold < req:
                        ok = False
                else:
                    pidx = tacct * SYMBOLS + tsym
                    if pos[pidx] + oldq < qty:
                        ok = False
                if not ok:
                    reject(4)
                else:
                    release_hold(target)
                    remove_book(target)
                    if tside == 0:
                        cash[tacct] -= req
                        cash_hold[tacct] += req
                        ohold[target] = req
                    else:
                        pidx = tacct * SYMBOLS + tsym
                        pos[pidx] -= qty
                        pos_hold[pidx] += qty
                        ohold[target] = 0
                    ometa[target] = encode_meta(tsym, tside, level, tacct)
                    oqty[target] = qty
                    replaced += 1
                    h = mix(h, 5)
                    h = mix(h, target)
                    h = mix(h, newp)
                    h = mix(h, qty)
                    rem = match_order(target, tsym, tside, tacct, level, qty)
                    if rem > 0:
                        rest_order(target, tsym, tside, level, rem)
                    else:
                        release_hold(target)
        elif kind < 95:  # IOC_LIMIT
            price = price_of(sym, level)
            if side == 0:
                req = qty * price + (qty * price) // FEE_DIV
                if cash[acct] < req:
                    reject(5)
                else:
                    cash[acct] -= req
                    cash_hold[acct] += req
                    ohold[i] = req
                    ometa[i] = encode_meta(sym, side, level, acct)
                    oqty[i] = qty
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
                    release_hold(i)
            else:
                pidx = acct * SYMBOLS + sym
                if pos[pidx] < qty:
                    reject(5)
                else:
                    pos[pidx] -= qty
                    pos_hold[pidx] += qty
                    ohold[i] = 0
                    ometa[i] = encode_meta(sym, side, level, acct)
                    oqty[i] = qty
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
                    release_hold(i)
        else:  # INVALID_NEW
            reject(1)

        md = mix(md, sym + 1)
        md = mix(md, best_bid[sym] + 1)
        md = mix(md, best_ask[sym])

    assert sum(cash) + sum(cash_hold) == USERS * INITIAL_CASH
    assert sum(pos) + sum(pos_hold) == USERS * SYMBOLS * INITIAL_POS
    assert all(x >= 0 for x in cash) and all(x >= 0 for x in cash_hold)
    assert all(x >= 0 for x in pos) and all(x >= 0 for x in pos_hold)

    ledger = H0
    for a in range(ACCOUNTS):
        ledger = mix(ledger, cash[a])
        ledger = mix(ledger, cash_hold[a])
        base = a * SYMBOLS
        for s in range(SYMBOLS):
            ledger = mix(ledger, pos[base + s])
            ledger = mix(ledger, pos_hold[base + s])

    book = H0
    for j in range(n):
        if oactive[j]:
            book = mix(book, j)
            book = mix(book, ometa[j])
            book = mix(book, oqty[j])
            book = mix(book, ohold[j])

    return (
        f"atomic {n} accepted={accepted} rejected={rejected} fills={fills} "
        f"cancelled={cancelled} replaced={replaced} stp={stp} volume={volume} "
        f"notional={notional} fees={fees} md={md} ledger={ledger} book={book} "
        f"checksum={h}"
    )


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    print(run_atomic(n))
