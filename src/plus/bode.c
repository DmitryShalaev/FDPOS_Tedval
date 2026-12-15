/* DPOS350P / FDPOS_Tedval 0.2.7 only. Compiled Thumb-2, VFP hard-float.
   Functions use separate, bounded regions in the original Bode module. */
typedef unsigned int U;
typedef unsigned short H;
typedef signed short I;
#define AT(T, p) (*(volatile T *)(p))
#define B 0x42e180c8u
#define S 0x40544e68u
#define TO 0x42e68bb0u
#define X(x) AT(unsigned char, B + (x))
#define W(x) AT(U, B + (x))
#define H16(x) AT(H, B + (x))
#define D(x) AT(double, B + (x))
#define PH(i) AT(I, B + 0x7d68u + 2 * (i))
#define DB(i) D(0x3ee8u + 8 * (i))
#define RATIO(i) D(0x68u + 8 * (i))
#define MISSING (-32768)
#define CALL0(p) ((void (*)(void))(p))()
#define TOUCH(x) AT(unsigned char, TO + (x))
typedef struct {
    double x, y;
} Vector;
#define ONE(p, x) ((double (*)(double))(p))(x)
#define SQ(x) ((x) * (x))

/* Determine a coherent DFT bin on CH1, independent of DC offset. Restrict
   buffer accesses to the same margins as the factory phase routine. */
__attribute__((noinline, section(".project"))) static void project(Vector *z)
{
    U step = AT(U, S + 0x558), n = AT(U, S + 0x2b0);
    const H *a = (const H *)0x42ac7cf4u, *b = a + 201000;
    if (!step || n > 201000 || n / step < 120)
        return;
    U begin = step * 50, end = n - begin;
    int lo = 65535, hi = 0, lb = 65535, hb = 0;
    for (U i = begin; i < end; i += step) {
        int v = a[i], w = b[i];
        if (v < lo)
            lo = v;
        if (v > hi)
            hi = v;
        if (w < lb)
            lb = w;
        if (w > hb)
            hb = w;
    }
    int mid = (lo + hi) / 2, arm = (lo + mid) / 2;
    U first = 0, last = 0, count = 0, ready = 0;
    for (U i = begin; i < end; i += step) {
        if (a[i] < arm)
            ready = 1;
        if (ready && a[i] >= mid) {
            if (!count)
                first = i;
            last = i;
            count++;
            ready = 0;
        }
    }
    if (count < 3 || hb == lb)
        return;
    U len = (last - first) / step;
    if (len < (count - 1) * 4)
        return;
    double w = 6.283185307179586 * (count - 1) / len;
    double c = ONE(0x40066531u, w), s = ONE(0x40066535u, w);
    double ca = 0, sa = 0, cb = 0, sb = 0, co = 1, si = 0;
    for (U i = first; i < last; i += step) {
        double u = a[i], v = b[i];
        ca += u * co;
        sa += u * si;
        cb += v * co;
        sb += v * si;
        double t = co * c - si * s;
        si = si * c + co * s;
        co = t;
    }
    /* Reject incoherent or flat inputs. Coherent sine peaks are ~0.25*N*pp. */
    if (ca * ca + sa * sa < SQ((double)(hi - lo) * len / 16) ||
        cb * cb + sb * sb < SQ((double)(hb - lb) * len / 16))
        return;
    double x = ca * cb + sa * sb, y = sa * cb - ca * sb;
    double r = __builtin_sqrt(x * x + y * y);
    if (r > 0) {
        z->x += x / r;
        z->y += y / r;
    }
}

/* Short atan on the smaller ratio, expanded by quadrant. */
__attribute__((noinline, section(".degrees"))) static double degrees(Vector z)
{
    double x = __builtin_fabs(z.x), y = __builtin_fabs(z.y);
    double r = x >= y ? y / x : x / y;
    double q = r * r;
    double a = r * (57.2859 + q * (-18.946 + q * (10.321 + q * (-4.879 + q * 1.221))));
    if (y > x)
        a = 90 - a;
    if (z.x < 0)
        a = 180 - a;
    return z.y < 0 ? -a : a;
}
/* The factory builds an evenly spaced frequency table at 0x40037b48.
   The fourth word is a count, not the last index. Select the nearer
   calibration record, with ties going to the upper frequency. During
   calibration, bypass correction without erasing the previous table. */
