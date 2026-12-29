/* Time between two reference levels on a single *committed* Y-T record.
   The display, not a USB transfer, owns this measurement. A threshold
   change in STOP therefore reuses the same samples. Never concatenate
   adjacent FPGA segments or count display interpolation as ADC data. */
#define RF __attribute__((noinline, section(".rf_code")))
enum { RF_NONE, RF_OK, RF_FAST, RF_AGAIN, RF_CLIP, RF_LOW, RF_LEVEL, RF_WAIT, RF_RANGE };
typedef struct {
    double ns[2];
    unsigned status[2], lo, hi;
    double range[2][2];  /* fractional indices within this segment */
} RFResult;
typedef union {
    struct { unsigned count, remainder; };
    uint64_t pair;
} RFBin;

/* Use up to 504 bins over the measured range. Widths are powers of
   two, from 2 to 64 Q6 steps. Even for a full 201000 words the count
   and sum of residuals (0..63) fit in one unsigned word each. */
#define RF_BINS ((RFBin *)0x43e9a000u)
_Static_assert(sizeof(RFBin)*504 <= 4096, "transition level histogram");

static RF unsigned rfState(unsigned first, unsigned end, unsigned need, unsigned *out, unsigned shift)
{
    /* Narrowest interval containing a strict majority of this state.
       Resolve equal widths towards the centre of its distribution. */
    const RFBin *h = RF_BINS;
    unsigned n = 0, top = first, peak = 0, next = 0;
    for (unsigned j = first; j < end; ++j) {
        unsigned v = h[j].count;
        n += v;
        if (v > peak) {
            next = peak;
            peak = v;
            top = j;
        } else if (v > next) next = v;
    }
    if (n < need) return 0;
    /* A short, distinct plateau may be outnumbered by two long ramps.
       Only a dominant bin can override the half-sample interval. Avoid
       selecting an isolated peak or splitting a distributed plateau. */
    if (peak >= need && peak*4 >= n && peak >= 4*next) {
        *out = (top << shift) + (h[top].remainder + peak/2)/peak;
        return 1;
    }
    unsigned a = first, left = 0, inside = 0, best = ~0u, score = ~0u, start = 0;
    for (unsigned b = first; b < end; ++b) {
        inside += h[b].count;
        if (inside <= n/2) continue;
        while (inside-h[a].count > n/2) {
            inside -= h[a].count;
            left += h[a++].count;
        }
        unsigned bias = absval((int)(2*left+inside) - (int)n);
        if (b-a < best || (b-a == best && bias < score)) {
            start = a;
            best = b-a;
            score = bias;
        }
    }
    unsigned count = 0;
    double sum = 0;
    for (unsigned j = start; j <= start+best; ++j) {
        count += h[j].count;
        sum += h[j].count * (double)(j << shift) + h[j].remainder;
    }
    *out = (unsigned)(sum/count + .5);
    return 1+best;
}

static RF __attribute__((optimize("O2")))
int rfLevels(RFResult *r, const uint16_t *p, unsigned n, unsigned need)
{
    unsigned base = r->lo, shift = 1;
    while (((r->hi-base) >> shift) >= 504) ++shift;
    unsigned end = 1 + ((r->hi-base)>>shift);
    RFBin *h = RF_BINS;
    for (unsigned j = 0; j < end; ++j)
        h[j] = (RFBin){0};
    /* Keep the same base address in a register across the entire scan. */
    __asm__ ("" : "+r"(h));
    /* One LDRD/STRD pair per sample. On little-endian Cortex-A7 the
       low word is the count, always <= 201000. The sum wraps modulo
       2^32; subtracting the bin origin recovers the small exact residual. */
    for (unsigned j = 0; j < n; ++j) {
        unsigned v = p[j];
        h[(v-base)>>shift].pair += ((uint64_t)v<<32) | 1;
    }
    for (unsigned j = 0; j < end; ++j)
        h[j].remainder -= (base+(j<<shift))*h[j].count;
    /* Two means on the histogram instead of iterating over all samples.
       The final state estimates use the unrounded Q6 residuals. */
    unsigned cut = end/2;
    for (unsigned iter = 0; iter < 16; ++iter) {
        unsigned w[2] = {0,0}, sum[2] = {0,0};
        for (unsigned j = 0; j < end; ++j) {
            unsigned k = j >= cut;
            w[k] += h[j].count;
            sum[k] += j*h[j].count;
        }
        if (!w[0] || !w[1]) return RF_LEVEL;
        unsigned next = 1 + (unsigned)(.5*((double)sum[0]/w[0]+(double)sum[1]/w[1]));
        if (cut == next) break;
        cut = next;
    }
    unsigned lo, hi;
    unsigned a = rfState(0, cut, need, &lo, shift);
    unsigned b = rfState(cut, end, need, &hi, shift);
    if (!a || !b || hi < lo+512 ||
        ((((a > b ? a : b)-1)<<shift)*10 > hi-lo))
        return RF_LEVEL;
    r->lo = base+lo;
    r->hi = base+hi;
    return RF_OK;
}

