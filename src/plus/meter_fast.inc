/* Fast and AVG4 meter, run once per new acquisition. Input is the
   calibrated Q6 trace at the logical rate. The hardware rate is checked
   separately before publishing F. Preserve the range controller's ABI. */
typedef struct {
    unsigned first, last, count, shortest, longest;
} MeterPeriods;

static inline void addPeriod(MeterPeriods *s, unsigned index)
{
    if (!s->count)
        s->first = index;
    else {
        unsigned d = index - s->last;
        if (d < s->shortest) s->shortest = d;
        if (d > s->longest)  s->longest = d;
    }
    s->last = index;
    ++s->count;
}

/* Return the time of the last midpoint crossing before confirmation.
   Work in half-codes, even when the peak-to-peak value is odd. The
   largest nonclipped difference is 32190, so the Q16 quotient fits. */
static unsigned meterCross(const uint16_t *p, unsigned j, unsigned mid2, unsigned up)
{
    if (up) {
        while (j && p[j-1]*2u >= mid2) --j;
    } else {
        while (j && p[j-1]*2u <= mid2) --j;
    }
    if (!j) return 0;
    unsigned a = p[j-1]*2u, b = p[j]*2u;
    unsigned num = up ? mid2-a : a-mid2, den = up ? b-a : a-b;
    return ((j-1)<<16) + ((num<<16) + den/2) / den;
}

static __attribute__((noinline, section(".center_record"))) unsigned meterSpread(const MeterPeriods *s, unsigned n)
{
    /* A single period has no repeatability check. The two incomplete
       periods at the boundaries cannot add another two full cycles. */
    if (s->count < 3)
        return s->count == 2 && 3*s->longest >= n ? ~1u : ~0u;
    unsigned spread = s->longest - s->shortest;
    return spread <= 1 + s->longest/10 ? spread : ~0u;
}

typedef struct {
    unsigned begin, end;
    double left, right, hz;
} MeterInterval;

/* An occasional spike on each edge of the other input can appear to
   repeat twice per cycle. For a weak, unpaired fit, require
   evidence away from the central half of the span. Test the outer
   quarters together so even narrow PWM pulses have a valid baseline. */
static __attribute__((noinline, section(".aux_code"), optimize("Os"))) int middleOnly(
    const uint16_t *p, unsigned n, unsigned lo, unsigned hi)
{
    unsigned d = (hi-lo)/4, first = lo+d+1, end = hi-d;
    /* Q6 inputs are below 32768, so neither halfword can carry into
       the other. The top bits disagree exactly in [first, end). */
    unsigned a = (32768u-first)*65537u, b = (32768u-end)*65537u;
    unsigned target = n - n/4, count = 0;
    if ((uintptr_t)p & 2) {
        count = *p++ - first < end-first;
        --n;
    }
    if (n & 1) count += p[--n]-first < end-first;
    /* Collapse the two counters after at most 64 pairs. Stop as soon
       as the remaining samples cannot change the 75% decision. */
    while (count < target && count+n >= target) {
        unsigned block = n < 128 ? n : 128;
        n -= block;
        const uint16_t *stop = p + block;
        do {
            unsigned x = *(const SamplePair *)p;
            unsigned inside = ((x+a) ^ (x+b)) & 0x80008000u;
            count += inside >> 15;
            p += 2;
        } while (p < stop);
        count = (uint16_t)count + (count >> 16);
    }
    return count >= target;
}

/* Share the two constant-polarity scans between the main search and
   the half-hysteresis check. Both require i < n on entry. */
static __attribute__((noinline, optimize("O2"))) unsigned meterDown(
    const uint16_t *p, unsigned i, unsigned n, unsigned threshold)
{
    return nextEdge(p, i, n, threshold, 0);
}

static __attribute__((noinline, optimize("O2"))) unsigned meterUp(
    const uint16_t *p, unsigned i, unsigned n, unsigned threshold)
{
    return nextEdge(p, i, n, threshold, 1);
}

