/* DPOS350P spectrum analyser. All offsets are from the June 2025 image.
   The LCD reads Hz, dBmV and mV RMS. The raster uses the same conversion. */
#include <stdint.h>

typedef unsigned U;
#define F(type,off) (*(type *)(0x42e68668u + (off)))
#define SYS(type,off) (*(type *)(0x40544e68u + (off)))
#define MAG ((float *)0x42d364b4u)
#define PART(section_name) __attribute__((section(section_name), noinline))

/* 20 log10(x), x in mV. Range reduction keeps |z| <= 1/3 and the
   remainder of 2*atanh(z) below 1.28e-5. Use a finite floor for the
   graph, including bins with zero energy. */
static PART(".fft_log_fn") float db(float x)
{
    if (!(x > 1e-7f))
        return -140;
    union { float f; U u; } bits = {x};
    int e = (int)(bits.u >> 23) - 127;
    bits.u = (bits.u & 0x7fffff) | 0x3f800000;
    float z = (bits.f - 1) / (bits.f + 1), u = z*z;
    float p = 1 + u*(1.0f/3 + u*(1.0f/5 + u*(1.0f/7 + u*(1.0f/9))));
    return 6.020599913f*e + 17.37177928f*z*p;
}

/* Sum(w) for the symmetric Hann is (N-1)/2. A real, coherent
   sinusoid contributes half its peak amplitude to the positive bin.
   Convert peak to RMS once, then uV/div to mV per display code. */
static PART(".fft_scale_fn") float scale(U n)
{
    U div = SYS(uint16_t,0x20);
    float uv = SYS(U,0x50) + 4294967296.0f*SYS(U,0x54);
    return div ? uv * 0.002828427125f / (div*(n-1)) : 0;
}

/* The two shoulders of an isolated Hann peak retain this envelope
   over a half bin on either side, including the first usable lobes. */
static PART(".fft_shape_fn") int isolated(float sides, float peak)
{
    return sides >= .90f*peak && sides <= 1.28f*peak;
}

/* Three-point interpolation of an isolated Hann main lobe (Agrez and
   the 3p-IpDFT literature). Reject flat tops and neighbouring strong
   lines, which do not fit the single-tone shape. Keep edge bins discrete. */
static PART(".fft_delta_fn") float displacement(U k)
{
    if (k < 3)
        return 0;
    float a = MAG[k-1], b = MAG[k], c = MAG[k+1];
    if (!isolated(a+c,b))
        return 0;
    float d = 2*(c-a)/(a+2*b+c);
    return __builtin_fabsf(d) <= .52f ? d : 0;
}

/* Adjacent to the projected endpoints the outer side bin is biased.
   At k=2, or its mirror, use the inner Hann side only. Its ratio to
   the main bin is (1+d)/(2-d) for an isolated tone. Keep the two
   outermost measured bins discrete. */
static PART(".fft_edge_fn") float nearEdge(U k, U m, float peak)
{
    if (k == 2 || k == m-2) {
        /* Nearby harmonics and the correction table can dominate this
           ratio. Require the same lobe shape as the interior estimator. */
        float shoulders = MAG[k-1] + MAG[k+1];
        if (!isolated(shoulders,peak))
            return 0;
        float side = MAG[k == 2 ? 3 : m-3];
        float offset = (2*side-peak)/(side+peak);
        if (offset >= -.5f)
            return k == 2 ? offset : -offset;
        return 0;
    }
    return k+1 < m ? displacement(k) : 0;
}

