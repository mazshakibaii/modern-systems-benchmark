#include <algorithm>
#include <cinttypes>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <memory>
#include <vector>
#include <sys/mman.h>

namespace {

constexpr uint64_t P = 1099511628211ULL;
constexpr uint64_t H0 = 14695981039346656037ULL;
constexpr uint32_t FNV_PRIME32 = 16777619U;
constexpr uint32_t FNV_OFFSET32 = 2166136261U;

#if defined(__GNUC__) || defined(__clang__)
#define TB_ALWAYS_INLINE inline __attribute__((always_inline))
#else
#define TB_ALWAYS_INLINE inline
#endif

inline uint64_t mix(uint64_t h, uint64_t x) {
    return (h ^ x) * P;
}

template <typename T>
class HugeBuf {
public:
    explicit HugeBuf(uint64_t n) {
        const size_t raw = static_cast<size_t>(n) * sizeof(T);
        bytes_ = (raw + 4095U) & ~size_t(4095U);
        if (bytes_ == 0) return;
        void* p = mmap(nullptr, bytes_, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (p != MAP_FAILED) {
            ptr_ = static_cast<T*>(p);
            mapped_ = true;
#ifdef MADV_HUGEPAGE
            madvise(ptr_, bytes_, MADV_HUGEPAGE);
#endif
        } else {
            ptr_ = static_cast<T*>(std::calloc(bytes_, 1));
            if (!ptr_) {
                std::fprintf(stderr, "allocation failed\n");
                std::exit(1);
            }
        }
    }
    ~HugeBuf() {
        if (!ptr_) return;
        if (mapped_) munmap(ptr_, bytes_);
        else std::free(ptr_);
    }
    HugeBuf(const HugeBuf&) = delete;
    HugeBuf& operator=(const HugeBuf&) = delete;
    T* get() { return ptr_; }
    const T* get() const { return ptr_; }
private:
    T* ptr_ = nullptr;
    size_t bytes_ = 0;
    bool mapped_ = false;
};

inline uint64_t now_ns() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
           static_cast<uint64_t>(ts.tv_nsec);
}

inline void step_mod(uint64_t& s, uint64_t add, uint64_t mod) {
    const uint64_t t = s + add;
    s = (t >= mod) ? (t - mod) : t;
}

inline int64_t opaque_mask(bool b) {
    int64_t m = -static_cast<int64_t>(b);
#if defined(__GNUC__) || defined(__clang__)
    asm("" : "+r"(m));
#endif
    return m;
}

// ---------------------------------------------------------------------------
// match / latency (shared kernel)
// ---------------------------------------------------------------------------
template <bool TIMED, typename NodeT>
uint64_t run_match_impl(uint64_t n, uint64_t* samples, uint64_t* max_sample) {
    constexpr uint32_t LEVELS = 1024;
    constexpr uint64_t BASE_PRICE = 10000;
    constexpr NodeT QTY_MASK = static_cast<NodeT>(127);

    HugeBuf<NodeT> ord(n);
    NodeT* __restrict o = ord.get();

    int32_t bid_head[LEVELS], bid_tail[LEVELS];
    int32_t ask_head[LEVELS], ask_tail[LEVELS];
    for (uint32_t k = 0; k < LEVELS; ++k) {
        bid_head[k] = bid_tail[k] = -1;
        ask_head[k] = ask_tail[k] = -1;
    }

    int32_t best_bid = -1;
    int32_t best_ask = static_cast<int32_t>(LEVELS);
    uint64_t trades = 0;
    uint64_t volume = 0;
    uint64_t notional = 0;
    uint64_t h = H0;
    uint64_t max_seen = 0;

    constexpr uint64_t QTY_MOD = 100ULL * 65536ULL;
    constexpr uint64_t QTY_ADD = 1103515245ULL % QTY_MOD;
    constexpr uint64_t LVL_MASK = (1ULL << 26) - 1ULL;
    constexpr uint64_t LVL_ADD = 2654435761ULL & LVL_MASK;
    uint64_t qty_state = 12345ULL;
    uint64_t lvl_state = 1013904223ULL & LVL_MASK;

    for (uint64_t i = 0; i < n; ++i) {
        uint64_t t0 = 0;
        if constexpr (TIMED) t0 = now_ns();

        uint32_t qty_i = static_cast<uint32_t>(1ULL + (qty_state >> 16));
        step_mod(qty_state, QTY_ADD, QTY_MOD);
        uint32_t level = static_cast<uint32_t>(lvl_state >> 16);
        lvl_state = (lvl_state + LVL_ADD) & LVL_MASK;
        const int32_t idx = static_cast<int32_t>(i);

        if ((i & 1ULL) == 0) {
            // buy
            while (qty_i > 0 && best_ask < static_cast<int32_t>(LEVELS) &&
                   best_ask <= static_cast<int32_t>(level)) {
                const int32_t j = ask_head[best_ask];
                const NodeT node = o[j];
                const uint32_t rest = static_cast<uint32_t>(node & QTY_MASK);
                const int32_t nj = static_cast<int32_t>(node >> 7) - 1;
                const uint32_t fill = qty_i < rest ? qty_i : rest;
                const uint64_t trade_price = BASE_PRICE + static_cast<uint64_t>(best_ask);
                ++trades;
                volume += fill;
                notional += static_cast<uint64_t>(fill) * trade_price;
                h = (h ^ trade_price) * P;
                h = (h ^ static_cast<uint64_t>(fill)) * P;
                qty_i -= fill;
                if (rest == fill) {
                    ask_head[best_ask] = nj;
                    if (nj == -1) {
                        ask_tail[best_ask] = -1;
                        int32_t ba = best_ask + 1;
                        while (ba < static_cast<int32_t>(LEVELS) &&
                               ask_head[ba] == -1) {
                            ++ba;
                        }
                        best_ask = ba;
                    }
                } else {
                    o[j] = (node & ~QTY_MASK) | static_cast<NodeT>(rest - fill);
                }
            }
            if (qty_i > 0) {
                o[idx] = static_cast<NodeT>(qty_i);
                const int32_t tail = bid_tail[level];
                if (tail == -1) {
                    bid_head[level] = idx;
                } else {
                    o[tail] = (o[tail] & QTY_MASK) |
                              (static_cast<NodeT>(idx + 1) << 7);
                }
                bid_tail[level] = idx;
                if (static_cast<int32_t>(level) > best_bid) best_bid = static_cast<int32_t>(level);
            }
        } else {
            // sell
            while (qty_i > 0 && best_bid >= 0 &&
                   best_bid >= static_cast<int32_t>(level)) {
                const int32_t j = bid_head[best_bid];
                const NodeT node = o[j];
                const uint32_t rest = static_cast<uint32_t>(node & QTY_MASK);
                const int32_t nj = static_cast<int32_t>(node >> 7) - 1;
                const uint32_t fill = qty_i < rest ? qty_i : rest;
                const uint64_t trade_price = BASE_PRICE + static_cast<uint64_t>(best_bid);
                ++trades;
                volume += fill;
                notional += static_cast<uint64_t>(fill) * trade_price;
                h = (h ^ trade_price) * P;
                h = (h ^ static_cast<uint64_t>(fill)) * P;
                qty_i -= fill;
                if (rest == fill) {
                    bid_head[best_bid] = nj;
                    if (nj == -1) {
                        bid_tail[best_bid] = -1;
                        int32_t bb = best_bid - 1;
                        while (bb >= 0 && bid_head[bb] == -1) {
                            --bb;
                        }
                        best_bid = bb;
                    }
                } else {
                    o[j] = (node & ~QTY_MASK) | static_cast<NodeT>(rest - fill);
                }
            }
            if (qty_i > 0) {
                o[idx] = static_cast<NodeT>(qty_i);
                const int32_t tail = ask_tail[level];
                if (tail == -1) {
                    ask_head[level] = idx;
                } else {
                    o[tail] = (o[tail] & QTY_MASK) |
                              (static_cast<NodeT>(idx + 1) << 7);
                }
                ask_tail[level] = idx;
                if (static_cast<int32_t>(level) < best_ask) best_ask = static_cast<int32_t>(level);
            }
        }

        if constexpr (TIMED) {
            const uint64_t dt = now_ns() - t0;
            samples[i] = dt;
            if (dt > max_seen) max_seen = dt;
        }
    }
    if constexpr (TIMED) *max_sample = max_seen;

    for (uint32_t level = 0; level < LEVELS; ++level) {
        int32_t j = bid_head[level];
        while (j != -1) {
            const NodeT node = o[j];
            const int32_t nj = static_cast<int32_t>(node >> 7) - 1;
            const uint32_t oq = static_cast<uint32_t>(node & QTY_MASK);
            h = (h ^ 1ULL) * P;
            h = (h ^ static_cast<uint64_t>(level)) * P;
            h = (h ^ static_cast<uint64_t>(j)) * P;
            h = (h ^ static_cast<uint64_t>(oq)) * P;
            j = nj;
        }
    }
    for (uint32_t level = 0; level < LEVELS; ++level) {
        int32_t j = ask_head[level];
        while (j != -1) {
            const NodeT node = o[j];
            const int32_t nj = static_cast<int32_t>(node >> 7) - 1;
            const uint32_t oq = static_cast<uint32_t>(node & QTY_MASK);
            h = (h ^ 2ULL) * P;
            h = (h ^ static_cast<uint64_t>(level)) * P;
            h = (h ^ static_cast<uint64_t>(j)) * P;
            h = (h ^ static_cast<uint64_t>(oq)) * P;
            j = nj;
        }
    }

    if constexpr (!TIMED) {
        std::printf("match %" PRIu64 " trades=%" PRIu64 " volume=%" PRIu64
                    " notional=%" PRIu64 " checksum=%" PRIu64 "\n",
                    n, trades, volume, notional, h);
    }
    return h;
}

void run_match(uint64_t n) {
    if (n <= 33554431ULL) {
        (void)run_match_impl<false, uint32_t>(n, nullptr, nullptr);
    } else {
        (void)run_match_impl<false, uint64_t>(n, nullptr, nullptr);
    }
}

void radix_sort_u64(uint64_t* a, uint64_t* tmp, uint64_t n, uint64_t maxv) {
    if (maxv == 0) return;
    constexpr unsigned BITS = 11;
    constexpr uint32_t RADIX = 1U << BITS;
    constexpr uint64_t MASK = RADIX - 1U;
    int passes = 0;
    for (uint64_t m = maxv; m != 0; m >>= BITS) ++passes;
    std::unique_ptr<uint32_t[]> cnt_storage(new uint32_t[RADIX]);
    uint32_t* count = cnt_storage.get();
    uint64_t* src = a;
    uint64_t* dst = tmp;
    for (int pass = 0; pass < passes; ++pass) {
        const unsigned shift = static_cast<unsigned>(pass * BITS);
        std::memset(count, 0, RADIX * sizeof(uint32_t));
        for (uint64_t i = 0; i < n; ++i) {
            ++count[(src[i] >> shift) & MASK];
        }
        uint32_t sum = 0;
        for (uint32_t k = 0; k < RADIX; ++k) {
            const uint32_t c = count[k];
            count[k] = sum;
            sum += c;
        }
        for (uint64_t i = 0; i < n; ++i) {
            const uint64_t v = src[i];
            dst[count[(v >> shift) & MASK]++] = v;
        }
        uint64_t* t = src;
        src = dst;
        dst = t;
    }
    if (src != a) {
        std::memcpy(a, src, n * sizeof(uint64_t));
    }
}

void run_latency(uint64_t n) {
    HugeBuf<uint64_t> samples(n);
    HugeBuf<uint64_t> tmp(n);
    uint64_t maxv = 0;
    const uint64_t checksum = (n <= 33554431ULL)
        ? run_match_impl<true, uint32_t>(n, samples.get(), &maxv)
        : run_match_impl<true, uint64_t>(n, samples.get(), &maxv);
    radix_sort_u64(samples.get(), tmp.get(), n, maxv);

    uint64_t* s = samples.get();
    const uint64_t i50 = (n * 50ULL + 99ULL) / 100ULL - 1ULL;
    const uint64_t i99 = (n * 99ULL + 99ULL) / 100ULL - 1ULL;
    const uint64_t i999 = (n * 999ULL + 999ULL) / 1000ULL - 1ULL;
    const uint64_t i9999 = (n * 9999ULL + 9999ULL) / 10000ULL - 1ULL;
    std::printf("latency %" PRIu64 " p50_ns=%" PRIu64 " p99_ns=%" PRIu64
                " p999_ns=%" PRIu64 " p9999_ns=%" PRIu64 " checksum=%" PRIu64 "\n",
                n, s[i50], s[i99], s[i999], s[i9999], checksum);
}

// ---------------------------------------------------------------------------
// settle
// ---------------------------------------------------------------------------
void run_settle(uint64_t n) {
    constexpr uint32_t ACCOUNTS = 4096;
    constexpr uint32_t BATCH = 65536;
    constexpr int64_t INITIAL_BALANCE = 1000000000000LL;

    int64_t balances[ACCOUNTS];
    int64_t pending[ACCOUNTS];
    for (uint32_t a = 0; a < ACCOUNTS; ++a) {
        balances[a] = INITIAL_BALANCE;
        pending[a] = 0;
    }

    uint64_t settled_postings = 0;
    uint64_t netted_volume = 0;

    constexpr uint64_t BUY_MASK = (1ULL << 28) - 1ULL;
    constexpr uint64_t BUY_ADD = 2654435761ULL & BUY_MASK;
    constexpr uint64_t SELL_ADD = 2246822519ULL & BUY_MASK;
    constexpr uint64_t AMT_MOD = 1000000ULL * 65536ULL;
    constexpr uint64_t AMT_ADD = 1103515245ULL % AMT_MOD;
    uint64_t buyer_state = 17ULL;
    uint64_t seller_state = 37ULL;
    uint64_t amount_state = 12345ULL;

    uint64_t i = 0;
    while (i < n) {
        const uint64_t end = (n - i < BATCH) ? n : i + BATCH;
        for (; i < end; ++i) {
            uint32_t buyer = static_cast<uint32_t>(buyer_state >> 16);
            uint32_t seller = static_cast<uint32_t>(seller_state >> 16);
            const int64_t amount = static_cast<int64_t>(1ULL + (amount_state >> 16));
            buyer_state = (buyer_state + BUY_ADD) & BUY_MASK;
            seller_state = (seller_state + SELL_ADD) & BUY_MASK;
            step_mod(amount_state, AMT_ADD, AMT_MOD);
            seller = (seller + static_cast<uint32_t>(buyer == seller)) & 4095U;
            pending[buyer] -= amount;
            pending[seller] += amount;
        }
        for (uint32_t a = 0; a < ACCOUNTS; ++a) {
            const int64_t p = pending[a];
            if (p != 0) {
                balances[a] += p;
                if (p > 0) netted_volume += static_cast<uint64_t>(p);
                ++settled_postings;
                pending[a] = 0;
            }
        }
    }

    uint64_t h = H0;
    for (uint32_t a = 0; a < ACCOUNTS; ++a) {
        h = (h ^ static_cast<uint64_t>(balances[a])) * P;
    }

    std::printf("settle %" PRIu64 " postings=%" PRIu64 " netted=%" PRIu64
                " checksum=%" PRIu64 "\n",
                n, settled_postings, netted_volume, h);
}

// ---------------------------------------------------------------------------
// exchange
// ---------------------------------------------------------------------------
class ExchangeEngine {
public:
    static constexpr uint32_t SYMBOLS = 8;
    static constexpr uint32_t LEVELS = 256;
    static constexpr uint32_t ACCOUNTS = 256;
    static constexpr uint64_t MAX_QTY = 1000;
    static constexpr uint64_t MAX_ORDER_NOTIONAL = 100000000ULL;
    static constexpr int64_t ACCOUNT_LIMIT = 1000000000LL;
    static constexpr uint32_t TOTAL_LEVELS = SYMBOLS * LEVELS;
    static constexpr uint32_t QTY_MASK = 1023U;
    static constexpr uint32_t ACTIVE_BIT = 1U << 30;

