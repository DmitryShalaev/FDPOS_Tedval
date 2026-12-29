/* DPOS350P. Generate one cycle in the original DAC and preview buffers.
   G-6 is the actual FPGA period. The generator is clocked at n * Hz. */
#include <stdint.h>
typedef unsigned U;
typedef uint16_t H;
#define G(t, o) (*(volatile t *)(0x42e42880u + (o)))
#define DAC ((H *)0x42e4093au)
#define LCD ((H *)0x42e3f992u)
#define CAP ((const H *)0x42e418dau)
#define TAU 6.2831853071795864769
#define SIN(x) ((double (*)(double))0x40066535u)(x)
#define COS(x) ((double (*)(double))0x40066531u)(x)
#define EXP(x) ((double (*)(double))0x40068f09u)(x)

static U bound(U x, U low, U high)
{
    return x < low ? low : x > high ? high : x;
}

static void flat(H *out, U n, U value)
{
    for (U i = 0; i < n; ++i)
        out[i] = value;
}

/* The ADC is stored as screen y, with positive voltages pointing up.
   Interpolate through both endpoints on expansion. On compression take
   the area of each rational interval so narrow pulses cannot disappear
   simply by falling between the selected indices. */
static void captured(H *out, U n, U mid, U span)
{
    U m = G(H, -4);
    if (!m || m > 2000) {
        flat(out, n, mid);
        return;
    }
    U lo = 65535, hi = 0;
    for (U j = 0; j < m; ++j) {
        U v = CAP[j];
        if (v < lo)
            lo = v;
        if (v > hi)
            hi = v;
    }
    if (hi == lo || !span) {
        flat(out, n, mid);
        return;
    }
    U d = n > m ? n - 1 : m;
    double factor = (2.0 * span) / (d * (hi - lo));
    for (U i = 0; i < n; ++i) {
        U sum;
        if (n > m) {
            U pos = i * (m - 1), j = pos / d, rem = pos % d;
            sum = (hi - CAP[j]) * (d - rem);
            if (rem)
                sum += (hi - CAP[j + 1]) * rem;
        } else {
            U p = i * m, end = p + m, j = p / n;
            sum = 0;
            while (p < end) {
                U edge = (j + 1) * n;
                if (edge > end)
                    edge = end;
                sum += (hi - CAP[j++]) * (edge - p);
                p = edge;
            }
        }
        out[i] = mid - span + (U)(sum * factor + 0.5);
    }
}

/* Non-sinusoidal shapes do not all attain their mathematical extrema
   on an integer grid. Use the actual extrema of this cycle. The scratch
   is the destination itself, in a temporary 16-bit scale. */
static void normalize(H *out, U n, U mid, U span, U lo, U hi)
{
    if (lo == hi) {
        flat(out, n, mid);
        return;
    }
    U d = hi - lo;
    for (U i = 0; i < n; ++i)
        out[i] = mid - span + ((out[i] - lo) * (2 * span) + d / 2) / d;
}

/* sin(k*t) and cos(k*t) by complex multiplication. The coefficients
   for waveform 12 retain the phases 4.72, 9.44 and 14.16 radians. */
static double composite(U kind, double s, double c, double x)
{
    double s2 = 2*s*c, c2 = c*c - s*s;
    double s3 = s2*c + c2*s, c3 = c2*c - s2*s;
    double s4 = 2*s2*c2, c4 = c2*c2 - s2*s2;
    double s5 = s4*c + c4*s;
    if (kind == 9)
        return x*x * s5;
    if (kind == 11)
        return (s + s2 + s3 + s4 + s5) * 0.2;
    return (s + 0.007610946134148*s2 - 0.999971036330025*c2
              - 0.999884146997886*s3 - 0.015221451386432*c3
              + 0.7*(-0.022831074900527*s4 + 0.999739337036853*c4)) * 0.25;
}

static void harmonic(H *out, U n, U mid, U span, U kind, double phase)
{
    double da = (kind == 7 ? TAU / 2 : TAU) / n, ds = SIN(da), dc = COS(da);
    double s = phase ? SIN(phase) : 0, c = phase ? COS(phase) : 1;
    U lo = 65535, hi = 0;
    double dx = 1.0 / n;
    for (U i = 0; i < n; ++i) {
        double y;
        if (!kind) {
            /* Retain the manufacturer's frequency-dependent phase, DAC
               scaling and analogue response compensation for the sine. */
            double level = span * s;
            out[i] = mid + (int)(level + (level < 0 ? -0.5 : 0.5));
        } else {
            if (kind == 6)
                y = s < 0 ? 0 : s;
            else if (kind == 7)
                y = s;
            else
                y = composite(kind, s, c, dx * i);
            U v = (U)(32767 + 32766 * y + 0.5);
            if (v < lo)
                lo = v;
            if (v > hi)
                hi = v;
            out[i] = v;
        }
        double next = s * dc + c * ds;
        c = c * dc - s * ds;
        s = next;
    }
    if (kind)
        normalize(out, n, mid, span, lo, hi);
}