PART(".fft_levels_fn") void fftLevels(void)
{
    U n = F(U,0xf8);
    if (*(volatile uint8_t *)0x42e68bc7 || n < 4096 || n > 32768 || !F(uint8_t,4))
        return;
    float mv = scale(n);
    float min = 1000, peak = 0;
    U k = 0;
    double sum = 0;
    /* DC and Fs/2 were projected out. Compare every positive bin before
       rounding, including peaks that differ by less than a decibel. */
    for (U i = 1; i < n/2; ++i) {
        float a = MAG[i];
        if (a > peak) {
            k = i;
            peak = a;
        }
        float level = db(a*mv);
        if (level < min)
            min = level;
        sum += level;
    }
    float d = nearEdge(k,n/2,peak);
    /* Noise or the negative image may move a true half-bin estimate
       a few thousandths beyond the midpoint. Keep the nearest centre. */
    if (d > .5f) d = .5f;
    if (d < -.5f) d = -.5f;
    float t = d*d;
    /* pi*d*(1-d^2)/sin(pi*d). The removable singularity at zero is
       exactly one. Truncation below 1e-4 over a half-bin. */
    float rms = peak*mv*(1 + t*(.644934067f + t*(.24913159f + t*.0770365f)));
    float top = db(rms);
    F(double,0x10) = top;
    F(double,0x18) = rms;
    F(double,0x20) = sum / (n/2-1);
    F(double,0x28) = min;
    F(double,0x30) = top - min;
    /* DFT bin i has frequency i*Fs/N. The first bin is at zero. */
    double hz = (double)F(U,0x108) / (n/2);
    F(U,8) = (U)(hz*((double)k + d) + 0.5);
    float ratio = F(double,0x50);
    if (!(ratio > 1))
        ratio = 10;
    U first = k, last = k;
    float limit = peak / ratio;
    for (U i = 1; i < n/2; ++i) {
        if (MAG[i] <= limit)
            continue;
        if (first > i)
            first = i;
        last = i;
    }
    F(double,0x38) = hz*first;
    F(double,0x40) = hz*last;
    F(double,0x48) = hz*0.5*(first+last);
}

PART(".fft_pixels_fn") void fftPixels(void)
{
    U n = F(U,0xf8);
    if (*(volatile uint8_t *)0x42e68bc7 || n < 4096 || n > 32768)
        return;
    float mv = scale(n);
    int16_t *y = *(int16_t **)0x42e68cb0;
    float step = F(double,0x140);
    float factor = step > 0 ? (float)F(int,0xcc) / step : 0;
    float offset = F(double,0x148) - F(int,0xd0)*step;
    for (U i = 0; i < n/2; ++i) {
        int row = (int)((db(MAG[i]*mv) - offset)*factor);
        y[i] = row < -4095 ? -4095 : row > 4095 ? 4095 : row;
    }
}

/* The four calibration arrays have different capacities. Each row is
   {stored magnitude offset, index offset, capacity} at 0x42e3c000.
   Index and value must refer to the same bin in the selected FFT. */
typedef struct {
    uint16_t *count, *index;
    float *noise, *value;
    U capacity, bins;
} Correction;

static PART(".fft_table_fn") int table(Correction *c)
{
    static const uint16_t rows[4][3] __attribute__((section(".fft_table_data"))) = {
        {0x2340,0x37f4,200}, {0x1d00,0x34d4,400},
        {0x12d8,0x2fc0,650}, {0x0018,0x2660,1200}
    };
    U i = F(U,0xf4);
    if (i > 3 || F(U,0xf8) != (4096u << i))
        return 0;
    uint8_t *base = (uint8_t *)0x42e3c000;
    c->count = (uint16_t *)(base + 6 - 2*i);
    c->noise = (float *)(base + 20 - 4*i);
    c->value = (float *)(base + rows[i][0]);
    c->index = (uint16_t *)(base + rows[i][1]);
    c->capacity = rows[i][2];
    c->bins = 2048u << i;
    return 1;
}

PART(".fft_cal_fn") void fftCalibrate(void)
{
    Correction c;
    if (!table(&c))
        return;
    double sum = 0;
    for (U i = 2; i < c.bins; ++i)
        sum += MAG[i];
    float floor = sum / (c.bins-2);
    *c.noise = floor;
    U used = 0;
    for (U i = 2; i < c.bins && used < c.capacity; ++i) {
        if (MAG[i] <= 3*floor)
            continue;
        c.index[used] = i;
        c.value[used++] = 2*MAG[i];
    }
    *c.count = used;
}