    struct Order {
        int32_t prev;
        int32_t next;
        uint32_t data; // qty:10 | level:8<<10 | sym:3<<18 | side:1<<21 | acct:8<<22 | active:1<<30
    };
    struct SideLevel {
        int32_t head;
        int32_t tail;
    };

    Order* ord;
    SideLevel book[2][TOTAL_LEVELS];
    int32_t best_bid[SYMBOLS];
    int32_t best_ask[SYMBOLS];
    int64_t open_notional[ACCOUNTS];
    uint64_t accepted = 0, rejected = 0, fills = 0, cancelled = 0;
    uint64_t replaced = 0, stp = 0, volume = 0, notional = 0;
    uint64_t h = H0, md = H0;

    static TB_ALWAYS_INLINE int64_t price_of(uint32_t sym, uint32_t level) {
        return 100000LL + static_cast<int64_t>(sym) * 10000LL +
               static_cast<int64_t>(level);
    }

    void init(Order* orders) {
        ord = orders;
        for (uint32_t idx = 0; idx < TOTAL_LEVELS; ++idx) {
            book[0][idx].head = book[0][idx].tail = -1;
            book[1][idx].head = book[1][idx].tail = -1;
        }
        for (uint32_t s = 0; s < SYMBOLS; ++s) {
            best_bid[s] = -1;
            best_ask[s] = static_cast<int32_t>(LEVELS);
        }
        for (uint32_t a = 0; a < ACCOUNTS; ++a) open_notional[a] = 0;
    }

