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

typedef struct {
    double ca, sa, cb, sb, sum_a, sum_b, energy_a, energy_b;
    U swing_a, swing_b, length;
} Spectrum;

/* Calibration at 1..50 MHz stores a peak-to-peak ratio. Keep that path
   intact. Below the calibrated band the reference and response share the
   same Goertzel bin, so their magnitude ratio needs no window correction.
   The scale per division includes each channel's selected probe factor. */
__attribute__((noinline, section(".transfer"))) static double transfer(
    Vector *z, const Spectrum *p, double calibrated)
{
    double ca = p->ca, sa = p->sa, cb = p->cb, sb = p->sb;
    double aa = ca * ca + sa * sa, bb = cb * cb + sb * sb, n = p->length;
    /* Reject overload, a lost signal or poor coherence during calibration
       too. A saved gain is still the Vpp ratio used by existing tables. */
    if (aa < SQ((double)p->swing_a * n / 16) || bb < SQ((double)p->swing_b * n / 16) ||
        p->swing_a < 129 || p->swing_b < 129 ||
        aa < 0.48 * (n * p->energy_a - SQ(p->sum_a)) ||
        bb < 0.48 * (n * p->energy_b - SQ(p->sum_b)))
        return 0;
    double ratio = calibrated;
    if (!calibrated) {
        /* Remove the mean before checking AC energy. Require at least 96%
           of each input's AC energy at the same frequency, as on the PC. */
        U a = AT(U, S + 0x50), b = AT(U, S + 0x110);
        if (!a || !b)
            return 0;
        ratio = __builtin_sqrt(bb / aa) * b / a;
    }
    double x = ca * cb + sa * sb, y = sa * cb - ca * sb;
    double r = __builtin_sqrt(x * x + y * y);
    if (r > 0) {
        z->x += x / r;
        z->y += y / r;
    }
    return ratio;
}

/* The Q6 buffers are already interpolated at 100, 50 and 20 ns/div.
   Their grid rate (mHz) can be 2, 4 or 10 times the physical ADC rate.
   'samples' is counted before the DFT stride is applied. */
static __attribute__((noinline, section(".reference"))) double reference(U periods, U samples, double bin)
{
    U hz = AT(U, 0x42e42880u);
    if (!hz || !AT(U, S + 0xb2c) || !AT(U, S + 0xb48) ||
        AT(U, S + 0xb28) >= 503 || AT(U, S + 0xb44) >= 503)
        return -1;
    double measured = (AT(U, S + 0x530) + 4294967296.0 * AT(U, S + 0x534)) * periods;
    double command = (double)hz * 1000;
    double expected = (double)samples * command;
    double error = __builtin_fabs(measured - expected);
    if (error > 0.02 * expected)
        return -1;
    /* Quantizing two rising edges to the next grid sample can change
       their separation by less than one stride. A larger discrepancy
       calls for the observed frequency in the terminal phasor. */
    return error > command * AT(U, S + 0x558) ? bin : bin * expected / measured;
}

/* The coarse timebase stride is safe only for finding the analysis
   window. Summing all samples suppresses images near k * Fs/step +/- f.
   Include unfiltered power in the coherence test so a pure alias cannot
   turn back into a believable transfer. The production stride is 1..25. */
typedef unsigned long long Energy;
static inline __attribute__((always_inline)) void add_pair(const H *a, U *sum, Energy *power)
{
    U pair;
    __builtin_memcpy(&pair, __builtin_assume_aligned(a, 4), 4);
    __asm__("smlad %0, %2, %3, %0\n\t"
            "smlald %Q1, %R1, %2, %2"
            : "+&r"(*sum), "+&r"(*power)
            : "r"(pair), "r"(65537u)
            : "cc");
}

static __attribute__((noinline, section(".boxes"))) double box(
    const H *a, U step, Energy *energy)
{
    U sum = 0;
    Energy squares = *energy;
    /* Keep pair loads word-aligned, even on odd sample boundaries.
       All legal Q6 counts fit a positive signed halfword. */
    if ((U)a & 2) {
        sum = *a++;
        squares += sum * sum;
        step--;
    }
    const H *end = a + (step & ~1u);
    if (step & 2) {
        add_pair(a, &sum, &squares);
        a += 2;
    }
    while (a != end) {
        add_pair(a, &sum, &squares);
        add_pair(a + 2, &sum, &squares);
        a += 4;
    }
    if (step & 1) {
        U sample = *a;
        sum += sample;
        squares += sample * sample;
    }
    *energy = squares;
    return sum;
}

