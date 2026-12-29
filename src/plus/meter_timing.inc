static OPTIONS double freshHz(unsigned k)
{
    if (!S(uint8_t, k ? 0x102 : 0x3e))
        return 0;
    return VU(k, READING_STATE) == 1 && sampleId[k] == lastMeter ? FREQ(k) : -1;
}

/* A short capture may contain just one plateau of a slow waveform.
   Distinguish that case from a stable DC input. Use only a significant
   AC component or repeated level changes among fresh meter groups. */
static __attribute__((noinline, section(".trigger_code"))) int recentSwings(unsigned k, double threshold)
{
    if (used[k] < 6) return 0;
    double v = VD(k, 32);
    unsigned jumps = 0;
    for (unsigned j = 2; j <= 6; ++j) {
        double old = HISTORY[k].dc[(head[k]-j)&127];
        jumps += __builtin_fabs(old-v) > threshold;
        v = old;
    }
    return jumps >= 3;
}

static OPTIONS int needLonger(unsigned k)
{
    if (S(uint8_t, 0x27a) || !S(uint8_t, 0x3e + 196*k) ||
        S(uint8_t, 0x2a7) < 32 || FREQ(k) > 0)
        return 0;
    double threshold = S(unsigned, 0x50 + 192*k)*5e-7;
    if (VD(k, 48) > threshold) return 1;
    return recentSwings(k, threshold);
}

static unsigned __attribute__((noinline))
meterCandidate(unsigned tb, unsigned saved, double fastest, double slowest)
{
    if (tb < 32 && fastest && needLonger(FREQ(0) > 0)) return 32;
    /* Ten horizontal divisions, time/div in ps. Aim for at least eight
       periods, fall back below four. A valid slow input still counts
       when the second channel lacks a period. */
    /* Four cycles of 10 Hz do not fit even at the 20 ms/div limit.
       Do not return to a shorter saved range and lose the slow input. */
    if (saved && tb < 32 && (!fastest ||
        (unsigned)(S(uint64_t, 0xbd0 + tb * 8) >> 4) * slowest < 2.5e10))
        return R(unsigned, 0x4305dc98) ? 32 : saved - 1;
    unsigned rate = (unsigned)(S(uint64_t, 0x530) >> 10);
    if (!rate || fastest * 125 <= rate)
        return tb;
    unsigned next = 19;
    while (next < tb && (unsigned)(S(uint64_t, 0xbd0 + next * 8) >> 4) * slowest < 5e10)
        ++next;
    if (next >= tb || next < S(uint8_t, 0x2a8) || next > S(uint8_t, 0x2a7))
        return tb;
    return next;
}

/* A narrow PWM pulse may fall between samples at 20 ms/div. In that
   case neither edge forms a reliable period. Allow a faster acquisition
   only if three disjoint windows show a dense, repeating two-level
   pattern. The return value sizes a preview and is never a reading. */
static __attribute__((noinline)) unsigned meterPreview(unsigned k, unsigned rate)
{
    unsigned n = S(unsigned, 0x454), start = S(unsigned, 0x2c4);
    unsigned hi = S(unsigned, 0xb28 + 28*k), lo = S(unsigned, 0xb2c + 28*k);
    if (n < 192 || n > 47504 || start > 201000-n || !S(uint16_t, 0x550) ||
        hi >= 499 || lo < 4 || hi <= lo || hi-lo < 8 ||
        !S(unsigned, 0x50 + 192*k) || S(unsigned, 0x54 + 192*k) ||
        S(unsigned, 0x60 + 192*k) > 503 ||
        S(unsigned, 0xe0 + 192*k) != 32 || S(unsigned, 0x1bc + 168*k) != 6 ||
        S(unsigned, 0x1c0 + 168*k) != 64 || S(uint16_t, 0x20) != 63)
        return 0;
    const uint16_t *p = (const uint16_t *)(0x42ac7cf4u + 402000*k) + start;
    unsigned low = lo*64 + (hi-lo)*16, high = hi*64 - (hi-lo)*16;
    unsigned lags = (1u << 17) - 4, least = 64;
    for (unsigned j = 0; j < 3; ++j) {
        const uint16_t *q = p + j*(n-64)/2;
        unsigned edges = 0, middle = 0, state = 2, a = 0, b = 0;
        for (unsigned i = 0; i < 64; ++i) {
            unsigned x = q[i];
            if (x < 256 || x >= 31936)
                return 0;
            if (x > low && x < high) {
                if (++middle > 8)
                    return 0;
            } else {
                unsigned bit = x >= high;
                edges += state < 2 && state != bit;
                state = bit;
            }
            a = (a << 1) | (b >> 31);
            b = (b << 1) | (state & 1);
        }
        if (edges <= 16)
            return 0;
        if (edges < least)
            least = edges;
        /* At one common lag in 2..16 the last 32 states must agree
           with at least 28 earlier states in each window. */
        for (unsigned d = 2; d <= 16; ++d) {
            if (!(lags & (1u << d)))
                continue;
            unsigned diff = b ^ ((b >> d) | (a << (32-d)));
            for (unsigned i = 0; i < 4; ++i)
                diff &= diff-1;
            if (diff)
                lags &= ~(1u << d);
        }
        if (!lags)
            return 0;
    }
    /* Two switches per apparent cycle. Divide first to avoid overflow. */
    return (rate / 128) * least;
}