    TB_ALWAYS_INLINE void remove_resting(int32_t j) {
        Order& o = ord[j];
        const uint32_t meta = o.data;
        const uint32_t sym = (meta >> 18) & 7U;
        const uint32_t side = (meta >> 21) & 1U;
        const uint32_t level = (meta >> 10) & 255U;
        const uint32_t idx = sym * LEVELS + level;
        const int32_t p = o.prev;
        const int32_t q = o.next;
        SideLevel& lv = book[side][idx];
        if (p == -1) lv.head = q;
        else ord[p].next = q;
        if (q == -1) lv.tail = p;
        else ord[q].prev = p;
        if (lv.head == -1) {
            if (side == 0) {
                int32_t bb = best_bid[sym];
                if (bb == static_cast<int32_t>(level)) {
                    --bb;
                    while (bb >= 0 &&
                           book[0][sym * LEVELS + static_cast<uint32_t>(bb)].head == -1) {
                        --bb;
                    }
                    best_bid[sym] = bb;
                }
            } else {
                int32_t ba = best_ask[sym];
                if (ba == static_cast<int32_t>(level)) {
                    ++ba;
                    while (ba < static_cast<int32_t>(LEVELS) &&
                           book[1][sym * LEVELS + static_cast<uint32_t>(ba)].head == -1) {
                        ++ba;
                    }
                    best_ask[sym] = ba;
                }
            }
        }
        o.data = meta & ~ACTIVE_BIT;
    }