__attribute__((noinline, used, section(".lookup"))) void lookup(const U *table, U f)
{
    double gain = 1, delay = 0;
    U step = table[2];
    if (!X(0xad18) && step && f >= table[0] && f <= table[1]) {
        U i = (f - table[0] + step / 2) / step;
        if (i < table[3] && i < 300) {
            gain = AT(double, (U)table + 0x4c0 + 8 * i);
            delay = AT(double, (U)table + 0xe20 + 8 * i);
            if (!(gain > 0))
                gain = -1; /* invalid coefficient: reject the point, avoid division by zero */
        }
    }
    D(0xad08) = gain;
    D(0xad10) = delay;
}

/* A single lost input used to save an infinite or zero correction, even
   when the rest of the calibration looked good. Only the complete sweep
   may reach the stock copy and save routines. Keep its delay convention. */
__attribute__((noinline, used, section(".calpoint"))) U cal_point(U i)
{
    double a = D(0xacf8), b = D(0xad00);
    X(0xad19) = a > 5000;
    X(0xad1a) = b > 5000;
    if (!(a > 5000 && b > 5000)) {
        X(0x47) = 0;
        return 0;
    }
    RATIO(i) = b / a;
    ((void (*)(U))0x40039c08u)(i);
    return 1;
}

/* Validate the inclusive loop bounds before the original sweep divides by
   the step count or issues a generator request. */
__attribute__((noinline, used, section(".take"))) void sweep(void)
{
    if (TOUCH(0x17))
        return;
    U lo = W(0x54), hi = W(0x58), n = W(0x5c);
    if (!n || n > 500 || lo < 10 || lo > hi || hi > 50000000) {
        X(0x47) = 0;
        return;
    }
    CALL0(0x4003a314u);
}

/* In Bode, timebase 33 (50 ms/div) would reach the slow dispatcher.
   Its window filter rejects the analyzer, returning stale A/B results.
   Keep the selected period and generator frequency, use full records for
   this one point only. Restore the normal Roll threshold even on Stop.
   The factory calibration call is deliberately not redirected here. */
__attribute__((noinline, used, section(".take"))) void take(U f)
{
    volatile unsigned char *threshold = (volatile unsigned char *)(S + 0x2a9);
    U saved = *threshold;
    if (f < 40 && saved == 33) {
        *threshold = 34;
        ((void (*)(U))0x4003a044u)(f);
        *threshold = saved;
    } else {
        ((void (*)(U))0x4003a044u)(f);
    }
}
__attribute__((noinline, used, section(".measure"))) void measure(U i)
{
    if (i >= 2000)
        return;
    Vector z = {0, 0};
    double sum = 0;
    U good = 0, f = AT(U, 0x42e42880u);
    /* Existing first capture, two more at the same frequency. Use the
       stock point handler (including autorange and cancel) for each. */
    for (U j = 0; j < 3; j++) {
        if (j)
            take(f);
        if (!X(0x47))
            return;
        double a = D(0xacf8), b = D(0xad00);
        /* Count a recovered signal on either repeat as well. */
        if (a > 5000)
            X(0xad19) = 1;
        if (b > 5000)
            X(0xad1a) = 1;
        if (a > 0 && b > 0) {
            double r = b / a;
            if (r > 1e-10 && r < 1e10) {
                sum += r;
                good++;
                project(&z);
            }
        }
    }
    int v = MISSING;
    if (z.x * z.x + z.y * z.y > 2.25) {
        /* Factory calibration stores positive time delay. Its measurement
           function is untouched. Offset has opposite sign to arg(CH2/CH1). */
        double p = degrees(z) + D(0xad10);
        if (p >= -540 && p <= 540) {
            v = (int)(p + (p >= 0 ? 0.5 : -0.5));
            int prev = i ? PH(i - 1) : 0;
            if (prev == MISSING)
                prev = 0;
            while (v - prev > 180)
                v -= 360;
            while (v - prev < -180)
                v += 360;
            if (v > 800 || v < -800)
                v = MISSING;
        }
    }
    double r = good ? sum / good : 0;
    RATIO(i) = r;
    DB(i) = good ? 20 * ONE(0x4005dad1u, r) : MISSING;
    PH(i) = (I)v;
}

/* Keep the factory input warning visible on a failed sweep, without
   plotting a fictitious response or stale values from an aborted run. */
