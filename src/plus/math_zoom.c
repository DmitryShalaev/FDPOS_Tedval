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
    if (i + 1 < (unsigned)w->end)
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

/* Called only for a magnified view containing at most one sample center.
   Integrate the one or two linear pieces without scanning every column.
   There cannot be a measured cycle here. Pulse fields remain zero. */
void zoom_values(I64 *out, const struct conversion *c, const struct window *w, unsigned divisor)
{
    unsigned width = *(volatile unsigned short *)0x40544e70;
    I64 left = w->position, right = left + (width - 2) * w->step;
    if (left < w->first_q16)
        left += (w->first_q16 - left + w->step - 1) / w->step * w->step;
    if (right >= w->end_q16)
        right -= (right - w->end_q16 + w->step) / w->step * w->step;
    if (right < left)
        return;
    /* Integrate over the same quantized abscissae as the plotted samples. */
    left &= ~15LL;
    right &= ~15LL;
    I64 knot = (left + 65535) & ~65535LL;
    if (knot >= right)
        knot = right;
    double scale = 1000.0 / divisor;
    double a = sample(c, w, left) * scale;
    double b = sample(c, w, right) * scale;
    double mid = knot == right ? b : knot == left ? a : sample(c, w, knot) * scale;
    double low = a < b ? a : b, high = a > b ? a : b;
    if (mid < low) low = mid;
    if (mid > high) high = mid;
    double t = left == right ? 1 : (double)(unsigned)(knot - left) / (unsigned)(right - left);
    double ms = t * a * (a + mid) + mid * mid + (1 - t) * b * (b + mid);
    out[0] = nearest(high);
    out[1] = nearest(low);
    out[2] = nearest((t * a + mid + (1 - t) * b) * .5);
    out[3] = nearest(__builtin_sqrt(ms / 3));
    out[4] = -low > high ? out[1] : out[0];
    out[5] = out[0] - out[1];
}