/* Index a is the last sample on the starting side, b the first on the
   far side. Flat runs at a reference level select the inner endpoints.
   Interpolate with local differences to avoid cancellation at large i. */
static RF unsigned rfSpan(RFResult *r, const uint16_t *p, unsigned a, unsigned b,
                          unsigned base, unsigned target, double minSteps, double dt)
{
    int sign = 0, up = target > base;
    int middle = (int)(base+target);
    for (unsigned j = a+1; j < b; ++j) {
        int d = p[j]*20 - middle;
        if (up ? d > 0 : d < 0) sign = 1;
        else if (sign && d) return RF_AGAIN;
    }
    int x = 10*p[a], y = 10*p[b];
    double left = (double)((int)base-x)/(10*p[a+1]-x);
    double right = (double)(y-(int)target)/(y-10*p[b-1]);
    double t = (double)(b-a) - left - right;
    if (t + 1e-10 < minSteps)
        return RF_FAST;
    r->range[!up][0] = a + left;
    r->range[!up][1] = b - right;
    r->ns[!up] = t*dt;
    return RF_OK;
}

/* A late ripple may be the only sample beyond a Min-Max threshold.
   Then the apparent duration can include most of a plateau. Require
   either local support on both sides or consistency with identifiable
   states. Do not change the selected references, infer an absent state
   for a sine/triangle, or manufacture a result for a fast edge. */
static __attribute__((noinline)) void rfCheckRange(RFResult *r, const uint16_t *p,
                                  unsigned n, unsigned lo, unsigned hi, double minSteps)
{
    if (r->status[0] != RF_OK && r->status[1] != RF_OK)
        return;
    unsigned need = (unsigned)minSteps;
    if (need < minSteps) ++need;
    unsigned pending = 0, left = n, right = 0;
    for (unsigned dir = 0; dir < 2; ++dir) {
        if (r->status[dir] != RF_OK) continue;
        unsigned a = (unsigned)r->range[dir][0];
        unsigned b = (unsigned)r->range[dir][1] + 1;
        /* Slow ringing may stay beyond a threshold for many ADC
           intervals. Check at least one full transition duration. */
        unsigned support = b-a > 3*need ? b-a : 3*need;
        unsigned j = 0;
        if (a+1 >= support && n >= b+support)
            for (; j < support; ++j) {
                unsigned x = p[a-j], y = p[b+j];
                if (dir ? x < hi || y > lo : x > lo || y < hi) break;
            }
        if (j == support) continue;
        pending |= 1u << dir;
        /* Bound the state check around the actual pair of transitions.
           Retain the entire nearest 1k samples on either side of short
           edges, and two full durations for a slow or ringing edge. */
        unsigned pad = support > 512 ? 2*support : 1024;
        unsigned l = a > pad ? a-pad : 0;
        if (l < left) left = l;
        if (b+pad > right) right = b+pad;
    }
    if (!pending) return;
    RFResult states;
    states.lo = r->lo;
    states.hi = r->hi;
    if (right > n) right = n;
    if (rfLevels(&states, p+left, right-left, need) != RF_OK)
        return;
    /* Approximately one histogram bin. A threshold inside the state uncertainty
       cannot distinguish a transition from a return due to ripple. */
    unsigned guard = (r->hi-r->lo)/512;
    if (lo > states.lo+guard && hi+guard < states.hi)
        return;
    for (unsigned dir = 0; dir < 2; ++dir)
        if (pending & (1u << dir)) {
            r->status[dir] = RF_RANGE;
            r->ns[dir] = 0;
            r->range[dir][0] = r->range[dir][1] = 0;
        }
}