__attribute__((noinline, section(".value"))) static U samples(void)
{
    U n = W(0x5c);
    return n && n <= 500 && X(0x47) && X(0xad19) && X(0xad1a) ? n + 1 : 0;
}
__attribute__((noinline, section(".value"))) static double val(U ph, U i)
{
    return ph ? PH(i) : DB(i);
}
static inline U row(U ph, U i)
{
    return (ph ? 0x9cc0 : 0x8d20) + 2 * i;
}
/* Position is x/width on the same log axis as the cursor. */
__attribute__((noinline, section(".interpolate"))) static double interp(U ph, U x, U count, U w)
{
    if (!count)
        return MISSING;
    U p = x * (count - 1), i = p / w, t = p % w;
    double u = val(ph, i);
    if (!t)
        return u;
    double v = val(ph, i + 1);
    return u == MISSING || v == MISSING ? MISSING : u + (v - u) * t / w;
}
__attribute__((noinline, used, section(".plot"))) void plot(void)
{
    U w = H16(4), h = H16(6);
    if (TOUCH(0x17))
        return;
    if (!X(0x45) && w <= 2000 && h > 8) {
        U count = samples();
        for (U ph = 0; ph < 2; ph++) {
            double lo = 1000, hi = -1000;
            for (U i = 0; i < count; i++) {
                double v = val(ph, i);
                if (v == MISSING)
                    continue;
                if (v < lo)
                    lo = v;
                if (v > hi)
                    hi = v;
            }
            double mid = (lo + hi) * 0.5, span = (hi - lo) * 1.25;
            double minspan = h / (ph ? 3.0 : 25.0);
            if (span < minspan)
                span = minspan;
            double top = mid + span * 0.5, scale = h / span;
            D(16 + 16 * ph) = top;
            D(24 + 16 * ph) = top - span;
            for (U x = 0; x < w; x++) {
                double v = interp(ph, x, count, w);
                H16(row(ph, x)) = v == MISSING ? 0 : (H)((top - v) * scale + 0.5);
            }
        }
    }
    CALL0(0x40038374u); /* draw grid after calculating the current axes */
}
__attribute__((noinline, used, section(".cursors"))) void cursors(void)
{
    U w = H16(4);
    if (TOUCH(0x17) || !X(0xac60) || !w)
        return;
    U count = samples();
    for (U k = 0; k < 3; k++) {
        U out = 0xac70 + k * 24;
        for (U j = 0; j < 2; j++) {
            U x = W(0xac64 + j * 4);
            if (x > w)
                x = w;
            D(out + 8 * j) =
                k ? interp(k - 1, x, count, w)
                  : ((double (*)(double, double))0x4005d4a5u)(10.0, D(0x8d08) + D(0x8d18) * x / w);
        }
        double a = D(out), b = D(out + 8);
        D(out + 16) = a == MISSING || b == MISSING ? MISSING : __builtin_fabs(a - b);
    }
}
__attribute__((noinline, used, section(".drawline"))) void line(U x, U y0, U y1)
{
    if (X(0x47) && y0 > H16(2))
        ((void (*)(U, U, U))0x4002ebc8u)(x, y0, y1);
}

/* Original phase formatter clamps both the axis and cursor to +/-180.
   The ordinary numeric formatter has identical precision up to 999. */
#define TEXT(x, y, p) ((void (*)(U, U, const char *))0x4002ce7cu)(x, y, p)
#define NUM(p, x, y, s, v) ((void (*)(U, U, U, double))(p))(x, y, s, v)
#define INK(c) ((void (*)(U))0x4002ea38u)(c)
#define FONT(c) ((void (*)(U))0x4002dc40u)(c)
#define WIDTH AT(H, 0x42e68be4u)
__attribute__((noinline, used, section(".angle"))) void angle(U x, U y, U sign, double v)
{
    if (__builtin_fabs(v) > 999.0) {
        TEXT(x, y, "--");
        return;
    }
    NUM(0x40038c00u, x, y, sign, v);
    TEXT(x + WIDTH + 4, y, "deg");
}
__attribute__((noinline, used, section(".readouts"))) void readouts(void)
{
    for (U j = 0; j < 3; j++) {
        U x = H16(0) + 10, y = H16(2) + H16(6) - 55 + 17 * j;
        U o = 0xac70 + 8 * j;
        INK(0xbbbbbb);
        FONT(j == 0 ? 4 : 3);
        TEXT(x, y, "C1 \0C2 \0DC " + 4 * j);
        x += WIDTH - (j != 0 ? 2 : 0);
        FONT(2);
        TEXT(x, y, "= ");
        x += WIDTH;
        double f = D(o), g = D(o + 24), p = D(o + 48);
        /* Fixed columns match the other overlays, including missing values.
           Avoid formatting each frequency a second time to obtain its width. */
        NUM(0x40038e40u, x, y, 0, f);
        x = H16(0) + 154;
        INK(0xff8800);
        if (g == MISSING)
            TEXT(x, y, "--");
        else
            NUM(0x40038dacu, x, y, j != 2, g);
        INK(0x88ff);
        angle(x + 94, y, j != 2, p);
    }
}
#include "pages.inc"