    TB_ALWAYS_INLINE void rest_order(int32_t j, uint32_t sym, uint32_t side, uint32_t acct,
                           uint32_t level, uint32_t qty) {
        Order& o = ord[j];
        const uint32_t idx = sym * LEVELS + level;
        SideLevel& lv = book[side][idx];
        o.data = qty | (level << 10) | (sym << 18) | (side << 21) |
                 (acct << 22) | ACTIVE_BIT;
        const int32_t prev = lv.tail;
        o.prev = prev;
        o.next = -1;
        if (prev == -1) lv.head = j;
        else ord[prev].next = j;
        lv.tail = j;
        if (side == 0) {
            if (static_cast<int32_t>(level) > best_bid[sym]) {
                best_bid[sym] = static_cast<int32_t>(level);
            }
        } else {
            if (static_cast<int32_t>(level) < best_ask[sym]) {
                best_ask[sym] = static_cast<int32_t>(level);
            }
        }
        open_notional[acct] += static_cast<int64_t>(qty) * price_of(sym, level);
    }

    TB_ALWAYS_INLINE void reject(uint64_t reason) {
        ++rejected;
        h = mix(h, 1);
        h = mix(h, reason);
    }

    TB_ALWAYS_INLINE uint32_t match_order(uint32_t sym, uint32_t side, uint32_t acct,
                                int32_t limit_level, uint32_t qty) {
        const uint32_t base = sym * LEVELS;
        if (side == 0) {
            while (qty > 0) {
                const int32_t lvl = best_ask[sym];
                if (lvl >= static_cast<int32_t>(LEVELS) || lvl > limit_level) break;
                const uint32_t idx = base + static_cast<uint32_t>(lvl);
                SideLevel& lv = book[1][idx];
                const int32_t k = lv.head;
                Order& ko = ord[k];
                const uint32_t meta = ko.data;
                const uint32_t kacct = (meta >> 22) & 255U;
                if (kacct == acct) {
                    const uint32_t rem = meta & QTY_MASK;
                    const int64_t price = price_of(sym, static_cast<uint32_t>(lvl));
                    const int32_t nxt = ko.next;
                    lv.head = nxt;
                    if (nxt == -1) {
                        lv.tail = -1;
                        int32_t ba = lvl + 1;
                        while (ba < static_cast<int32_t>(LEVELS) &&
                               book[1][base + static_cast<uint32_t>(ba)].head == -1) {
                            ++ba;
                        }
                        best_ask[sym] = ba;
                    } else {
                        ord[nxt].prev = -1;
                    }
                    ko.data = meta & ~(ACTIVE_BIT | QTY_MASK);
                    open_notional[acct] -= static_cast<int64_t>(rem) * price;
                    ++stp;
                    h = mix(h, 7);
                    h = mix(h, static_cast<uint64_t>(k));
                    h = mix(h, static_cast<uint64_t>(rem));
                    continue;
                }
                const uint32_t rest = meta & QTY_MASK;
                const uint32_t fill = qty < rest ? qty : rest;
                const int64_t price = price_of(sym, static_cast<uint32_t>(lvl));
                ++fills;
                volume += fill;
                notional += static_cast<uint64_t>(fill) * static_cast<uint64_t>(price);
                h = mix(h, 8);
                h = mix(h, static_cast<uint64_t>(k));
                h = mix(h, static_cast<uint64_t>(price));
                h = mix(h, static_cast<uint64_t>(fill));
                qty -= fill;
                open_notional[kacct] -= static_cast<int64_t>(fill) * price;
                if (rest == fill) {
                    const int32_t nxt = ko.next;
                    lv.head = nxt;
                    if (nxt == -1) {
                        lv.tail = -1;
                        int32_t ba = lvl + 1;
                        while (ba < static_cast<int32_t>(LEVELS) &&
                               book[1][base + static_cast<uint32_t>(ba)].head == -1) {
                            ++ba;
                        }
                        best_ask[sym] = ba;
                    } else {
                        ord[nxt].prev = -1;
                    }
                    ko.data = meta & ~(ACTIVE_BIT | QTY_MASK);
                } else {
                    ko.data = (meta & ~QTY_MASK) | (rest - fill);
                }
            }
        } else {
            while (qty > 0) {
                const int32_t lvl = best_bid[sym];
                if (lvl < 0 || lvl < limit_level) break;
                const uint32_t idx = base + static_cast<uint32_t>(lvl);
                SideLevel& lv = book[0][idx];
                const int32_t k = lv.head;
                Order& ko = ord[k];
                const uint32_t meta = ko.data;
                const uint32_t kacct = (meta >> 22) & 255U;
                if (kacct == acct) {
                    const uint32_t rem = meta & QTY_MASK;
                    const int64_t price = price_of(sym, static_cast<uint32_t>(lvl));
                    const int32_t nxt = ko.next;
                    lv.head = nxt;
                    if (nxt == -1) {
                        lv.tail = -1;
                        int32_t bb = lvl - 1;
                        while (bb >= 0 &&
                               book[0][base + static_cast<uint32_t>(bb)].head == -1) {
                            --bb;
                        }
                        best_bid[sym] = bb;
                    } else {
                        ord[nxt].prev = -1;
                    }
                    ko.data = meta & ~(ACTIVE_BIT | QTY_MASK);
                    open_notional[acct] -= static_cast<int64_t>(rem) * price;
                    ++stp;
                    h = mix(h, 7);
                    h = mix(h, static_cast<uint64_t>(k));
                    h = mix(h, static_cast<uint64_t>(rem));
                    continue;
                }
                const uint32_t rest = meta & QTY_MASK;
                const uint32_t fill = qty < rest ? qty : rest;
                const int64_t price = price_of(sym, static_cast<uint32_t>(lvl));
                ++fills;
                volume += fill;
                notional += static_cast<uint64_t>(fill) * static_cast<uint64_t>(price);
                h = mix(h, 8);
                h = mix(h, static_cast<uint64_t>(k));
                h = mix(h, static_cast<uint64_t>(price));
                h = mix(h, static_cast<uint64_t>(fill));
                qty -= fill;
                open_notional[kacct] -= static_cast<int64_t>(fill) * price;
                if (rest == fill) {
                    const int32_t nxt = ko.next;
                    lv.head = nxt;
                    if (nxt == -1) {
                        lv.tail = -1;
                        int32_t bb = lvl - 1;
                        while (bb >= 0 &&
                               book[0][base + static_cast<uint32_t>(bb)].head == -1) {
                            --bb;
                        }
                        best_bid[sym] = bb;
                    } else {
                        ord[nxt].prev = -1;
                    }
                    ko.data = meta & ~(ACTIVE_BIT | QTY_MASK);
                } else {
                    ko.data = (meta & ~QTY_MASK) | (rest - fill);
                }
            }
        }
        return qty;
    }