static void cycle(H *out, U n, U mid, U span, U kind, U points, U duty, double phase)
{
    if (!n)
        return;
    if (!span) {
        flat(out, n, mid);
        return;
    }
    if (kind == 1) {
        U high = (duty * n + 500) / 1000;
        U edge = out == DAC && n >= 6 ? 3 : n >= 2 ? 1 : 0;
        high = bound(high, edge, n - edge);
        flat(out, high, mid + span);
        flat(out + high, n - high, mid - span);
    } else if (kind == 2) {
        /* Odd lengths split into two different slopes. Include each
           extremum once and keep the discrete mean at the DAC centre. */
        U split = n / 2, base = mid - span, rise = 2 * span;
        for (U i = 0, q = split / 2; i < split; ++i, q += rise)
            out[i] = base + q / split;
        for (U i = n, q = (n - split) / 2; i > split; q += rise)
            out[--i] = base + (q + rise) / (n - split);
    } else if (kind == 3 || kind == 4) {
        U d = n > 1 ? n - 1 : 1, base = mid - span;
        if (kind == 3) {
            for (U i = 0, q = d / 2; i < n; ++i, q += 2 * span)
                out[i] = base + q / d;
        } else {
            for (U i = n, q = d / 2; i; q += 2 * span)
                out[--i] = base + q / d;
        }
    } else if (kind == 10) {
        U half = n / 2;
        out[0] = mid - span;
        for (U i = 1; i <= half; ++i) {
            U level = (U)(2 * span * __builtin_sqrt((double)i / half) + 0.5);
            out[i] = out[n - i] = mid - span + level;
        }
    } else if (kind == 5) {
        U steps = points >= 25 && points < 50 ? points / 5 : 10;
        if (points < 200 && points % steps > 5)
            ++steps;
        U height = 2 * span / (steps - 1);
        for (U j = 0, i = 0; j < steps; ++j) {
            U end = ((j + 1) * n + steps - 1) / steps;
            flat(out + i, end - i, mid - span + j * height);
            i = end;
        }
    } else if (kind == 8 && n > 1) {
        double growth = EXP(5.995 / (n - 1)), v = 1;
        double scale = 2 * span / (EXP(5.995) - 1);
        for (U i = 0; i < n; ++i) {
            out[i] = mid - span + (U)((v - 1) * scale + 0.5);
            v *= growth;
        }
    } else if (kind == 14)
        captured(out, n, mid, span);
    else if (kind < 13 && n > 1)
        harmonic(out, n, mid, span, kind, phase);
    else
        flat(out, n, mid);
}

void build_cycle(void)
{
    if (*(volatile unsigned char *)0x42e68bc7u)
        return;
    U hz = G(U, 0), kind = hz ? G(uint8_t, -2) : 13;
    U mid = bound(G(U, 76), 0, 16383);
    U span = bound(G(U, 52), 0, mid < 8192 ? mid : 16383 - mid);
    U n = G(H, -6);
    U duty = bound(G(U, 12), 1, 999);
    double phase = 0;
    if (!n || n > 2000) {
        n = 2;
        kind = 13;
    } else if (!kind) {
        if (hz >= 25000000) {
            n = 2;
            phase = TAU / 4;
        } else if (hz >= 22000000) {
            n = 4;
            phase = 0.5;
        } else if (hz >= 20000000) {
            n = 5;
            phase = 0.2;
        } else if (hz >= 17000000) {
            n = 6;
            phase = 0.4;
        }
    } else if (kind == 1 && n >= 6) {
        U high = bound((duty * n + 500) / 1000, 3, n - 3);
        /* Show the duty realizable on this FPGA grid. At n > 1000
           multiple counts may share a label. Repeated updates are stable. */
        duty = (high * 1000 + n / 2) / n;
        G(U, 12) = duty;
    }
    G(H, -6) = n;
    cycle(DAC, n, mid, span, kind, n, duty, phase);
    U w = *(volatile H *)0x42e40932u, h = *(volatile H *)0x42e40934u;
    U reps = *(volatile H *)0x42e40938u;
    if (!reps || w > 2000 || reps > w || h > 600) {
        /* The caller inverts and repeats this cycle in the same buffer. */
        *(volatile H *)0x42e40932u = 0;
        *(volatile H *)0x42e40938u = 1;
    } else
        cycle(LCD, w / reps, h / 2, h / 2, kind, n, duty, 0);
}
