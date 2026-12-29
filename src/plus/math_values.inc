/* Installed in the original measurement slot. The conversion and time
   projection belong to the capture, including STOP and partial Roll. */
#include <stdint.h>
#define GET(type,offset) (*(volatile type *)(0x40544e68u + (offset)))
typedef unsigned U;

static inline double wide(I64 x)
{
    return (int)(x >> 32) * 0x1p32 + (unsigned)x;
}

/* Subtract the captured electrical zero after pairing the samples. Both
   input products and the baseline are exact integers before conversion. */
static inline __attribute__((always_inline)) I64 paired(const struct conversion *c, U i)
{
    const uint16_t *a = (const uint16_t *)0x42ac7cf4;
    const uint16_t *b = (const uint16_t *)0x42b29f44;
    return (I64)c->weight1*a[i] + (I64)c->weight2*b[i] - c->baseline;
}

void mathValues(I64 *out)
{
    struct window w;
    struct conversion c;
    U width = GET(uint16_t,8), dx = GET(uint16_t,0x1c), dy = GET(uint16_t,0x20);
    U q = GET(U,0x1c0), a = GET(uint8_t,0x3e), b = GET(uint8_t,0x102);
    for (U j = 0; j < 12; ++j)
        out[j] = 0;
    if (!(a|b) || q-1 >= 128 || !dx || !dy || width-3 > 1019 ||
        !window_setup(&w, dx, GET(uint8_t,0x3c), 0))
        return;
    I64 left = w.position, right = left + (width-2)*w.step;
    if (w.step < 65536) {
        /* The zoomed painter samples column centres, not buckets.
           Clip to the first and last actually drawn Q12 positions.
           Reject disjoint windows before narrowing distances: with
           overlap they are <= 1020*65535. Use the core's 32-bit UDIV,
           not a Thumb call to the stock ARM-only long division helper. */
        U step = w.step;
        if (right < w.first_q16 || left >= w.end_q16)
            return;
        if (left < w.first_q16)
            left += ((U)(w.first_q16 - left) + step - 1) / step * step;
        if (right >= w.end_q16)
            right -= ((U)(right - w.end_q16) / step + 1) * step;
        /* Make the right endpoint exclusive for the knot count. */
        left &= ~15LL;
        right = (right & ~15LL) + 1;
    } else {
        left -= w.step/2;
        right = left + (width-1)*w.step;
        if (left < w.first_q16)
            left = w.first_q16;
        if (right > w.end_q16)
            right = w.end_q16;
    }
    if (left >= right)
        return;
    U first = (left + 65535) >> 16, end = (right + 65535) >> 16;
    conversion_setup(&c, q, a, b, VIEW_NORMAL);
    /* Four sample spacings are the minimum to cover two periods at
       Nyquist. For a shorter span without any complete observed cycle,
       integrate the visible line. Longer records retain sample RMS. */
    int fine = w.step < 65536 && right-left <= 4*65536;
    if (end-first <= 3 && fine)
        goto magnified;
    if (first >= end)
        return;
    I64 lo = INT64_MAX, hi = INT64_MIN;
    for (U i = first; i < end; i++) {
        I64 v = paired(&c, i);
        if (v < lo) lo = v;
        if (v > hi) hi = v;
    }
    double factor = 1000.0 / (q*dy);
    out[0] = nearest(wide(hi)*factor);
    out[1] = nearest(wide(lo)*factor);
    out[4] = -lo > hi ? out[1] : out[0];
    out[5] = out[0] - out[1];
    if (hi == lo) {
        if (fine)
            goto magnified;
        out[2] = out[0];
        out[3] = lo < 0 ? -out[0] : out[0];
        return;
    }

    /* Hysteresis confirms the edge. Interpolate the midpoint crossing
       on the actual bracketing pair, never at the confirmation threshold.
       Count only cycles with both boundaries observed. */
    double middle = (wide(hi)+wide(lo))*.5, band = (wide(hi)-wide(lo))/32;
    double sum = 0, energy = 0, previous = 0, candidate = 0;
    double edgeSum = 0, edgeEnergy = 0;
    U edgeIndex = 0;
    double last = 0, positive = 0;
    /* A variable-width PWM may have stable rising edges only. Keep both
       candidate cycles so the quieter polarity determines all six fields. */
    struct cycle {
        double origin, end, rise, high, shortest, longest;
        double sum0, energy0, sum1, energy1;
        U start, stop;
    } periods[2];
    U edges = 0;
    int side = 0;
    for (U i = first; i < end; ++i) {
        double x = wide(paired(&c, i));
        double y = x-middle;
        if (!side) {
            if (y >= band) side = 1;
            if (y <= -band) side = -1;
        } else if (side*y <= 0) {
            if (side*previous > 0) {
                candidate = i-1 + previous/(previous-y);
                /* The confirming sample can be much later on a slow
                 * ramp. Keep the half-open energy window aligned with
                 * the actual crossing, including a plateau at the level. */
                edgeIndex = i;
                edgeSum = sum;
                edgeEnergy = energy;
            }
            if (side*y <= -band) {
                struct cycle *period = &periods[edges & 1];
                if (edges && side > 0)
                    positive += candidate-last;
                if (edges < 2) {
                    period->origin = candidate;
                    period->rise = positive;
                    period->start = edgeIndex;
                    period->sum0 = edgeSum;
                    period->energy0 = edgeEnergy;
                    period->shortest = 1e9;
                    period->longest = 0;
                } else {
                    double dt = candidate-period->end;
                    if (dt < period->shortest) period->shortest = dt;
                    if (dt > period->longest) period->longest = dt;
                    period->high = positive;
                    period->stop = edgeIndex;
                    period->sum1 = edgeSum;
                    period->energy1 = edgeEnergy;
                }
                period->end = candidate;
                last = candidate;
                ++edges;
                side = -side;
            }
        }
        sum += x;
        energy += x*x;
        previous = y;
    }
    U n = end-first, ratio = GET(U,0x55c);
    double rate = wide(GET(I64,0x530));
    if (ratio < 10000)
        ratio = 10000;
    if (edges >= 3 && rate >= 100) {
        struct cycle *p = periods;
        if (edges >= 6 && p[1].longest - p[1].shortest < p[0].longest - p[0].shortest)
            ++p;
        U cycles = (edges-1-(p != periods))/2;
        double high = p->high - p->rise, elapsed = p->end - p->origin;
        if (!(high > 0 && high < elapsed) || elapsed*10000 < 2.0*cycles*ratio ||
            /* With just one period, a whole cycle of silence at
               either end contradicts repetition. Use all confirmed
               edges before trimming, plus one sample of uncertainty. */
            (cycles == 1 && (elapsed*3 < n ||
                 periods[0].origin-first > elapsed+1 || end-1-last > elapsed+1)) ||
            (edges >= 6 && p->longest > 2*p->shortest))
            goto voltage;
        double ticks = 1e15 / (rate*cycles);
        out[6] = nearest(rate*cycles/elapsed);
        out[7] = nearest(elapsed*ticks);
        out[8] = nearest(high*ticks);
        out[9] = out[7]-out[8];
        out[10] = nearest(10000*high/elapsed);
        out[11] = 10000-out[10];
        n = p->stop-p->start;
        sum = p->sum1-p->sum0;
        energy = p->energy1-p->energy0;
        goto sampled;
    }
voltage:
    if (fine)
        goto magnified;
sampled:
    out[2] = nearest((sum/n)*factor);
    out[3] = nearest(__builtin_sqrt(energy/n)*factor);
    return;
magnified:
    zoom_values(out, &c, &w, q*dy, left, right-1);
}