/* A lone spike can set one of the extrema and leave only two apparent
   threshold hits many cycles apart. With just one measured period,
   check the same midpoint at half hysteresis. Ignore local jitter
   for one eighth of the candidate period after each transition. Six
   separated reversals would span three cycles. */
static __attribute__((noinline)) int hiddenCycles(
    const uint16_t *p, const MeterPeriods *s, unsigned mid, unsigned d)
{
    unsigned i = s->first, last = s->last, step = 1+(last-i)/8;
    unsigned up = p[i] <= mid, edges = 0;
    /* nextEdge includes equality. Shift each threshold by one Q6 code
       to retain the strict comparison at the reduced hysteresis. */
    for (++i; i < last; i += step) {
        i = up ? meterUp(p, i, last, mid+d+1) : meterDown(p, i, last, mid-d-1);
        if (i == last) break;
        if (++edges == 6) return 1;
        up ^= 1;
    }
    return 0;
}

static __attribute__((noinline, optimize("O2"))) void meterInterval(
    MeterInterval *r, const uint16_t *p, unsigned n, unsigned lo, unsigned hi)
{
    MeterPeriods a = {.shortest = ~0u}, b = {.shortest = ~0u};
    unsigned mid2 = hi + lo, h = (hi-lo+7)/8;
    unsigned low = mid2/2-h, high = (mid2+1)/2+h, i = 0;
    while (i < n && (unsigned)p[i]-low-1 < high-low-1) ++i;
    if (i == n) return;
    /* Process the first sample in place for closely spaced edges.
       Call the full scan only if another sample remains. */
    if (p[i++] >= high) goto down;
    while (i < n) {
        if (p[i] < high && ++i < n)
            i = meterUp(p, i, n, high);
        if (i == n) break;
        addPeriod(&a, i++);
down:
        if (i == n) break;
        if (p[i] > low && ++i < n)
            i = meterDown(p, i, n, low);
        if (i == n) break;
        addPeriod(&b, i++);
    }
    /* Reject an unstable train. A modulated duty may leave only the
       falling edge periodic. Prefer rising on an otherwise equal score. */
    unsigned da = meterSpread(&a, n), db = meterSpread(&b, n);
    unsigned up = da <= db;
    if ((up ? da : db) == ~0u) return;
    const MeterPeriods *s = up ? &a : &b;
    if (s->count == 2) {
        /* One interval cannot establish a short carrier. Require coverage
           at both ends and reject missed cycles inside that interval. */
        unsigned first = a.first < b.first ? a.first : b.first;
        unsigned last = a.last > b.last ? a.last : b.last;
        if (first > s->longest+1 || n-1-last > s->longest+1 ||
            hiddenCycles(p, s, mid2/2, h/2)) return;
    } else if (hi-lo < 16*64 &&
               (da == ~0u || db == ~0u || a.count != b.count) &&
               middleOnly(p, n, lo, hi)) {
        /* Two repeat intervals establish a carrier even in a short packet.
           A weak, unpaired train needs evidence above the noise floor. */
        return;
    }
    unsigned start = meterCross(p, s->first, mid2, up);
    unsigned stop = meterCross(p, s->last, mid2, up);
    if (stop <= start) return;
    unsigned u = (start+32768)>>16, v = (stop+32768)>>16;
    if (v <= u || v >= n) return;
    r->begin = u;
    r->end = v;
    /* Each sample has support [i-1/2, i+1/2). Adjust the two boundary
       cells of the integer range [u,v) to cover [start,stop) exactly. */
    r->left = ((start+32768)&65535u) / -65536.0;
    r->right = ((stop+32768)&65535u) / 65536.0;
    double fs = S(unsigned, 0x534)*4294967296.0 + S(unsigned, 0x530);
    r->hz = fs*.001 * ((s->count-1)<<16) / (stop-start);
}

/* This tight integer pass keeps the sum and square sum in registers.
   At most 51000 codes of 1..32191 fit in signed 32 bits when summed.
   The products n*squares and sum*sum are each below 2^62. */