PART(".fft_adjust_fn") void fftCorrect(void)
{
    Correction c;
    if (F(uint8_t,0x190) || !F(uint8_t,4) || !table(&c) || *c.count > c.capacity)
        return;
    float floor = *c.noise;
    if (!(floor >= 0 && floor < 2e7f))
        return;
    for (U i = 0; i < *c.count; ++i) {
        U k = c.index[i];
        float offset = c.value[i];
        /* Pre-Plus calibration includes DC and its Hann neighbour. Our
           input already projects DC out. Subtracting these old records
           a second time can erase a real fundamental in the first bin. */
        if (k < 2 || k >= c.bins || !(offset >= 0 && offset < 4e7f))
            continue;
        float corrected = MAG[k] - offset;
        MAG[k] = corrected < floor ? floor : corrected;
    }
}

/* Map only positive bins i=1..N/2-1. x is the actual marker coordinate,
   f(x)=lo+(hi-lo)*x/w. A positive peak detector owns every centre in
   [x-0.5,x+0.5) once, clamped to the viewport at the edges. Pin each
   bin to its nearest column. Fill gaps by bounded linear interpolation
   in dB, without fabricating a bin at Nyquist. */
PART(".fft_view_fn") void fftView(void)
{
    typedef uint64_t Q;
    U w = F(U,0xb8), n = F(U,0xf8), ny = F(U,0x108);
    U lo = F(U,0x120), hi = F(U,0x128), bins = n/2;
    int16_t *y = *(int16_t **)0x42e68cb0;
    int16_t *temp = (int16_t *)0x42cc64b4;
    if (*(volatile uint8_t *)0x42e68bc7 || !w || w > 1022 ||
        n < 4096 || n > 32768 || y != temp+n)
        return;
    if (F(U,0x5c) >= w)
        F(U,0x5c) = F(int,0x5c) < 0 ? 0 : w-1;
    if (F(U,0x60) >= w)
        F(U,0x60) = F(int,0x60) < 0 ? 0 : w-1;
    if (ny > 500000000 || lo >= ny || hi <= lo || hi > 1000000000) {
        for (U x=0; x<w; ++x)
            y[x] = -4095;
        return;
    }
    /* Integers decide bucket ownership, even at exact ties. The largest
       product is 2*1022*1e9*16384, well within uint64_t. */
    Q step = (Q)(hi-lo)*bins;
    Q scale = (Q)ny*w;
    double from = (double)lo*bins/ny;
    double delta = (double)(hi-lo)*bins/((double)ny*w);
    U k = (U)from;
    if (k < from)
        k++;
    /* DC was projected out before Hann. Keep the residual X[0] off
       the plot and leave the area below the first physical centre blank. */
    if (!k)
        k = 1;
    Q next = ((Q)k*ny - (Q)lo*bins)*(2*w);
    Q edge = step;
    for (U x=0; x<w; ++x) {
        /* Include a centre exactly at the requested upper boundary. */
        if (x == w-1)
            edge = step*(2*w)+1;
        int level = -4095;
        if (k < bins && next < edge) {
            do {
                if (y[k] > level)
                    level = y[k];
                k++;
                next += 2*scale;
            } while (k < bins && next < edge);
        } else if (k > 1 && k < bins) {
            double b = from + x*delta - (k-1);
            double v = y[k-1] + b*(y[k]-y[k-1]);
            level = (int)(v + (v < 0 ? -0.5 : 0.5));
        }
        temp[x] = level;
        edge += 2*step;
    }
    for (U x=0; x<w; ++x)
        y[x] = temp[x];
}

/* Factory FFT auto-ranging. A CSI timeout can leave the previous samples
   and a plausible length in RAM. The completion latch is authoritative.
   Visit each gain at most once, allowing a single return to the last
   unsaturated range after stepping upwards into overload. */
#define FFT_CALL(addr) ((void (*)(void))(0x40000000u+(addr)))()
#define FFT_ABORT (*(volatile uint8_t *)0x42e68bc7)