    void run(uint64_t n) {
        HugeBuf<Order> orders(n);
        init(orders.get());

        constexpr uint64_t KIND_M = 100ULL * 65536ULL;
        constexpr uint64_t KIND_ADD = 2654435761ULL % KIND_M;
        constexpr uint64_t KIND_INIT = 1013904223ULL % KIND_M;
        constexpr uint64_t SYM_MASK = (1ULL << 19) - 1ULL;
        constexpr uint64_t SYM_ADD = 2246822519ULL & SYM_MASK;
        constexpr uint64_t LVL_MASK = (1ULL << 24) - 1ULL;
        constexpr uint64_t LVL_ADD = 1103515245ULL & LVL_MASK;
        constexpr uint64_t ACCT_MASK = (1ULL << 24) - 1ULL;
        constexpr uint64_t ACCT_ADD = 3266489917ULL & ACCT_MASK;
        uint64_t s_kind = KIND_INIT;
        uint64_t s_qty_mod = 1013904223ULL % 1000ULL;
        uint64_t s_sym = 37ULL & SYM_MASK;
        uint64_t s_level = 12345ULL & LVL_MASK;
        uint64_t s_acct = 17ULL & ACCT_MASK;
        uint64_t s_target = 1013904223ULL;

        for (uint64_t i = 0; i < n; ++i) {
            const uint64_t kind = s_kind >> 16;
            const uint64_t qty64 = 1ULL + s_qty_mod;
            const uint32_t sym = static_cast<uint32_t>(s_sym >> 16);
            const uint32_t side = static_cast<uint32_t>(i & 1ULL);

            const int32_t oi = static_cast<int32_t>(i);
            ord[oi].data = 0; // inactive unless this order rests

            if (kind < 55) {
                // NEW_LIMIT
                const uint32_t level = static_cast<uint32_t>(s_level >> 16);
                const uint32_t acct = static_cast<uint32_t>(s_acct >> 16);
                if (qty64 < 1 || qty64 > MAX_QTY || level >= LEVELS || acct >= ACCOUNTS) {
                    reject(1);
                } else {
                    const uint64_t qty = qty64;
                    const int64_t price = price_of(sym, level);
                    const uint64_t order_notional =
                        qty * static_cast<uint64_t>(price);
                    if (order_notional > MAX_ORDER_NOTIONAL ||
                        open_notional[acct] + static_cast<int64_t>(order_notional) >
                            ACCOUNT_LIMIT) {
                        reject(5);
                    } else {
                        ++accepted;
                        h = mix(h, 2);
                        h = mix(h, i);
                        h = mix(h, static_cast<uint64_t>(price));
                        h = mix(h, qty);
                        h = mix(h, acct);
                        h = mix(h, static_cast<uint64_t>(sym * 2 + side));
                        const uint32_t rem = match_order(
                            sym, side, acct, static_cast<int32_t>(level),
                            static_cast<uint32_t>(qty));
                        if (rem > 0) {
                            rest_order(oi, sym, side, acct, level, rem);
                        }
                    }
                }
            } else if (kind < 65) {
                // MARKET
                const uint32_t acct = static_cast<uint32_t>(s_acct >> 16);
                ++accepted;
                h = mix(h, 3);
                h = mix(h, i);
                h = mix(h, qty64);
                h = mix(h, static_cast<uint64_t>(sym * 2 + side));
                const int32_t lim = (side == 0) ? static_cast<int32_t>(LEVELS) : -1;
                const uint32_t rem = match_order(
                    sym, side, acct, lim, static_cast<uint32_t>(qty64));
                if (rem > 0) {
                    h = mix(h, 9);
                    h = mix(h, i);
                    h = mix(h, static_cast<uint64_t>(rem));
                }
            } else if (kind < 80) {
                // CANCEL
                const int64_t target =
                    (i > 0) ? static_cast<int64_t>((s_target >> 16) % i) : -1;
                if (target < 0 ||
                    (ord[static_cast<uint32_t>(target)].data & ACTIVE_BIT) == 0) {
                    reject(2);
                } else {
                    const int32_t k = static_cast<int32_t>(target);
                    Order& ko = ord[k];
                    const uint32_t meta = ko.data;
                    const uint32_t oldq = meta & QTY_MASK;
                    const uint32_t osym = (meta >> 18) & 7U;
                    const uint32_t olevel = (meta >> 10) & 255U;
                    const uint32_t oldacct = (meta >> 22) & 255U;
                    const int64_t oldp = price_of(osym, olevel);
                    remove_resting(k);
                    ko.data = 0;
                    open_notional[oldacct] -= static_cast<int64_t>(oldq) * oldp;
                    ++cancelled;
                    h = mix(h, 6);
                    h = mix(h, static_cast<uint64_t>(k));
                    h = mix(h, static_cast<uint64_t>(oldq));
                    h = mix(h, static_cast<uint64_t>(oldp));
                }
            } else if (kind < 90) {
                // REPLACE
                const uint32_t level = static_cast<uint32_t>(s_level >> 16);
                const int64_t target =
                    (i > 0) ? static_cast<int64_t>((s_target >> 16) % i) : -1;
                if (target < 0 ||
                    (ord[static_cast<uint32_t>(target)].data & ACTIVE_BIT) == 0) {
                    reject(3);
                } else {
                    const int32_t k = static_cast<int32_t>(target);
                    Order& ko = ord[k];
                    const uint32_t meta = ko.data;
                    const uint32_t oldq = meta & QTY_MASK;
                    const uint32_t base_sym = (meta >> 18) & 7U;
                    const uint32_t base_side = (meta >> 21) & 1U;
                    const uint32_t oldacct = (meta >> 22) & 255U;
                    const uint32_t oldlevel = (meta >> 10) & 255U;
                    const int64_t oldp = price_of(base_sym, oldlevel);
                    const int64_t new_price = price_of(base_sym, level);
                    const int64_t base_open =
                        open_notional[oldacct] - static_cast<int64_t>(oldq) * oldp;
                    const uint64_t new_notional =
                        qty64 * static_cast<uint64_t>(new_price);
                    if (new_notional > MAX_ORDER_NOTIONAL ||
                        base_open + static_cast<int64_t>(new_notional) > ACCOUNT_LIMIT) {
                        reject(4);
                    } else {
                        remove_resting(k);
                        ko.data = 0;
                        open_notional[oldacct] = base_open;
                        ++replaced;
                        h = mix(h, 5);
                        h = mix(h, static_cast<uint64_t>(k));
                        h = mix(h, static_cast<uint64_t>(new_price));
                        h = mix(h, qty64);
                        const uint32_t rem = match_order(
                            base_sym, base_side, oldacct,
                            static_cast<int32_t>(level),
                            static_cast<uint32_t>(qty64));
                        if (rem > 0) {
                            rest_order(k, base_sym, base_side, oldacct, level, rem);
                        }
                    }
                }
            } else if (kind < 95) {
                // IOC_LIMIT
                const uint32_t level = static_cast<uint32_t>(s_level >> 16);
                const uint32_t acct = static_cast<uint32_t>(s_acct >> 16);
                const int64_t price = price_of(sym, level);
                const uint64_t order_notional =
                    qty64 * static_cast<uint64_t>(price);
                if (order_notional > MAX_ORDER_NOTIONAL ||
                    open_notional[acct] + static_cast<int64_t>(order_notional) >
                        ACCOUNT_LIMIT) {
                    reject(5);
                } else {
                    ++accepted;
                    h = mix(h, 4);
                    h = mix(h, i);
                    h = mix(h, static_cast<uint64_t>(price));
                    h = mix(h, qty64);
                    h = mix(h, acct);
                    h = mix(h, static_cast<uint64_t>(sym * 2 + side));
                    const uint32_t rem = match_order(
                        sym, side, acct, static_cast<int32_t>(level),
                        static_cast<uint32_t>(qty64));
                    if (rem > 0) {
                        h = mix(h, 9);
                        h = mix(h, i);
                        h = mix(h, static_cast<uint64_t>(rem));
                    }
                }
            } else {
                // INVALID_NEW
                reject(1);
            }

            step_mod(s_kind, KIND_ADD, KIND_M);
            s_qty_mod += 2654435761ULL % 1000ULL;
            if (s_qty_mod >= 1000ULL) s_qty_mod -= 1000ULL;
            s_sym = (s_sym + SYM_ADD) & SYM_MASK;
            s_level = (s_level + LVL_ADD) & LVL_MASK;
            s_acct = (s_acct + ACCT_ADD) & ACCT_MASK;
            s_target += 1664525ULL;

            md = mix(md, static_cast<uint64_t>(sym) + 1ULL);
            md = mix(md, static_cast<uint64_t>(best_bid[sym] + 1));
            md = mix(md, static_cast<uint64_t>(best_ask[sym]));
        }

        std::printf("exchange %" PRIu64 " accepted=%" PRIu64 " rejected=%" PRIu64
                    " fills=%" PRIu64 " cancelled=%" PRIu64 " replaced=%" PRIu64
                    " stp=%" PRIu64 " volume=%" PRIu64 " notional=%" PRIu64
                    " md=%" PRIu64 " checksum=%" PRIu64 "\n",
                    n, accepted, rejected, fills, cancelled, replaced, stp,
                    volume, notional, md, h);
    }
};

void run_exchange(uint64_t n) {
    ExchangeEngine eng;
    eng.run(n);
}

// ---------------------------------------------------------------------------
// parse
// ---------------------------------------------------------------------------
struct ParseGen {
    uint64_t s_sym = 0;
    uint64_t s_price = 0;
    uint64_t s_qty = 0;
    uint64_t s_acct = 0;
    uint32_t c5 = 0, c13 = 0, c17 = 0, c19 = 0, c10 = 0;

