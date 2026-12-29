/* Post-acquisition qualification on the first continuous display record.
   Its horizontal scale is the grid clock, which can differ from the raw
   ADC clock. Never measure across a boundary between FPGA segments. */
#define TRI_CODE __attribute__((noinline, section(".trigger_code")))
#define TRI_STEP __attribute__((noinline, section(".trigger_steps")))
enum { T_OFF, T_GAP, T_INTERVAL, T_SKIP, T_VIDEO, T_SHORT, T_LONG };

static double triTime(unsigned n, unsigned unit)
{
    if (unit == 4)
        return modLong(S(uint64_t, 0x590)) * (.01 * n);
    return unit < 4 ? (double)n * R(unsigned, 0x4305d1f0 + unit*4) * 1000 : 0;
}

/* Use the R41 step sets but retain sub-nanosecond fractions of a division.
   With equal distances the earlier entry wins, as in the original UI. */
static TRI_STEP void triChoose(unsigned div, int direction)
{
    double time = triTime(TRIG(1), TRIG(7)), best = 1e30;
    for (unsigned i = 0; i < (div ? 7 : 72); ++i) {
        unsigned n = div ? R(unsigned, 0x4305d17c + 4*i)
                         : R(unsigned, 0x4305d198 + 4*(i%18));
        unsigned unit = div ? 4 : R(unsigned, 0x4305d1e0 + 4*(i/18));
        double delta = triTime(n, unit) - time;
        if ((direction > 0 && delta <= 0) || (direction < 0 && delta >= 0))
            continue;
        double distance = __builtin_fabs(delta);
        if (distance < best) {
            TRIG(1) = n;
            TRIG(7) = unit;
            best = distance;
        }
    }
}

/* The white dot and the panel use the same duration stepper. */
TRI_STEP void triStep(unsigned up)
{
    if (TRIG(0) == T_SKIP) {
        unsigned n = TRIG(2);
        if (up ? n < 255 : n > 1)
            TRIG(2) = up ? n+1 : n-1;
    } else
        triChoose(TRIG(7) == 4, up ? 1 : -1);
}

static inline unsigned triTicks(double ps, double rate)
{
    double q = ps * (65536.0 / 1e15) * rate;
    return q >= 4294967295.0 ? ~0u : (unsigned)(q + 0.5);
}

static TRI_CODE unsigned triFind(const uint16_t *p, unsigned n, unsigned center,
                                 unsigned mid, unsigned mode, double rate)
{
    unsigned target = S(uint8_t, 0x27b) != 1;   /* rising */
    unsigned limit = triTicks(triTime(TRIG(1), TRIG(7)), rate);
    unsigned small = triTicks(3500000, rate), large = triTicks(5800000, rate);
    unsigned skip = TRIG(2);
    /* Preserve the half-pixel dead band. Confirm the new state outside
       it, but time the last actual threshold crossing, not confirmation. */
    unsigned low = mid-33, high = mid+33, j = 0;
    while (j < n && p[j] > low && p[j] < high) ++j;
    if (j == n)
        return ~0u;
    unsigned rising = p[j] <= low;
    unsigned prev = j << 16, anchor = ~0u, count = 0, have = 0;
    unsigned best = ~0u, nearest = ~0u;
    for (++j; j < n; ++j) {
        if (rising)
            j = nextEdge(p, j, n, high, 1);
        else
            j = nextEdge(p, j, n, low, 0);
        if (j == n)
            break;
        unsigned now = crossingQ(p, j, mid, rising);
        unsigned span = now-prev, pos = now, hit = 0;
        if (mode >= T_VIDEO) {
            pos = prev;                         /* leading crossing */
            if (have && mode == T_VIDEO)
                hit = rising && span >= small && span <= large && span >= 2*65536;
            else if (have && rising != target)
                hit = mode == T_SHORT ? span < limit : span > limit;
        } else if (rising == target) {
            if (mode == T_GAP)
                hit = span >= limit;             /* quiet since either slope */
            else if (mode == T_INTERVAL) {
                if (anchor == ~0u)
                    anchor = now;
                else if (now-anchor >= limit) {
                    hit = 1;
                    anchor = now;
                }
            } else if (++count > skip) {
                hit = 1;
                count = 0;
            }
        }
        if (hit) {
            unsigned distance = pos < center ? center-pos : pos-center;
            if (distance < nearest) {
                nearest = distance;
                best = pos;
            }
            /* Events are ordered, including pulses timed on their leading
               edge. No later match can be closer than this one. */
            if (pos >= center) break;
        }
        prev = now;
        rising ^= 1;
        have = 1;
    }
    return best;
}

static TRI_CODE int triMatch(void)
{
    unsigned mode = TRIG(0), ch = S(uint8_t, 0x27c);
    unsigned n = S(unsigned, 0x454), center = S(unsigned, 0x38c);
    unsigned level = S(uint16_t, 0x27e);
    double rate = modLong(S(uint64_t, 0x530));
    TRIG(5) = 0;
    TRIG(6) = ~0u;
    if (ch > 1 || !S(uint8_t, 0x3e + 196*ch) || mode-1 >= T_LONG ||
        level-1 >= 502 || S(unsigned, 0x1c0) != 64 || n-4 > 51000-4 || center >= n ||
        !S(uint16_t, 0x550) || S(unsigned, 0x2c4) || rate < 1000 || rate > 2e13 ||
        TRIG(7) > 4)
        return 0;
    const uint16_t *p = (const uint16_t *)(uintptr_t)(0x42ac7cf4u + 402000*ch);
    center <<= 16;
    unsigned pos = triFind(p, n, center, level*64, mode, rate);
    if (pos == ~0u)
        return 0;
    /* Use Q16 throughout. At 47.5 Hz the offset can exceed the range
       of a 32-bit picosecond count. Split the conversion into two words. */
    unsigned delta = pos < center ? center-pos : pos-center;
    double ps = delta*(1e15/65536.0)/rate + 0.5;
    unsigned high = (unsigned)(ps/4294967296.0);
    uint64_t shift = ((uint64_t)high<<32) | (unsigned)(ps-high*4294967296.0);
    uint64_t pan = pos <= center ? shift : -shift;
    triAutoShift += pan - S(uint64_t, 0x570);
    S(uint64_t, 0x570) = pan;
    TRIG(6) = (pos+65535) >> 16;
    TRIG(5) = 1;
    return 1;
}

/* Called after a successful Y-T acquisition and before Single sets STOP. */
__attribute__((section(".single_code"), used))
unsigned triSingle(void)
{
    if (!TRIG(0) || S(uint8_t, 0x28) || S(uint8_t, 0x652) || VMODE == 2 ||
        PC->frequency())
        return 1;
    return triMatch();
}

static void triPreview(void)
{
    if (partialDpo || S(uint8_t, 0x28) || S(uint8_t, 0x652)) {
        TRIG(5) = 0;
        TRIG(6) = ~0u;
    } else if (root() == 5 && S(uint8_t, 0x27a) != 1)
        triMatch();
}