static PART(".fft_scroll_fn") void fftScroll(uint16_t *p, U w, U h)
{
    U rows = F(U,0x184);
    /* 0x35728 is the forward halfword copy, safe for dst < src. */
    if (w <= 966 && h <= 171 && rows && rows <= h)
        ((void (*)(void *,const void *,U))0x40035728)(p,p+w*rows,w*(h+1-rows));
}

PART(".fft_pick_fn") U fftPick(void)
{
    F(uint8_t,4) = 0;
    if (FFT_ABORT)
        return 0;
    SYS(uint8_t,0x3e) = SYS(uint8_t,0x3f) = 1;
    SYS(uint8_t,0x102) = SYS(uint8_t,0x46) = 0;
    SYS(U,0x60) = 250;
    SYS(uint8_t,0x54f) = SYS(uint8_t,0x275) = 1;
    *(volatile uint8_t *)0x42e68bc6 = 1;
    SYS(uint8_t,0x588) = 11;
    SYS(uint8_t,0x70d) = SYS(uint8_t,0x660) = 0;
    U h = SYS(uint16_t,0xa), upper = 9*h/10, lower = h/5;
    U gain = SYS(uint8_t,0x41);
    if (gain > 7)
        gain = 7;
    int direction = 0;
    for (;;) {
        SYS(uint8_t,0x41) = gain;
        FFT_CALL(0x3e708);
        SYS(uint8_t,0x38) = 0;
        FFT_CALL(0x419cc);
        U samples = SYS(U,0x454);
        if (!SYS(uint8_t,0x38) || FFT_ABORT || samples < F(U,0xf8) || samples > 51000)
            return 0;
        U excursion = SYS(U,0xb30);
        if (direction == 2)
            break;
        if (excursion > upper && gain) {
            --gain;
            direction = direction > 0 ? 2 : -1;
        } else if (excursion < lower && gain < 7 && direction >= 0) {
            ++gain;
            direction = 1;
        } else
            break;
    }
    /* The original __aeabi_l2d returns binary64 in r0:r1 (softfp). */
    *(uint64_t *)0x42e22dc0 =
        ((uint64_t (*)(int64_t))0x4003a5d9)(SYS(int64_t,0x910));
    FFT_CALL(0x61580);
    return 1;
}

/* Advance optional histories only for a complete live or AUTO frame. */
PART(".fft_history_fn") void fftHistory(void)
{
    if (F(uint8_t,1))
        fftScroll((uint16_t *)0x42b8c194,F(U,0xdc),F(U,0xe0));
    if (F(uint8_t,2))
        fftScroll((uint16_t *)0x425948f4,F(U,0xec),F(U,0xf0));
}

/* All four calibration tables form one unit. Commit after four completed
   captures only. Restore their RAM contents on capture or save failure. */
PART(".fft_factory_fn") int fftFactory(void)
{
    void *cal = (void *)0x42e3c000, *old = (void *)0x43e96000;
    void (*copy)(void *,const void *,U) = (void *)0x40035724;
    U mode = F(U,0xf4), busy = F(uint8_t,5), raw = F(uint8_t,0x190);
    int status = -1;
    copy(old,cal,0x3984);
    F(uint8_t,0x190) = F(uint8_t,5) = 1;
    for (U i=0; i!=4; ++i) {
        F(U,0xf4) = i;
        FFT_CALL(0x612fc);
        if (!fftPick())
            goto finish;
        FFT_CALL(0x60dc8);
        if (!F(uint8_t,4) || FFT_ABORT)
            goto finish;
        FFT_CALL(0x60ba4);
    }
    status = ((int (*)(void))0x40043c68)();
finish:
    if (status)
        copy(cal,old,0x3984);
    F(U,0xf4) = mode;
    F(uint8_t,0x190) = raw;
    F(uint8_t,5) = busy;
    F(uint8_t,4) = 0;
    FFT_CALL(0x612fc);
    return status;
}