static RF void rfMeasure(RFResult *r, const uint16_t *p, unsigned n,
                         unsigned mode, double rate, double adc)
{
    *r = (RFResult){0};
    unsigned err = RF_WAIT;
    if (n < 2 || n > 201000 || rate < 1000 || rate > 19e12 || adc < 1000 || adc > 1e12)
        goto invalid;
    unsigned extrema = meterExtrema(p, n);
    r->lo = (uint16_t)extrema;
    r->hi = extrema>>16;
    err = RF_CLIP;
    if (!r->lo || r->hi >= 503*64)
        goto invalid;
    err = RF_LOW;
    if (r->hi-r->lo < 512)
        goto invalid;

    double minSteps = rate > adc ? 5*rate/adc : 5;
    if (!(mode & RF_MINMAX)) {
        unsigned need = minSteps > n ? n : (unsigned)minSteps;
        if (need < minSteps) ++need;
        err = rfLevels(r, p, n, need);
        if (err != RF_OK) goto invalid;
    }
    unsigned offset = (r->hi-r->lo) * (mode & RF_20 ? 2 : 1);
    /* Tenths of one Q6 code keep the thresholds and equality tests exact. */
    unsigned level[] = {10*r->lo+offset, 10*r->hi-offset};
    unsigned lo = level[0]/10, hi = (level[1]+9)/10;
    unsigned a = 0;
    while (a < n && p[a] > lo && p[a] < hi) ++a;
    if (a == n) return;
    unsigned dir = p[a] >= hi;
    /* Prefer both sides of one high pulse. A frame that starts high can
       have an earlier fall. Keep it only if there is no complete pulse,
       e.g. a single negative pulse or an isolated falling edge. */
    unsigned edges = 2+dir;
    for (unsigned event = 0; event < edges; ++event, dir ^= 1) {
        unsigned b = a+1;
        if (dir) {
            while (b < n && p[b] > lo) ++b;
            if (b == n) break;
            a = b-1;
            while (p[a] < hi) --a;
        } else {
            while (b < n && p[b] < hi) ++b;
            if (b == n) break;
            a = b-1;
            while (p[a] > lo) --a;
        }
        r->ns[dir] = 0;
        r->status[dir] = rfSpan(r, p, a, b, level[dir], level[dir^1],
                                minSteps, 1e12/rate);
        a = b;
    }
    if (mode & RF_MINMAX)
        rfCheckRange(r, p, n, lo, hi, minSteps);
    return;
invalid:
    r->status[0] = r->status[1] = err;
}

/* Caching is per channel and frame. The first stored segment is the same
   Q6 pair as the meter and Math. The live Roll tail is not a measurement.
   A stored waveform can change without FRAME advancing, so bypass the
   cache in the gallery and invalidate on return. */
typedef struct {
    RFResult reading;
    unsigned frame, start, count, mode;
    uint64_t rate, adc;
} RFCache;
static RFCache rfCache[2] __attribute__((section(".rf_data")));
_Static_assert(sizeof(RFCache) == 96, "transition cache layout");
static RF const RFResult *rfRead(unsigned k)
{
    RFCache *c = rfCache+k;
    unsigned n = S(unsigned, 0x454), start = S(unsigned, 0x2c4);
    if (S(uint8_t, 0x28) && n > S(unsigned, 0x6fc))
        n = S(unsigned, 0x6fc);
    uint64_t rate = S(uint64_t, 0x530), adc = S(uint64_t, 0x538);
    if (!S(uint16_t, 0x550) || !n || n > 201000 || start > 201000-n ||
        S(unsigned, 0x1bc+168*k) != 6 || S(unsigned, 0x1c0+168*k) != 64) {
        c->count = 0;
        c->reading = (RFResult){0};
        return &c->reading;
    }
    unsigned mode = rfOptions & (RF_20 | RF_MINMAX);
    unsigned frame = FRAME;
    int file = S(uint8_t, 0x665);
    if (file || c->frame != frame || c->mode != mode || c->start != start ||
        c->count != n || c->rate != rate || c->adc != adc) {
        c->frame = frame;
        c->mode = mode;
        c->start = start;
        c->count = file ? 0 : n;
        c->rate = rate;
        c->adc = adc;
        const uint16_t *p = (const uint16_t *)(0x42ac7cf4u + 402000*k) + start;
        rfMeasure(&c->reading, p, n, mode, modLong(rate), modLong(adc));
    }
    return &c->reading;
}

static RF const char *rfLabel(unsigned dir)
{
    return dir ? T("Fall", "Спад") : T("Rise", "Подъём");
}