static __attribute__((noinline, optimize("O2"))) uint64_t meterAccumulate(
    const uint16_t *p, unsigned m, unsigned *total)
{
    uint64_t squares = 0;
    unsigned sum = 0;
    if ((uintptr_t)p & 2) {
        sum = *p++;
        squares = sum*sum;
        --m;
    }
    for (; m >= 16; p += 16, m -= 16) {
        const SamplePair *q = (const SamplePair *)p;
#pragma GCC unroll 8
        for (unsigned j = 0; j < 8; ++j) {
            unsigned x = q[j];
            __asm__("smlad %0,%2,%3,%0\n\tsmlald %Q1,%R1,%2,%2"
                    : "+&r"(sum), "+&r"(squares) : "r"(x), "r"(65537u) : "cc");
        }
    }
    for (; m; --m) {
        unsigned x = *p++;
        sum += x;
        squares += x*x;
    }
    *total = sum;
    return squares;
}

static __attribute__((noinline, optimize("O2"))) void meterMoments(
    const uint16_t *p, const MeterInterval *r, double *mean, double *variance)
{
    unsigned n = r->end-r->begin, sum;
    uint64_t squares = meterAccumulate(p+r->begin, n, &sum);
    uint64_t num = n*squares - (uint64_t)sum*sum;
    double avg = (double)sum/n;
    double m2 = ((unsigned)(num>>32)*4294967296.0 + (unsigned)num)/n;
    double a = r->left, b = r->right;
    if (a || b) {
        double x = p[r->begin]-avg, y = p[r->end]-avg, d = a*x + b*y;
        double weight = n + a + b;
        avg += d / weight;
        *variance = (m2 + a*x*x + b*y*y - d*d/weight) / weight;
    } else
        *variance = m2 / n;
    *mean = avg;
}

static inline __attribute__((always_inline)) void extremaPair(
    unsigned x, unsigned *lo, unsigned *hi)
{
    unsigned tmp;
    __asm__("usub16 %2,%3,%0\n\tsel %0,%0,%3\n\t"
            "usub16 %2,%3,%1\n\tsel %1,%3,%1"
            : "+&r"(*lo), "+&r"(*hi), "=&r"(tmp) : "r"(x) : "cc");
}

static __attribute__((noinline, optimize("O2"))) unsigned meterExtrema(
    const uint16_t *p, unsigned n)
{
    if (n == 1) return *p * 65537u;
    unsigned lo = ~0u, hi = 0;
    if ((uintptr_t)p & 2) {
        lo = hi = *p++ * 65537u;
        --n;
    }
    for (; n >= 16; n -= 16, p += 16) {
        const SamplePair *q = (const SamplePair *)p;
#pragma GCC unroll 8
        for (unsigned j = 0; j < 8; ++j)
            extremaPair(q[j], &lo, &hi);
    }
    /* Keep short STOP detail columns on the same pairwise path. */
    for (; n >= 2; n -= 2, p += 2)
        extremaPair(*(const SamplePair *)p, &lo, &hi);
    lo = (uint16_t)lo < (lo>>16) ? (uint16_t)lo : lo>>16;
    hi = (uint16_t)hi > (hi>>16) ? (uint16_t)hi : hi>>16;
    if (n) {
        unsigned x = *p;
        if (x < lo) lo = x;
        if (x > hi) hi = x;
    }
    return hi<<16 | lo;
}

/* This entry retains the address used by the native meter diagnostics.
   A change of input geometry also resets the range controller's history. */
