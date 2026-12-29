/* Tedval v0.2.7 projects the Math trace between adjacent sample words.
   The one-word case used to report a constant even on a visible ramp. */
#include "../math_samples.h"

typedef long long I64;

/* Same Q12 fraction and truncation as column_range in math_samples.c.
   Read the committed conversion from the existing measurement frame. */
static double sample(const struct conversion *c, const struct window *w, I64 x)
{
    I64 (*read)(const struct conversion *, unsigned) = (void *)0x4007a574;
    unsigned i = x >> 16;
    I64 a = read(c, i);
    if (((unsigned)x & 65520) && i + 1 < (unsigned)w->end)
        a += (read(c, i + 1) - a) * (((unsigned)x & 65535) >> 4) / 4096;
    /* VFPv3 converts one word at a time. Avoid importing the software
       floating-point library into this fixed-size ARM region. */
    return (int)(a >> 32) * 0x1p32 + (unsigned)a;
}

static I64 nearest(double x)
{
    double mag = __builtin_fabs(x) + .5;
    unsigned hi = (unsigned)(mag * 0x1p-32);
    I64 n = ((I64)hi << 32) | (unsigned)(mag - hi * 0x1p32);
    return x < 0 ? -n : n;
}

/* Only for a short magnified view without a measured cycle. Integrate
   the line drawn on the LCD at its knots, including fractional start
   and end segments. Longer windows use the actual sample energy. */
static void zoom_values(I64 *out, const struct conversion *c, const struct window *w,
                        unsigned divisor, I64 left, I64 right)
{
    double scale = 1000.0 / divisor;
    double a = sample(c, w, left);
    double low = a, high = a, sum = 0, energy = 0;
    for (I64 x = left; x < right; ) {
        I64 next = (x | 65535LL) + 1;
        if (next > right)
            next = right;
        double b = sample(c, w, next);
        double length = (unsigned)(next - x);
        if (b < low) low = b;
        if (b > high) high = b;
        sum += length * (a + b);
        energy += length * (a*a + a*b + b*b);
        a = b;
        x = next;
    }
    out[0] = nearest(high * scale);
    out[1] = nearest(low * scale);
    if (left == right) {
        out[2] = out[0];
        out[3] = out[0] < 0 ? -out[0] : out[0];
    } else {
        double duration = (unsigned)(right - left);
        out[2] = nearest(sum * scale / (2 * duration));
        out[3] = nearest(__builtin_sqrt(energy / (3 * duration)) * scale);
    }
    out[4] = -low > high ? out[1] : out[0];
    out[5] = out[0] - out[1];
}

#include "math_values.inc"