static RF const char *rfText(char *s, unsigned state, double ns)
{
    if (state != RF_OK) {
        switch (state) {
        case RF_FAST:  return T("Too fast", "Мало точек");
        case RF_AGAIN: return T("Recross", "Повтор");
        case RF_CLIP:  return T("Clipped", "Перегрузка");
        case RF_LOW:   return T("Low Vpp", "Малый Vpp");
        case RF_LEVEL: return T("No levels", "Нет полок");
        case RF_RANGE: return T("Check", "Порог");
        default:       return "--";
        }
    }
    static const char units[][4] = {" ns", " us", " ms", " s"};
    unsigned unit = 0;
    while (unit < 3 && ns >= 999.5) {
        ns *= .001;
        ++unit;
    }
    unsigned dp = ns < 9.995 ? 2 : ns < 99.95 ? 1 : 0;
    append(s, numstr(s, (int)(ns*(dp == 2 ? 100 : dp ? 10 : 1)+.5), dp, 0), units[unit]);
    return s;
}

#include "rise_plot.inc"

static RF void rfPaint(void)
{
    rfBoxes = 0;
    if (!S(uint8_t, 0x3c)) rfFocus = 0;
    if (S(uint8_t, 0x652) || S(uint8_t, 0x29) || TW(23))
        return;
    unsigned mask = rfOptions & RF_BOTH;
    if (!S(uint8_t, 0x3e)) mask &= ~3;
    if (!S(uint8_t, 0x102)) mask &= ~12;
    if (rfFocus && !(mask & (1u << (rfFocus-1)))) rfFocus = 0;
    if (!mask) return;
    rfBoxes = mask;
    /* Align with the comparison and module headings. Share the units
       with the measurement, so the two times may differ by decades. */
    unsigned cols = (mask | (mask >> 2)) & 3;
    int w = cols == 3 ? 250 : 156;
    const Readout *box = readout(w, (mask & 3) && (mask & 12) ? 73 : 50, RF_CARD);
    int y = box->y, left = box->x;
    mid(left, y+2, 62, 22, FG, rfOptions & RF_20 ? "20-80%" : "10-90%", 0);
    int x = left+62;
    for (unsigned j = 0; j < 2; ++j) {
        if (!(cols & (1u<<j))) continue;
        mid(x, y+2, 94, 22, FG, rfLabel(j), 0);
        x += 94;
    }
    y += 24;
    for (unsigned k = 0; k < 2; ++k, mask >>= 2) {
        if (!(mask & 3)) continue;
        const RFResult *r = rfRead(k);
        mid(left, y, 62, 24, CH(k), k ? "CH2" : "CH1", 0);
        x = left+62;
        if ((mask & 3) == 3 && r->status[0] == r->status[1] && r->status[0] >= RF_FAST) {
            unsigned s = r->status[0];
            char msg[24];
            mid(x, y, 188, 24, s == RF_LOW ? INACTIVE : WARN,
                s == RF_FAST ? T("Too few samples", "Мало отсчётов") :
                s == RF_LEVEL ? T("Try Min-Max", "Нет полок") :
                s == RF_RANGE ? T("Check Min-Max", "Порог вне полок") : rfText(msg, s, 0), 0);
            y += 23;
            continue;
        }
        for (unsigned j = 0; j < 2; ++j) {
            if (!(cols & (1u<<j))) continue;
            if (mask & (1u<<j)) {
                char text[24];
                unsigned s = r->status[j];
                const char *v = rfText(text, s, r->ns[j]);
                if (s == RF_OK && S(uint8_t, 0x3c))
                    fill(x+1, y+1, 92, 21, rfFocus == 1+2*k+j ? 0x164460 : KEY);
                mid(x, y, 94, 24, s == RF_OK ? CH(k) : s > RF_OK ? WARN : INACTIVE, v, 0);
            }
            x += 94;
        }
        y += 23;
    }
}

/* Same columns, active colour, height and hit area as native Vrms/Vp/Vpp.
   Even with Math, there is one free pixel before the stock touch pad. */
static __attribute__((noinline)) int rfKeys(int x, int y, int draw, int tap)
{
    unsigned math = R(uint8_t, 0x4001d314);
    for (unsigned i = 0; i < 4; ++i) {
        int l = 572+85*(i&1);
        int t = (math ? 54 : 60) + (math ? 153 : 230)*(i>>1);
        unsigned flag = 1u<<i;
        if (draw)
            key(l, t, 80, 40, rfLabel(i&1), rfOptions & flag);
        else if (hit(x, y, l, t, 80, 40)) {
            if (tap && tapped(x, y, l, t, 80, 40))
                rfOptions ^= flag;
            return 1;
        }
    }
    return 0;
}