__attribute__((noinline, section(".meter_fast"))) void meterFast(unsigned k)
{
    if (k > 1) return;
    unsigned s = 192*k, c = 196*k;
    unsigned stop = S(uint8_t, 0x3c);
    unsigned scale = S(unsigned, 0x50+s);
    int zero = S(int, 0x60+s);
    /* STOP retains the voltage calibration of the acquired Q6 bank.
       A label drag, centering or zoom changes only the display scale.
       Use the saved setup for a gallery trace or an absent snapshot. */
    if (stop) {
        scale = CAPTURE_GAIN(k);
        zero = CAPTURE_ZERO(k);
        if (CAPTURE_GAIN(0) == ~0u || S(uint8_t, 0x665)) {
            scale = S(unsigned, 0x58+s);
            zero = S(int, 0x64+s);
            if (S(unsigned, 0x5c+s)) scale = 0;
        }
    }
    unsigned layout[] = {scale, zero, S(uint8_t, 0x3f+c) | S(uint8_t, 0x40+c)<<8,
                         S(unsigned, 0x590)};
    volatile unsigned *saved = (volatile unsigned *)&VU(k, 104);
    for (unsigned j = 0; j < 4; ++j)
        if (saved[j] != layout[j]) {
            saved[j] = layout[j];
            VU(k, AVG_COUNT) = VU(k, READING_STATE) = VU(k, LIMITS_VALID) = 0;
            VD(k, 80) = VU(k, 124) = 0;
        }
    unsigned error = 2;
    if (!S(uint8_t, 0x3e + c)) goto invalid;
    error = 3;
    unsigned n = S(unsigned, 0x454), start = S(unsigned, 0x2c4);
    if (S(uint8_t, 0x28) || S(unsigned, 0xe0+s) != 32 ||
        S(unsigned, 0x1bc+168*k) != 6 || S(unsigned, 0x1c0+168*k) != 64 ||
        S(uint16_t, 0x20) != 63 || S(unsigned, 0x54+s) ||
        scale - 1 >= 2000000000u || zero != (int16_t)zero ||
        n < 2 || n > 201000 || start > 201000-n || !S(uint16_t, 0x550))
        goto invalid;
    if (n > 47504) n = 47504;
    const uint16_t *p = (const uint16_t *)(0x42ac7cf4u + 402000*k) + start;
    unsigned pair = meterExtrema(p, n), lo = (uint16_t)pair, hi = pair>>16;
    error = 4;
    if (!lo || hi >= 32192 || (VMODE == 2 && zero == 251 && !stop &&
                              (lo < 256 || hi >= 31936))) goto invalid;

    MeterInterval record = {.end = n};
    if (hi-lo > 128) meterInterval(&record, p, n, lo, hi);
    double x, variance;
    meterMoments(p, &record, &x, &variance);
    double unit = scale / 4032000000.0, dc = (x-zero*64)*unit;
    double vpp = (hi-lo)*unit;
    double instantaneous = dc;
    double ac2 = variance > 0 ? variance*unit*unit : 0;
    unsigned average = AVG && !stop;
    unsigned count = VU(k, AVG_COUNT);
    if (count && count < 4 && average) {
        double old = VD(k, 0), delta = dc-old;
        double mean = old + delta/(count+1);
        ac2 += VD(k, 8) + delta*(dc-mean);
        dc = mean;
        vpp += VD(k, 24);
        if (instantaneous < VD(k, 88)) VD(k, 88) = instantaneous;
        if (instantaneous > VD(k, 96)) VD(k, 96) = instantaneous;
    } else {
        count = 0;
        VD(k, 88) = VD(k, 96) = instantaneous;
    }
    ++count;
    if (count < 4 && average) {
        VD(k, 0) = dc;
        VD(k, 8) = ac2;
        VD(k, 24) = vpp;
        VU(k, AVG_COUNT) = count;
        return;
    }
    VU(k, 123) = count == 4 && VD(k, 96)-VD(k, 88) < scale/5000000000.0;
    VU(k, AVG_COUNT) = 0;
    VU(k, READING_STATE) = 1;
    double var = ac2 > 0 ? ac2/count : 0;
    VD(k, 32) = dc;
    VD(k, 40) = __builtin_sqrt(dc*dc + var);
    VD(k, 48) = __builtin_sqrt(var);
    VD(k, 56) = vpp/count;
    FREQ(k) = record.hz;
    if (!VU(k, LIMITS_VALID) || dc < VD(k, 64)) VD(k, 64) = dc;
    if (!VU(k, LIMITS_VALID) || dc > VD(k, 72)) VD(k, 72) = dc;
    VU(k, LIMITS_VALID) = 1;
    return;
invalid:
    VU(k, READING_STATE) = error;
    VU(k, AVG_COUNT) = VU(k, LIMITS_VALID) = 0;
}
