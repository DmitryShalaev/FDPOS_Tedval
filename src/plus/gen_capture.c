/* One active frame for the on-device GEN wizard. No USB I/O. */
#include <stdint.h>
#include "api.h"

#define S(t, o) (*(volatile t *)(uintptr_t)(0x40544e68u + (o)))

static int absval(int x)
{
    return x < 0 ? -x : x;
}

/* The wizard centres both 1x inputs. Keep fractional pixels until the
   final conversion to mV, using the same frame for DC and plateaux. */
static int paired_mv(unsigned sum, unsigned n, unsigned uv_per_div)
{
    double v = ((double)sum - n * (251 * 64)) * uv_per_div / (n * (64.0 * 63 * 1000));
    return (int)(v + (v < 0 ? -0.5 : 0.5));
}

/* plateau is 0 for DC, +1 for high, -1 for low.
   pairedGain is the expected range index for paired Q6 measurements. */
__attribute__((section(".gen_entry")))
int gen_channel(int ch, int plateau, int pairedGain, int *mv)
{
    if ((unsigned)ch > 1 || !S(unsigned char, ch ? 0x102 : 0x3e) || S(unsigned char, ch ? 0x103 : 0x3f) ||
        S(unsigned char, 0x3c))
        return 0;
    unsigned count = S(unsigned, 0x454), start = S(unsigned, 0x2c4);
    if (count < 32 || count > 65535 || start >= 201000 || count > 201000 - start ||
        S(unsigned, ch ? 0x264 : 0x1bc) != 6)
        return 0;
    const volatile uint16_t *p = (void *)((ch ? 0x42b29f44u : 0x42ac7cf4u) + 2 * start);
    uint16_t bins[502];
    for (unsigned i = 0; i < 502; ++i)
        bins[i] = 0;
    /* Periodic striding can select just one bank. For the entire valid
       meter range the histogram counts and total fit in 16 and 32 bits. */
    unsigned n = count;
    unsigned total = 0;
    for (unsigned i = 0; i < count; ++i) {
        unsigned q = p[i], x = q >> 6;
        if (x < 2 || x >= 502)
            return 0;
        bins[x]++;
        total += q;
    }
    int lo = 0, hi = 0;
    unsigned sum = 0;
    for (int i = 0; i < 502; i++) {
        sum += bins[i];
        if (sum * 4 < n)
            lo = i + 1;
        if (sum * 4 >= 3 * n) {
            hi = i;
            break;
        }
    }
    /* The stock Vavg path can round samples to pixels before summing.
       Keep the same estimator for single-input and legacy zero records. */
    unsigned offset = ch * 192;
    uint64_t scale = S(uint64_t, offset + 0x50);
    if (!scale || scale > 1000000)
        return 0;
    if (pairedGain) {
        if (pairedGain != 4 && (pairedGain < 9 || pairedGain > 11))
            return 0;
        if (S(uint8_t, ch ? 0x105 : 0x41) != pairedGain ||
            S(uint8_t, ch ? 0x104 : 0x40) || S(unsigned, offset + 0xe0) != 32 ||
            S(unsigned, offset + 0x60) != 251 || S(uint16_t, 0x20) != 63 ||
            scale != (pairedGain == 4 ? 1000000u : 5000u << (11 - pairedGain)))
            return 0;
    }
    int64_t raw = S(int64_t, ch ? 0xa18 : 0x9b8);
    if (raw < INT32_MIN + 500 || raw > INT32_MAX - 500)
        return 0;
    int uv = raw;
    int mean = (uv + (uv < 0 ? -500 : 500)) / 1000;
    if (!plateau) {
        if (hi - lo > 4)
            return 0;
        *mv = pairedGain ? paired_mv(total, n, (unsigned)scale) : mean;
        return 1;
    }
    if (hi <= lo + 4)
        return 0;
    /* A residual DC error may put 0 V on a plateau of the 20 mVpp
       square. Centre the trigger on CH1 before counting edges again.
       Keep the middle half of the span as a dead band against jitter. */
    if (pairedGain >= 9 && !ch && !S(uint8_t, 0x27c)) {
        int mid = (lo + hi + 1) / 2;
        if (absval(mid - S(uint16_t, 0x27e)) > (hi - lo) / 4) {
            S(uint16_t, 0x27e) = mid;
            ((void (*)(void))0x4003e708)();
            return 0;
        }
    }
    uint64_t mhz = S(uint64_t, ch ? 0xa38 : 0x9d8);
    if (mhz < 975000 || mhz > 1025000)
        return 0;
    int upper = plateau > 0;
    unsigned sumPlateau = 0, nPlateau = 0;
    for (unsigned i = 0; i < count; ++i) {
        unsigned q = p[i];
        if (absval((int)(q >> 6) - (upper ? hi : lo)) <= 2) {
            sumPlateau += q;
            nPlateau++;
        }
    }
    if (8 * nPlateau < n)
        return 0;
    if (pairedGain)
        *mv = paired_mv(sumPlateau, nPlateau, (unsigned)scale);
    else {
        /* Apply the measured Vavg and plateau deviation before rounding. */
        double delta = (double)sumPlateau / nPlateau - (double)total / n;
        double v = (uv + delta * (unsigned)scale / (64.0 * 63)) / 1000;
        *mv = (int)(v + (v < 0 ? -0.5 : 0.5));
    }
    return 1;
}