static __attribute__((noinline, section(".energy"))) double power(Energy e)
{
    return (U)e + 4294967296.0 * (U)(e >> 32);
}

/* Determine a coherent DFT bin on CH1, independent of DC offset. Restrict
   buffer accesses to the same margins as the factory phase routine. */
__attribute__((noinline, section(".project"))) static double project(Vector *z, double calibrated)
{
    U step = AT(U, S + 0x558), n = AT(U, S + 0x2b0);
    const H *a = (const H *)0x42ac7cf4u, *b = a + 201000;
    /* Upsampling cannot supply the four independent ADC samples per
       period required for transfer measurements. Check both clocks. */
    if (!step || step > 25 || n > 201000 || n / step < 120 ||
        AT(unsigned long long, S + 0x538) < 4000ull * AT(U, 0x42e42880u))
        return 0;
    U begin = step * 50, end = n - begin;
    U bottom = ~0u, top = 0;
    for (U i = begin; i < end; i += step) {
        /* ARMv7 GE flags compare the two unsigned Q6 channels in
           parallel. SEL keeps each lane's min/max without rounding
           or narrowing the 16-bit input. Keep compare and select in
           a single block so no intervening instruction can change GE. */
        U pair = a[i] | ((U)b[i] << 16), scratch;
        __asm__("usub16 %2, %3, %0\n\t"
                "sel %0, %0, %3\n\t"
                "usub16 %2, %3, %1\n\t"
                "sel %1, %3, %1"
                : "+&r"(bottom), "+&r"(top), "=&r"(scratch)
                : "r"(pair)
                : "cc");
    }
    U lo = (H)bottom, hi = (H)top, lb = bottom >> 16, hb = top >> 16;
    /* A flat or clipped record cannot substantiate the measured gain.
       Keep the same Q6 limits as the paired PC capture. */
    if (!lo || !lb || hi >= 32192 || hb >= 32192 || lo == hi || lb == hb)
        return 0;
    U mid = (lo + hi) / 2, arm = (lo + mid) / 2;
    U first = 0, last = 0, count = 0;
    for (U i = begin; i < end; i += step) {
        while (i < end && a[i] >= arm)
            i += step;
        while (i < end && a[i] < mid)
            i += step;
        if (i >= end)
            break;
        if (!count)
            first = i;
        last = i;
        count++;
    }
    if (count < 3)
        return 0;
    U len = (last - first) / step;
    if (len < (count - 1) * 4)
        return 0;
    /* The two-sample stride is faster as a full-rate transform.
       Also bypass the box if its magnitude-squared droop could exceed
       0.21% (at fewer than 40 coarse samples per period). */
    if (step == 2 || len < (count - 1) * 40) {
        step = 1;
        len = last - first;
    }
    double w = 6.283185307179586 * (count - 1) / len;
    double tone = reference(count - 1, last - first, w);
    if (!(tone > 0))
        return 0;
    double c = ONE(0x40066531u, w);
    /* Two Goertzel filters in binary64, one per channel. The common
       terminal phase cancels in CH2/CH1. The minus sign matches the
       factory buffer direction and the positive-delay calibration. */
    double t = 2 * c, u = 0, v = 0, p = 0, q = 0;
    double ma = 0, mb = 0;
    Energy ea = 0, eb = 0;
    for (U i = first; i < last; i += step) {
        double aa, bb;
        if (step == 1) {
            U ia = a[i], ib = b[i];
            aa = ia;
            bb = ib;
            ea += ia * ia;
            eb += ib * ib;
        } else {
            aa = box(a + i, step, &ea);
            bb = box(b + i, step, &eb);
        }
        double x = aa + t * u - p, y = bb + t * v - q;
        ma += aa;
        mb += bb;
        p = u;
        q = v;
        u = x;
        v = y;
    }
    /* Integer-bin recursion cancels DC. For x[n] = cos(tone*n + phase)
       the terminal combination u - exp(i*tone)*p cancels the opposite
       spectral image even when an edge is between two samples. Its common
       factor divides out of CH2/CH1. */
    c = ONE(0x40066531u, tone);
    double s = ONE(0x40066535u, tone);
    Spectrum bin = {u - c * p, -s * p, v - c * q, -s * q, ma, mb, power(ea), power(eb), hi - lo, hb - lb, last - first};
    return transfer(z, &bin, calibrated);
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
/* The five cuts separate the six factory calibration timebases.  A
   nearest-bin lookup may point at a cut, but must never compare phase
   across it or past either end of the factory table. */
static const unsigned char cuts[] = {195, 75, 35, 15, 3, 0, 246};
static __attribute__((noinline, section(".phase_bin"))) U interior(U i)
{
    /* Called only on a validated 246-point table with 0 <= i <= 245. */
    for (U j = sizeof cuts; j; )
        if (i + 1 - cuts[--j] < 2)
            return 0;
    return 1;
}

/* Reject an isolated, nearly inverted PHASE correction, not the measured
   transfer function. Require agreeing references on both sides. For two
   signed angles, abs(abs(a-b)-180) is 180 minus their circular distance.
   The existing phase validity gate accepts neither MISSING nor its sum
   with a measured angle. Gain, stored coefficients and training are intact. */
static __attribute__((noinline, section(".phase_distance"))) U opposite(int a, int b)
{
    return __builtin_abs(__builtin_abs(a - b) - 180);
}
/* The factory stores whole degrees. Ignore an unusable neighbour by
   putting it outside every possible opposition interval. */
static __attribute__((noinline, section(".phase_ref"))) int reference_deg(double x)
{
    return __builtin_fabs(x) <= 180 ? (int)x : 1000;
}
static __attribute__((noinline, section(".phase_guard")))
double phase_guard(volatile const double *q, double d)
{
    int a = reference_deg(q[-1]), b = reference_deg(q[1]);
    if (opposite(a, b) > 160 && opposite(a, (int)d) < 60 && opposite(b, (int)d) < 60)
        return MISSING;
    return d;
}

/* The factory builds an evenly spaced frequency table at 0x40037b48.
   The fourth word is a count, not the last index. Select the nearer
   calibration record on the active timebase, with ties going to the
   upper frequency. During calibration, bypass correction without erasing
   the previous table. */
__attribute__((noinline, used, section(".lookup"))) void lookup(const U *table, U f)
{
    double gain = 1, delay = 0;
    if (!X(0xad18) && f <= 50000000 && (f >= 1000000 || (f >= table[0] && f <= table[1]))) {
        U step = table[2], n = table[3], span = table[1] - table[0];
        gain = -1; /* invalid coefficient: reject before the stock division */
        if (step && n && n <= 300 && table[0] <= f && f <= table[1] &&
            table[1] <= 50000000 && span / step == n - 1 && !(span % step)) {
            U i = (f - table[0] + step / 2) / step;
            /* The stock sweep sets S+0x588 before lookup. For each of
               timebases 15..19, the next calibration bin already uses
               a faster timebase and may include a different CH2 delay.
               Do not cross such a boundary just below a transition. */
            U factory = n == 246 && step == 200000 && table[0] == 1000000;
            if (factory) {
                U tb = AT(unsigned char, S + 0x588) - 15u;
                if (tb < 5 && i == cuts[tb])
                    i--;
            }
            double a = AT(double, (U)table + 0x4c0 + 8 * i);
            volatile const double *q = (volatile const double *)((U)table + 0xe20 + 8 * i);
            double d = *q;
            if (a > 1e-10 && a < 1e10 && __builtin_fabs(d) <= 180) {
                gain = a;
                delay = factory && interior(i) ? phase_guard(q, d) : d;
            }
        }
    }
    D(0xad08) = gain;
    D(0xad10) = delay;
}

/* A single lost input used to save an infinite or zero correction, even
   when the rest of the calibration looked good. Only the complete sweep
   may reach the stock copy and save routines. The factory crossing
   difference was truncated to whole samples even at 9.5 samples/period.
   Store the signed delay from the same phasor used for measurement. */
__attribute__((noinline, used, section(".calpoint"))) U cal_point(U i)
{
    double a = D(0xacf8), b = D(0xad00);
    X(0xad19) = a > 5000;
    X(0xad1a) = b > 5000;
    Vector z = {0, 0};
    double ratio;
    if (!(X(0x47) && i < 246 && AT(U, 0x42e554bcu) == 246 &&
          a > 5000 && b > 5000 && (ratio = b / a) > 1e-10 && ratio < 1e10 &&
          project(&z, ratio) > 0 && (z.x || z.y))) {
        X(0x47) = 0;
        return 0;
    }
    RATIO(i) = ratio;
    double delay = -degrees(z);
    PH(i) = (I)(delay + (delay >= 0 ? 0.5 : -0.5));
    return 1;
}

/* Validate the inclusive loop bounds before the original sweep divides by
   the step count or issues a generator request. */
__attribute__((noinline, used, section(".sweep"))) void sweep(void)
{
    if (TOUCH(0x17) || X(0x45))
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
#define REPEAT 0x80000000u
__attribute__((noinline, used, section(".take"))) void take(U f)
{
    /* The repeat entry uses the same range, calibration and capture
       paths. The GEN frequency and timebase have already settled. */
    U fn = f & REPEAT ? 0x4003a53cu : 0x4003a044u;
    f &= ~REPEAT;
    volatile unsigned char *threshold = (volatile unsigned char *)(S + 0x2a9);
    U saved = *threshold;
    if (f < 40 && saved == 33)
        *threshold = 34;
    ((void (*)(U))fn)(f);
    if (f < 40 && saved == 33)
        *threshold = saved;
}
__attribute__((noinline, used, section(".measure"))) void measure(U i)
{
    if (i > 500)
        return;
    Vector z = {0, 0};
    double sum = 0;
    U good = 0, f = AT(U, 0x42e42880u);
    U uncalibrated = f < 1000000 && f < AT(U, 0x42e554b0u) && !X(0xad18);
    /* Existing first capture, two more at the same frequency. Use the
       stock point handler (including autorange and cancel) for each. */
    for (U j = 0; j < 3; j++) {
        if (j)
            take(f | REPEAT);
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
            if (!(r > 1e-10 && r < 1e10))
                continue;
            r = project(&z, uncalibrated ? 0 : r);
            if (r > 0) {
                sum += r;
                good++;
            }
        }
    }
    int v = MISSING;
    if (z.x * z.x + z.y * z.y > 2.25) {
        /* Factory calibration stores positive time delay. Its correction
           has opposite sign to arg(CH2/CH1). */
        double p = degrees(z) + D(0xad10);
        if (p >= -540 && p <= 540) {
            v = (int)(p + (p >= 0 ? 0.5 : -0.5));
            int prev = i ? PH(i - 1) : MISSING, linked = prev != MISSING;
            if (!linked)
                prev = 0;
            while (v - prev > 180)
                v -= 360;
            while (v - prev < -180)
                v += 360;
            if (v > 800 || v < -800 || (linked && __builtin_abs(v - prev) == 180))
                v = MISSING;
        }
    } else
        good = 0;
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
/* The generator uses integer Hz. A narrow logarithmic sweep can hit
   the same setpoint repeatedly. Keep mark positions on the display
   grid, but interpolate reported frequencies between actual setpoints. */
#define POW(x, y) ((double (*)(double, double))0x4005d4a5u)(x, y)
static double frequency(U pos, U n)
{
    return (U)(POW(10.0, D(0x8d08) + D(0x8d18) * ((double)pos / n)) + 0.5);
}
/* Crossings need distinct endpoints. Cursor readouts include repeats. */
static __attribute__((noinline)) double interpolate_hz(U i, U j, U n, double t, U unique)
{
    double a = frequency(i, n), b = frequency(j, n);
    if (a == b)
        return unique ? 0 : a;
    return a * POW(b / a, t);
}
/* Position is x/width on the display grid. Repeated setpoints span
   several pixels but have zero physical frequency separation. */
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
        /* Save all five axis/drive settings outside RATIO(0..500).
           A held trace may only be reused with its original settings. */
        for (U i = 0x4c; i < 0x60; i += 4)
            W(0x1000 + i) = W(i);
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
            if (k)
                D(out + 8 * j) = interp(k - 1, x, count, w);
            else {
                /* No valid trace yet: retain the original axis endpoints. */
                U n = count ? count - 1 : 1, p = x * n, i = p / w, t = p % w;
                D(out + 8 * j) = interpolate_hz(i, i + (t != 0), n, (double)t / w, 0);
            }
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
        TEXT(x, y, "C1 \0C2 \0dC " + 4 * j);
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
#include "bode_format.inc"
#include "pages.inc"