    inline void gen(uint64_t i, uint32_t r[5], bool& corrupt) {
        uint32_t typ = (c5 == 0) ? 2U : 1U;
        if (c13 == 12) typ = 0;
        const uint32_t side = static_cast<uint32_t>(i & 1ULL);
        const uint32_t sym = static_cast<uint32_t>((s_sym >> 16) & 7ULL);
        const uint32_t oid = static_cast<uint32_t>(i);
        uint32_t price = 100000U + sym * 10000U +
                         static_cast<uint32_t>((s_price >> 16) & 255ULL);
        if (c19 == 18) price = 0;
        uint32_t qty = 1U + static_cast<uint32_t>(s_qty >> 16);
        if (c17 == 16) qty = 0;
        corrupt = (c10 == 9);
        r[0] = typ | (side << 8) | (sym << 16);
        r[1] = oid;
        r[2] = price;
        r[3] = qty;
        r[4] = static_cast<uint32_t>((s_acct >> 16) & 255ULL);

        s_sym += 2654435761ULL;
        s_price += 1103515245ULL;
        step_mod(s_qty, 3266489917ULL % (1000ULL * 65536ULL), 1000ULL * 65536ULL);
        s_acct += 2246822519ULL;
        if (++c5 == 5) c5 = 0;
        if (++c13 == 13) c13 = 0;
        if (++c17 == 17) c17 = 0;
        if (++c19 == 19) c19 = 0;
        if (++c10 == 10) c10 = 0;
    }
};

struct FnvWords {
    uint32_t w0, w1, w2, w3, w4;
    inline uint32_t scalar() const {
        uint32_t c = FNV_OFFSET32;
        c = (c ^ (w0 & 255U)) * FNV_PRIME32;
        c = (c ^ ((w0 >> 8) & 255U)) * FNV_PRIME32;
        c = (c ^ ((w0 >> 16) & 255U)) * FNV_PRIME32;
        c = (c ^ (w0 >> 24)) * FNV_PRIME32;
        c = (c ^ (w1 & 255U)) * FNV_PRIME32;
        c = (c ^ ((w1 >> 8) & 255U)) * FNV_PRIME32;
        c = (c ^ ((w1 >> 16) & 255U)) * FNV_PRIME32;
        c = (c ^ (w1 >> 24)) * FNV_PRIME32;
        c = (c ^ (w2 & 255U)) * FNV_PRIME32;
        c = (c ^ ((w2 >> 8) & 255U)) * FNV_PRIME32;
        c = (c ^ ((w2 >> 16) & 255U)) * FNV_PRIME32;
        c = (c ^ (w2 >> 24)) * FNV_PRIME32;
        c = (c ^ (w3 & 255U)) * FNV_PRIME32;
        c = (c ^ ((w3 >> 8) & 255U)) * FNV_PRIME32;
        c = (c ^ ((w3 >> 16) & 255U)) * FNV_PRIME32;
        c = (c ^ (w3 >> 24)) * FNV_PRIME32;
        c = (c ^ (w4 & 255U)) * FNV_PRIME32;
        c = (c ^ ((w4 >> 8) & 255U)) * FNV_PRIME32;
        c = (c ^ ((w4 >> 16) & 255U)) * FNV_PRIME32;
        c = (c ^ (w4 >> 24)) * FNV_PRIME32;
        return c;
    }
};

#define FNV4_STEP(X0, X1, X2, X3, SH)                     \
    do {                                                  \
        c0 = (c0 ^ (((X0) >> (SH)) & 255U)) * FNV_PRIME32; \
        c1 = (c1 ^ (((X1) >> (SH)) & 255U)) * FNV_PRIME32; \
        c2 = (c2 ^ (((X2) >> (SH)) & 255U)) * FNV_PRIME32; \
        c3 = (c3 ^ (((X3) >> (SH)) & 255U)) * FNV_PRIME32; \
    } while (0)

void run_parse(uint64_t n) {
    HugeBuf<uint32_t> storage(n * 6ULL);
    uint32_t* __restrict buf = storage.get();

    ParseGen pg;
    uint64_t i = 0;
    for (; i + 4 <= n; i += 4) {
        uint32_t r0[6], r1[6], r2[6], r3[6];
        bool f0, f1, f2, f3;
        pg.gen(i, r0, f0);
        pg.gen(i + 1, r1, f1);
        pg.gen(i + 2, r2, f2);
        pg.gen(i + 3, r3, f3);

        uint32_t c0 = FNV_OFFSET32, c1 = FNV_OFFSET32;
        uint32_t c2 = FNV_OFFSET32, c3 = FNV_OFFSET32;
        for (int k = 0; k < 5; ++k) {
            const uint32_t x0 = r0[k], x1 = r1[k], x2 = r2[k], x3 = r3[k];
            FNV4_STEP(x0, x1, x2, x3, 0);
            FNV4_STEP(x0, x1, x2, x3, 8);
            FNV4_STEP(x0, x1, x2, x3, 16);
            FNV4_STEP(x0, x1, x2, x3, 24);
        }
        if (f0) ++c0;
        if (f1) ++c1;
        if (f2) ++c2;
        if (f3) ++c3;
        r0[5] = c0;
        r1[5] = c1;
        r2[5] = c2;
        r3[5] = c3;
        uint32_t* m = buf + i * 6ULL;
        for (int k = 0; k < 6; ++k) {
            m[k] = r0[k];
            m[6 + k] = r1[k];
            m[12 + k] = r2[k];
            m[18 + k] = r3[k];
        }
    }
    for (; i < n; ++i) {
        uint32_t r[5];
        bool f;
        pg.gen(i, r, f);
        FnvWords fw{r[0], r[1], r[2], r[3], r[4]};
        uint32_t c = fw.scalar();
        if (f) ++c;
        uint32_t* m = buf + i * 6ULL;
        m[0] = r[0];
        m[1] = r[1];
        m[2] = r[2];
        m[3] = r[3];
        m[4] = r[4];
        m[5] = c;
    }

    uint64_t accepted = 0, rejected = 0, newc = 0, cancelc = 0;
    uint64_t h = H0;

    auto process = [&](const uint32_t* m, uint32_t c) {
        const uint32_t w0 = m[0];
        const uint32_t typ = w0 & 255U;
        const uint32_t side = (w0 >> 8) & 255U;
        const uint32_t sym = (w0 >> 16) & 255U;
        const uint32_t oid = m[1];
        const uint32_t price = m[2];
        const uint32_t qty = m[3];
        const uint32_t acct = m[4];
        const uint32_t stored = m[5];
        const bool ok = (c == stored && (typ == 1 || typ == 2) && side <= 1 &&
                         sym < 8 && acct < 256 && qty >= 1 && qty <= 1000 &&
                         price >= 100000U && price <= 170255U);
        if (!ok) {
            ++rejected;
            return;
        }
        ++accepted;
        if (typ == 1) ++newc;
        else ++cancelc;
        h = mix(h, typ);
        h = mix(h, side);
        h = mix(h, sym);
        h = mix(h, acct);
        h = mix(h, oid);
        h = mix(h, price);
        h = mix(h, qty);
    };

    i = 0;
    for (; i + 4 <= n; i += 4) {
        const uint32_t* m0 = buf + i * 6ULL;
        const uint32_t* m1 = m0 + 6;
        const uint32_t* m2 = m0 + 12;
        const uint32_t* m3 = m0 + 18;
        uint32_t c0 = FNV_OFFSET32, c1 = FNV_OFFSET32;
        uint32_t c2 = FNV_OFFSET32, c3 = FNV_OFFSET32;
        for (int k = 0; k < 5; ++k) {
            const uint32_t x0 = m0[k], x1 = m1[k], x2 = m2[k], x3 = m3[k];
            FNV4_STEP(x0, x1, x2, x3, 0);
            FNV4_STEP(x0, x1, x2, x3, 8);
            FNV4_STEP(x0, x1, x2, x3, 16);
            FNV4_STEP(x0, x1, x2, x3, 24);
        }
        process(m0, c0);
        process(m1, c1);
        process(m2, c2);
        process(m3, c3);
    }
    for (; i < n; ++i) {
        const uint32_t* m = buf + i * 6ULL;
        FnvWords fw{m[0], m[1], m[2], m[3], m[4]};
        process(m, fw.scalar());
    }

    std::printf("parse %" PRIu64 " accepted=%" PRIu64 " rejected=%" PRIu64
                " new=%" PRIu64 " cancel=%" PRIu64 " checksum=%" PRIu64 "\n",
                n, accepted, rejected, newc, cancelc, h);
}

#undef FNV4_STEP

// ---------------------------------------------------------------------------
// settle2
// ---------------------------------------------------------------------------
void run_settle2(uint64_t n) {
    constexpr uint32_t ACCOUNTS = 4096;
    constexpr uint32_t FEE = 4095;
    constexpr uint64_t USERS = 4095;
    constexpr uint64_t BATCH = 65536;
    constexpr int64_t INITIAL_BALANCE = 1000000LL;

    struct Account {
        int64_t balance;
        int64_t pending;
    };
    Account acct[ACCOUNTS];
    for (uint32_t a = 0; a < ACCOUNTS; ++a) {
        acct[a].balance = INITIAL_BALANCE;
        acct[a].pending = 0;
    }
    HugeBuf<uint8_t> seen_owner(n);
    uint8_t* __restrict seenp = seen_owner.get();

    uint64_t duplicates = 0, insufficient = 0, selfx = 0;
    uint64_t postings = 0, netted = 0;

    constexpr uint64_t BUY_MOD = USERS * 65536ULL;
    constexpr uint64_t BUY_ADD = 2654435761ULL % BUY_MOD;
    constexpr uint64_t SELL_ADD = 2246822519ULL % BUY_MOD;
    constexpr uint64_t AMT_MOD = 1000000ULL * 65536ULL;
    constexpr uint64_t AMT_ADD = 1103515245ULL % AMT_MOD;
    uint64_t buyer_state = 17ULL;
    uint64_t seller_state = 37ULL;
    uint64_t amount_state = 12345ULL;
    uint32_t mod23 = 0;

    for (uint64_t start = 0; start < n; start += BATCH) {
        const uint64_t end = (n - start < BATCH) ? n : start + BATCH;
        for (uint64_t i = start; i < end; ++i) {
            const uint64_t txn_id = (mod23 == 22 && i > 0) ? (i - 1ULL) : i;
            ++mod23;
            if (mod23 == 23) mod23 = 0;
            const bool dup = (seenp[txn_id] != 0);
            if (dup) {
                ++duplicates;
            } else {
                seenp[txn_id] = 1;
                const uint32_t buyer = static_cast<uint32_t>(buyer_state >> 16);
                const uint32_t seller = static_cast<uint32_t>(seller_state >> 16);
                const int64_t amount = static_cast<int64_t>(1ULL + (amount_state >> 16));
                const bool notself = (buyer != seller);
                const uint32_t amount32 = static_cast<uint32_t>(amount);
                const int64_t fee = static_cast<int64_t>(amount32 / 1000U);
                const int64_t total = amount + fee;
                Account& ba = acct[buyer];
                const int64_t avail = ba.balance + ba.pending;
                const bool ok = notself && (avail >= total);
                if (!notself) ++selfx;
                insufficient += static_cast<uint64_t>(notself && !ok);
                const int64_t mask = opaque_mask(ok);
                ba.pending -= total & mask;
                acct[seller].pending += amount & mask;
                acct[FEE].pending += fee & mask;
            }
            step_mod(buyer_state, BUY_ADD, BUY_MOD);
            step_mod(seller_state, SELL_ADD, BUY_MOD);
            step_mod(amount_state, AMT_ADD, AMT_MOD);
        }
        for (uint32_t a = 0; a < ACCOUNTS; ++a) {
            const int64_t p = acct[a].pending;
            if (p != 0) {
                acct[a].balance += p;
                if (p > 0) netted += static_cast<uint64_t>(p);
                ++postings;
                acct[a].pending = 0;
            }
        }
    }

    uint64_t h = H0;
    for (uint32_t a = 0; a < ACCOUNTS; ++a) {
        h = mix(h, static_cast<uint64_t>(acct[a].balance));
    }
    const uint64_t rejected = duplicates + insufficient + selfx;
    const uint64_t accepted = n - rejected;

    std::printf("settle2 %" PRIu64 " accepted=%" PRIu64 " rejected=%" PRIu64
                " duplicates=%" PRIu64 " insufficient=%" PRIu64 " self=%" PRIu64
                " postings=%" PRIu64 " netted=%" PRIu64 " checksum=%" PRIu64 "\n",
                n, accepted, rejected, duplicates, insufficient, selfx,
                postings, netted, h);
}

bool parse_u64(const char* s, uint64_t& out) {
    if (!s || !*s) return false;
    char* end = nullptr;
    errno = 0;
    unsigned long long v = std::strtoull(s, &end, 10);
    if (errno != 0 || !end || *end != '\0') return false;
    out = static_cast<uint64_t>(v);
    return true;
}

} // namespace

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "usage: tradebench <match|settle|exchange|latency|parse|settle2> [N]\n");
        return 2;
    }
    const char* cmd = argv[1];
    uint64_t default_n = 5000000ULL;
    if (std::strcmp(cmd, "exchange") == 0 || std::strcmp(cmd, "latency") == 0 ||
        std::strcmp(cmd, "parse") == 0) {
        default_n = 1000000ULL;
    }
    uint64_t n = default_n;
    if (argc >= 3 && !parse_u64(argv[2], n)) {
        std::fprintf(stderr, "invalid N: %s\n", argv[2]);
        return 2;
    }
    if (std::strcmp(cmd, "match") == 0) {
        run_match(n);
    } else if (std::strcmp(cmd, "settle") == 0) {
        run_settle(n);
    } else if (std::strcmp(cmd, "exchange") == 0) {
        run_exchange(n);
    } else if (std::strcmp(cmd, "latency") == 0) {
        run_latency(n);
    } else if (std::strcmp(cmd, "parse") == 0) {
        run_parse(n);
    } else if (std::strcmp(cmd, "settle2") == 0) {
        run_settle2(n);
    } else {
        std::fprintf(stderr, "unknown command: %s\n", cmd);
        return 2;
    }
    return 0;
}