/* At the R41 idle setting (20 ms/div), 1 MHz can first appear as
 * 50 kHz. Preview an undersampled transition on a faster range before
 * publishing its DC, RMS or frequency. The instantaneous Y-T readings
 * belong to this acquisition, unlike the last completed AVG4 group.
 * Restrict this shortcut to a real swing, <8 samples per period, and
 * the slowest enabled input's minimum number of complete periods. */
static uint8_t fastCheck, confirmRange;
static __attribute__((noinline)) int meterProbe(void)
{
    if (VMODE != 2 || confirmRange || S(uint8_t, 0x588) != 32 || !S(uint8_t, 0x38) ||
        !R(unsigned, 0x4305dc94) || S(uint8_t, 0x3c) || S(uint8_t, 0x27a) == 1 ||
        S(uint8_t, 0x54f))
        return 0;
    /* At 20 ms/div both the sample rate and the measured frequencies
       fit in 32 bits in mHz. Do not mask the other channel on noise. */
    unsigned rate = S(unsigned, 0x530), low = ~0u, high = 0, pending = 0;
    for (unsigned k = 0; k < 2; k++) {
        if (!S(uint8_t, k ? 0x102 : 0x3e))
            continue;
        unsigned f = S(unsigned, 0x918 + 96 * k);
        unsigned span = S(unsigned, 0xb30 + 28 * k);
        if (!f && span >= 8)
            pending |= 1u << k;
        if (!f || f > rate / 2)
            continue;
        if (f < low)
            low = f;
        if (f > high && span >= 8)
            high = f;
    }
    if (high <= rate / 8) {
        if (!pending || !rate || S(unsigned, 0x534))
            return 0;
        /* A second unresolved swing could be slow. Preserve its time
           span unless both inputs support a faster preview. */
        for (unsigned k = 0; k < 2; ++k)
            if (pending & (1u << k)) {
                unsigned hint = meterPreview(k, rate);
                if (!hint)
                    return 0;
                if (hint < low)
                    low = hint;
                if (hint > high)
                    high = hint;
            }
    }
    unsigned tb = meterCandidate(32, 0, high * 0.001, low * 0.001);
    if (tb >= 32)
        return 0;
    fastCheck = tb;
    VU(0, AVG_COUNT) = VU(1, AVG_COUNT) = 0;
    return 1;
}

/* Only the full meter owns a temporary timebase. Choose a faster one
 * only when a fresh reading shows fewer than 128 samples per period. */
static __attribute__((noinline, section(".meter_timing"))) void adjustMeterTime(void)
{
    static unsigned seen;
    static uint8_t saved, previous, votes;
    unsigned next = fastCheck;
    fastCheck = 0;
    if (VMODE != 2) {
        unsigned original = saved;
        saved = votes = confirmRange = 0;
        if (original)
            ((void (*)(unsigned))0x4003be50u)(original - 1);
        return;
    }
    if (HOLD || !R(unsigned, 0x4305dc94) || S(uint8_t, 0x3c) ||
        S(uint8_t, 0x28) || S(uint8_t, 0x27a) == 1 || S(uint8_t, 0x54f) ||
        lastMeter != FRAME || seen == FRAME)
        return;
    seen = FRAME;
    unsigned tb = S(uint8_t, 0x588);
    if (next && tb == 32)
        goto change;
    double fastest = 0, slowest = 1e9;
    for (unsigned k = 0; k < 2; k++) {
        double hz = freshHz(k);
        if (hz < 0) {
            if (!AVG)
                votes = 0;
            return;
        }
        if (hz > 0) {
            if (hz > fastest)
                fastest = hz;
            if (hz < slowest)
                slowest = hz;
        }
    }
    next = meterCandidate(tb, saved, fastest, slowest);
    /* Confirm a new setting with three completed readings. If the
       faster range immediately loses the signal, the original one
       must first see stable idle or a slower signal before retrying. */
    if (next == tb) {
        votes = 0;
        if (confirmRange)
            --confirmRange;
        return;
    }
    if (confirmRange) {
        confirmRange = 3;
        if (!saved) {
            votes = 0;
            return;
        }
    }
    if (previous != next) {
        previous = next;
        votes = 0;
    }
    if (++votes < 3)
        return;
change:
    votes = 0;
    /* A slow preview can also start from a user-selected fast range.
       In that case retain the entry range until the full meter exits. */
    if (next > tb && next != 32)
        saved = 0;
    else {
        confirmRange = 3;
        if (!saved) {
            unsigned original = R(unsigned, 0x4305dc98);
            saved = original ? original : tb + 1;
        }
    }
    ((void (*)(unsigned))0x4003be50u)(next);
}
