/* Acquisition reconstruction and the retained-frame time projection.
   The input to acquisition is Q6. The display transforms the separate
   per-trace POINTS copy, never the committed samples used by Math/FFT. */
#include "projection.h"
#include "../math_samples.h"
typedef unsigned char B;
typedef unsigned short H;
typedef unsigned U;
typedef int I;
typedef long long L;
#define S(type,off) (*(volatile type *)(0x40544e68u+(off)))
#define FN(name) __attribute__((noinline,section(".re_" #name)))
#define INLINE static inline __attribute__((always_inline))
#define COPY ((void (*)(H *,const H *,U))0x40035728u)
#define ONE 65536
#define UNIT (1LL<<32)
#define MAX_SAMPLES 201000
#define MAX_BANK 51000
#define WORK ((H *)0x416431e8u)
#define SPLINE ((float *)0x42dbcd54u)
#define PIVOT ((float *)0x42da94d4u)

/* An untyped absolute __aeabi_ldivmod imported from gate.elf does not
   reliably produce a Thumb-to-ARM BLX with every linker version. */
static FN(divide) L divide(L x, L y)
{
    return ((L (*)(L,L))0x4003453cu)(x,y);
}

INLINE H clamp(I value)
{
    return value < 0 ? 0 : value > 65535 ? 65535 : (H)value;
}

/* Signed Q32 increments keep knots exact even at x40. Interpolate the
   unsigned samples with a rounded Q16 weight, never a signed difference
   times 65535 in 32 bits. Extend the nearest endpoint at the record edge. */
static FN(lerp) void linear(H *dst, const H *src, I n, L x, L dx, I count)
{
    for (I i = 0; i < count; ++i, x += dx) {
        I j = (I)(x >> 32);
        if (j < 0)
            dst[i] = src[0];
        else if (j >= n-1)
            dst[i] = src[n-1];
        else {
            U f = ((U)x >> 16) + (((U)x >> 15)&1);
            dst[i] = (src[j]*(ONE-f) + src[j+1]*f + ONE/2) >> 16;
        }
    }
}

/* Integer expansion. Each output interval advances exactly r phases.
   ceil(2^32/r) gives the exact quotient for the bounded unsigned
   numerator (<= 65535*r + r/2, r <= 40). Signed slopes intentionally
   wrap in unsigned arithmetic, but every evaluated ordinate is in range. */
static FN(fast) void linear_integer(H *dst, const H *src, U n, U r, U pos)
{
    U index = pos/r, phase = pos-index*r;
    U reciprocal = ~0u/r + 1;
    src += index;
    while (n) {
        U a = *src++, delta = *src-a;
        U acc = a*r+r/2+phase*delta;
        U count = r-phase;
        if (count > n)
            count = n;
        n -= count;
        do {
            *dst++ = ((unsigned long long)acc*reciprocal)>>32;
            acc += delta;
        } while (--count);
        phase = 0;
    }
}

/* Find the actual extrema within the kernel support. A spurious peak
   can occupy several ADC samples or repeat just beyond this support.
   Count samples in the outer 1/16 bands, including the surrounding
   carrier cycles. Treat a flat run as a single event and stop at four
   distinct samples per side. */
static FN(sparse) U isolated_peak(const H *p, U n, U limit)
{
    U lo = 65535, hi = 0, lows = 0, highs = 0;
    for (I i = -(I)limit; i < (I)limit; ++i) {
        U v = p[i];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
    }
    U span = limit < 192 ? 192 : limit;
    if (span > n/2)
        span = n/2;
    U margin = (hi-lo)/16, flat = (hi-lo)/256;
    U prev = 0x10000u+256; /* sentinel outside every Q6 band */
    for (I i = -(I)span; i < (I)span; ++i) {
        U v = p[i];
        U d = v-prev+flat;
        prev = v;
        if (d <= 2*flat)
            continue;
        lows += v <= lo+margin;
        highs += v >= hi-margin;
        if (lows >= 4 && highs >= 4)
            return 0;
    }
    return 1;
}

/* A remote outlier can bias the raw midpoint and cause the crossing
   counter to miss fast cycles. Count local changes of slope to impose
   a lower bound on the support. No assumption about the DC level. */
static FN(turns) U local_support(const H *p, U mode)
{
    U count = 0, up = p[-31] >= p[-32];
    for (I i = -30; i < 32; ++i) {
        U next = p[i] >= p[i-1];
        count += next != up;
        up = next;
    }
    U least = count >= 57 ? 50 : count >= 52 ? 36 : count >= 41 ? 24 : 0;
    return mode < least ? least : mode;
}

/* Two-level records with narrow clusters do not identify a unique
   band-limited signal (e.g. a pi/4 sine sampled at four points/cycle).
   Avoid adding extrema. Use ADC codes, not reconstructed samples. */
static FN(select) U choose(U ch, const H *p, U mode, U n, U r)
{
    U off = ch*40, low = S(U,0xb64+off), high = S(U,0xb60+off);
    if (high <= low || high > 65535)
        return mode;
    U margin = (high-low)/40, near = 0;
    for (I i = -32; i < 32; ++i)
        near += p[i] <= low+margin || p[i] >= high-margin;
    if (near >= 48)
        return 0;
    /* Half-period in ADC samples, independent of display magnification.
       Retain cubic in its accurate band. Wider sinc support is needed
       near Nyquist, not for the ordinary 5..50 MHz calibration sweep. */
    float half = S(float,0xb70+off);
    if (half > 0 && half <= 2.75f)
        mode = half >= 1.55f ? 14 : half >= 1.2f ? 24 :
               half >= 1.1f ? 36 : 50;
    if (mode >= 14 && mode < 50)
        mode = local_support(p,mode);
    U radius = mode == 1 ? 16 : mode == 2 ? 48 : mode;
    U limit = (r ? n/(2*r) : n/2) + radius + 1;
    if (limit > n/2)
        limit = n/2;
    if (isolated_peak(p,n,limit))
        return 0;
    if (mode > 2) {
        /* A quiet interval longer than one of these cycles is a burst
           boundary. Check the support of the outer phases too. */
        U flat = (high-low)/256, run = 0;
        for (I i = 1-(I)limit; i < (I)limit; ++i) {
            run = (U)(p[i]-p[i-1]+flat) <= 2*flat ? run+1 : 0;
            if (run == 6)
                return 0;
        }
    }
    return mode;
}

static FN(bound) U near_rail(const H *p, U n)
{
    for (U i = 0; i < n; ++i)
        if ((U)p[i]-256 >= 31936-256)
            return 1;
    return 0;
}

/* Uniform natural cubic. Solve the tridiagonal system for M_i/6, where
   M_i are second derivatives in sample units. No dense matrix or search. */
static FN(coeff) void coefficients(const H *src, I first, I last)
{
    float *b = SPLINE, *u = PIVOT;
    b[first] = u[first] = b[last] = 0;
    for (I i = first+1; i < last; ++i) {
        u[i] = 1.0f/(4.0f-u[i-1]);
        b[i] = (src[i-1] - 2*src[i] + src[i+1] - b[i-1])*u[i];
    }
    for (I i = last-1; i > first; --i)
        b[i] -= u[i]*b[i+1];
}

static FN(cubic) void cubic(H *dst, const H *src, I n, L x, L dx)
{
    /* A change of boundary conditions decays as (2-sqrt(3))^distance
       on the uniform grid. Sixteen neighbours keep the tail below one
       millionth of the full scale, also for the fastest expansion. */
    I first = (I)(x >> 32) - 16;
    I last = (I)((x+(n-1)*dx)>>32) + 17;
    coefficients(src,(U)first < (U)n ? first : 0,(U)last < (U)n ? last : n-1);
    const float *b = SPLINE;
    for (I i = 0; i < n; ++i, x += dx) {
        I j = (I)(x >> 32);
        if (j < 0)
            dst[i] = src[0];
        else if (j >= n-1)
            dst[i] = src[n-1];
        else {
            float f = (U)x * 0x1p-32f, g = 1.0f-f;
            float y = src[j]*g + src[j+1]*f +
                      ((g*g-1.0f)*b[j])*g + ((f*f-1.0f)*b[j+1])*f;
            dst[i] = clamp((I)(y+0.5f));
        }
    }
}

/* With v = 1-t^2/R^2, use the even compact window v^4. The last band
   uses v*(1-5s/4+3s^2/4), s=1-v, to narrow the Nyquist transition.
   The numerical passband bounds are in interpolation_test.py.
   In each nonzero phase,
   sinc(f-j) = (-1)^j sin(pi*f)/(pi*(f-j)). The common factor cancels
   when normalizing. Force the rounded row to unit DC gain as well. */
enum { SCALE = 1<<23 };
#define TAPS_Q ((I *)0x42da94d4u)
extern H phase_dot(const H *src, const I *taps, U count);
static FN(row) void weights(float f, I radius)
{
    float total = 0;
    float inv = 1.0f/(radius*radius);
    for (I j = 0; j < 2*radius; ++j) {
        float t = f - (j + 1 - radius);
        float s = t*t*inv;
        float w = 1.0f - s;
        float u = w*w;
        float a = (radius == 50 ? w*(1.0f+s*(0.75f*s-1.25f)) : u*u) / t;
        if (!(j&1))
            a = -a;
        SPLINE[j] = a;
        total += a;
    }
    float gain = SCALE/total;
    I residual = SCALE;
    for (I j = 0; j < 2*radius; ++j) {
        float x = SPLINE[j]*gain;
        I a = (I)(x + (x < 0 ? -0.5f : 0.5f));
        TAPS_Q[j] = a;
        residual -= a;
    }
    TAPS_Q[radius-1+(f >= 0.5f)] += residual;
}

/* A single row per fractional phase. All production capture ratios are
   integers. The contiguous dot product is also the ordinary fast path
   on both ends of a real acquisition window. */
static FN(filter) void sinc_filter(H *dst, const H *src, I n, L x, L dx, I stride, I radius)
{
    for (I p = 0; p < n && p < stride; ++p, x += dx) {
        I j = (I)(x >> 32);
        U phase = (U)x;
        if (phase + 32768u < 65536) {
            j += phase >> 31;
            for (I i = p; i < n; i += stride, ++j)
                dst[i] = src[j < 0 ? 0 : j >= n ? n-1 : j];
            continue;
        }
        weights(phase * 0x1p-32f,radius);
        j += 1-radius;
        for (I i = p; i < n; i += stride, ++j) {
            if (j >= 0 && j+2*radius <= n) {
                dst[i] = phase_dot(src+j,TAPS_Q,2*radius);
            } else {
                L sum = SCALE/2;
                for (I k = 0; k < 2*radius; ++k) {
                    I a = j+k;
                    sum += (L)TAPS_Q[k] * src[a < 0 ? 0 : a >= n ? n-1 : a];
                }
                dst[i] = clamp((I)(sum>>23));
            }
        }
    }
}

static FN(expand) void expand(H *base, U mid, U n, U m, I shift, U mode)
{
    U k = S(U,0x554), c = n/2;
    if (!k || k >= m || mid < c || !n || n > MAX_BANK ||
        shift < -MAX_BANK || shift > MAX_BANK)
        return;
    H *src = base + (mid-c);
    H *dst = (U)src+2*n > (U)WORK && (U)src < (U)WORK+2*n ?
             (H *)0x41a13ae8u : WORK;
    U physical = mode>>8;
    mode &= 255;
    U r = m%k ? 0 : m/k;
    if (physical && mode && n >= 64)
        mode = choose(physical-1,base+mid,mode,n,r);
    L dx = divide(k*UNIT+m/2,m);
    L x = c*UNIT - ((I)c+shift)*dx;
    if (n > 20000)
        mode = 0;
    if (mode == 1)
        cubic(dst,src,n,x,dx);
    else if (mode)
        sinc_filter(dst,src,n,x,dx,r && r<=n ? r : n,mode == 2 ? 48 : mode);
    if (physical && mode && near_rail(dst,n))
        mode = 0;
    if (!mode) {
        U pos = c*(r-1)-shift;
        if (r >= 2 && r <= 40 && pos < (n-1)*r && pos+n <= (n-1)*r)
            linear_integer(dst,src,n,r,pos);
        else
            linear(dst,src,n,x,dx,n);
    }
    if (physical)
        S(B,0x51b+physical) = mode > 1 ? 2 : mode;
    COPY(src,dst,n);
}

/* Retain the channel-2 deskew in OUTPUT samples at the existing fast time
   bases. Evaluate its shifted coordinates directly, including the end of
   the working window, instead of appending unscaled raw samples. */
FN(input) void expand_acquisition(U ch, H *src, U mid, U n, U m)
{
    static const B advance[5] = {15, 7, 4, 2, 1};
    U tb = S(B,0x588)-12;
    if (ch <= 1) {
        U mode = S(B,0x51c+ch);
        if (mode > 2)
            mode = 2;
        if ((U)src == S(U,0x7b4+4*ch))
            mode |= (ch+1)<<8;
        expand(src,mid,n,m,ch && tb < 5 ? -advance[tb] : 0,mode);
    }
}

FN(map) void expand_linear(H *base, U mid, U n, U m, L shift)
{
    expand(base,mid,n,m,(I)shift,0);
}

FN(map) void expand_spline(H *base, U mid, U n, U m, L shift)
{
    expand(base,mid,n,m,(I)shift,1);
}

FN(map) void expand_sinc(H *base, U mid, U n, U m, L shift)
{
    expand(base,mid,n,m,(I)shift,2);
}

/* 0x4005f778 includes its last index. Both the full frame and the most
   recent Roll stripe carry COUNTS. A stripe can straddle the screen end. */
FN(span) void project_span(U tr, U roll)
{
    U n = roll ? S(U,0x2b0) : S(U,0x2c0), j = roll ? S(U,0x6fc) : 0;
    if (tr >= 4 || n > MAX_SAMPLES || j >= n)
        return;
    U count = n-j;
    if (roll && count > S(H,0x6f6))
        count = S(H,0x6f6);
    if (count)
        ((void (*)(U,U,U))0x4005f778u)(tr,j,count-1);
}

/* A missed trigger may leave a previous bank under new live settings.
   Prefer its committed clock. Uncommitted and legacy descriptors still
   carry the grid rate exclusively in the live field. */
static FN(step) L sample_step(U dx, U detail)
{
    L t = S(L,0x590+16*detail), rate = S(L,0x5a8);
    if (!rate)
        rate = S(L,0x530);
    if (!dx || dx > 1024 || t <= 0 || t > 50000000000000LL ||
        rate <= 0 || rate > 19000000000000LL)
        return 0;
    L columns = divide(1000000000000000LL,t)*dx;
    return divide(rate*ONE+columns/2,columns);
}

/* Never multiply a long horizontal delay by an already rounded Q16
   step. At 1 us/div in the detail view of 1 ms/div, even 0.000003 of
   a sample per column would move an edge 29 pixels. All native tables
   have an integral committed period per sample in the H-control units. */
static FN(offset) L sample_offset(U detail, L step)
{
    L delta = (L)(S(unsigned long long,0x5e0)-S(unsigned long long,0x570+8*detail));
    if (!delta)
        return 0;
    L t = S(L,0x5b8);
    U d = S(U,0x5d4);
    if (t >= 1000 && t <= 50000000000000LL && d && d <= 50) {
        L unit = divide(t,d);
        L q = divide(delta,unit);
        if (q < -1000000 || q > 1000000)
            return (q < 0 ? -1000000LL : 1000000LL)*ONE;
        L rem = delta-q*unit;
        return q*ONE+divide(rem*ONE+(rem < 0 ? -unit/2 : unit/2),unit);
    }
    /* Legacy bank without a committed period. Preserve its Q16 mapping. */
    t = S(L,0x590+16*detail);
    if (t <= 0 || t > 50000000000000LL)
        return 0;
    L q = divide(delta,t);
    if (q < -1000000 || q > 1000000)
        return (q < 0 ? -1000000LL : 1000000LL)*ONE;
    L part = divide((delta-q*t)*256,t);
    return q*step + part*step/256;
}

FN(axis) void project_axis(struct projection *axis, U tr, U z)
{
    U detail = tr >= 2;
    I step = (I)z*ONE;
    if (S(U,0x5fc+24*detail) > S(U,0x554)) {
        L actual = sample_step(S(H,0x1c),detail);
        if (actual > step-ONE && actual <= step)
            step = (I)actual;
    }
    axis->step = step;
    axis->offset = sample_offset(detail,step);
}

/* Both the Math painter and its numeric readout enter at the original
   window_setup address. The first screen sample is one column inside
   the graticule. Only a genuinely acquired prefix exists during Roll. */
FN(math) int project_math(struct window *w, int dx, int stopped, int detail)
{
    U first = S(U,0x2c4), n = S(U,0x454), center = S(U,0x38c);
    if (first >= MAX_SAMPLES || !n || n > MAX_SAMPLES-first || center-first >= n)
        return 0;
    if (S(B,0x28) && !stopped && S(U,0x6fc) < n)
        n = S(U,0x6fc);
    L step = sample_step(dx,!!detail);
    if (!n || step <= 0)
        return 0;
    L shift = sample_offset(!!detail,step);
    w->step = step;
    w->position = center*(L)ONE + (1-S(H,0xc))*step + shift;
    w->first_q16 = first*(L)ONE;
    w->end = first+n;
    w->end_q16 = w->end*(L)ONE;
    return 1;
}

INLINE I lower(L x, I step)
{
    return (I)divide(x-(x < 0 ? step-1 : 0),step);
}

/* A whole-pixel pan at one sample/column is an exact copy. The caller
   has already established an overlap, so both edge runs fit in count. */
static FN(scroll) void scroll(const H *src, I n, I first, I count)
{
    H *dst = WORK;
    if (first < 0) {
        count += first;
        do {
            *dst++ = src[0];
        } while (++first);
    }
    while (first+count > n)
        dst[--count] = src[n-1];
    COPY(dst,src+first,count);
}

/* In Y-T, buckets covering several samples gather original values in
   the painter. Only a genuinely magnified single-point lattice needs
   resampling. XY is a cloud of coincident pairs and has no time axis. */
FN(view) void project_trace(U tr)
{
    U a = tr < 2 ? 0x5f8 : 0x610;
    U z = S(U,a), d = S(U,0x5d4);
    if (tr >= 4 || !z || z > 500 || S(B,0x652))
        return;
    struct projection axis;
    project_axis(&axis,tr,z);
    if (d && d <= 50 && (axis.offset || axis.step != (I)d*ONE)) {
        L span = (L)d*ONE;
        L lo = S(I,0x5e8)*span - axis.offset;
        L hi = S(I,0x5ec)*span - axis.offset;
        S(I,a+16) = 1-lower(-lo,axis.step);
        S(I,a+20) = lower(hi,axis.step);
    }
    if (z > 1 || (!axis.offset && axis.step == ONE))
        return;
    U banks = S(H,0x5f4), w = S(H,8);
    if (banks > 50 || !w || w > 1022)
        return;
    /* At z=1 the rasterizer and CAP address the central w columns.
       Include both histogram neighbours and a margin for rounding.
       Every new displacement starts from freshly converted POINTS. */
    U radius = w/2+4;
    for (U i = 0; i < banks; ++i) {
        U first = S(U,0x2c4+4*i), n = S(U,0x454+4*i);
        U center = S(U,0x38c+4*i) - first;
        if (!n || n > MAX_BANK || first > MAX_SAMPLES-n || center >= n)
            continue;
        U begin = center > radius ? center-radius : 0;
        U end = n < center+radius+1 ? n : center+radius+1;
        L x = center*(L)ONE - (center-begin)*(L)axis.step + axis.offset;
        if (x >= (L)n*ONE || x+(end-begin-1LL)*axis.step < 0)
            continue;
        H *bank = (H *)(0x411af3e8u+tr*600000u)+first;
        if (axis.step == ONE && !((U)x & (ONE-1)))
            scroll(bank,n,(I)(x>>16),end-begin);
        else
            linear(WORK,bank,n,x*ONE,(L)axis.step*ONE,end-begin);
        COPY(bank+begin,WORK,end-begin);
    }
}

/* Preserve the native CAP ordinate and half-open handle selection.
   At unit magnification POINTS has already been translated. For wider
   buckets it still carries original data. Use the same boundaries as
   the Y-T sweep, clipped to one bank. No adjacent channel or segment is
   available as padding. Math CAP has a separate calibrated converter. */
#define CAP(off) S(U,0x3da530u+(off))
FN(payload) void project_capture(void)
{
    U tr = S(B,0x3da530), left = CAP(4), right = CAP(8), stride = CAP(20);
    U z = S(U,0x5f8), q = S(U,0x1c0), w = S(H,8), h = S(H,10);
    U first = S(U,0x2c4), n = S(U,0x454), center = S(U,0x38c);
    CAP(12) = 0;
    if (tr >= 2 || !z || z > 500 || !q || q > 128 || w > 1022 || h > 600 ||
        left >= right || right > w || stride < 6 || stride > 950 || right-left > stride-4 ||
        !n || n > MAX_BANK || first > MAX_SAMPLES-n || center-first >= n)
        return;
    struct projection axis;
    project_axis(&axis,0,z);
    const H *src = (const H *)(0x411af3e8u+tr*600000u)+first;
    H *dst = (H *)(0x40544e68u+0x3da548u);
    I c = center-first;
    L pos = c*(L)ONE + axis.offset + ((I)left-(I)(w/2))*(L)axis.step;
    U count = 0;
    for (U x = left; x < right; ++x, pos += axis.step) {
        I a, b;
        if (z == 1) {
            if (pos < 0 || pos >= (L)n*ONE)
                continue;
            a = c+(I)x-(I)(w/2);
            b = a+1;
        } else {
            a = (I)((pos+ONE/2)>>16);
            b = (I)((pos+axis.step+ONE/2)>>16);
        }
        if (a < 0)
            a = 0;
        if (b > (I)n)
            b = n;
        if (a >= b)
            continue;
        U sum = 0;
        for (I j = a; j < b; ++j)
            sum += src[j];
        U mean = sum/((b-a)*q);
        dst[count++] = mean < h ? h-mean : 0;
    }
    if (count >= 2)
        CAP(12) = count;
}

/* The first pass receives the raw FIFO bank. A window of width w starting
   at i is followed by the window starting at i+1, so i+w must still exist.
   Compare running sums against scaled thresholds instead of materializing
   a partly unfiltered array. Only attainable displacements are eligible. */
FN(search) void align_coarse(void)
{
    if (!S(B,0x274) || !S(B,0x275) || !S(B,0x279))
        return;
    S(short,0x29c) = 0;
    U ch = S(B,0x27c), width = S(U,0x558)*S(H,0x282)*3;
    U n = S(U,0x7bc), active = S(U,0x2b0), center = S(U,0x2a0);
    if (ch > 1 || n > MAX_BANK || active > n || !width || width >= n || center >= n)
        return;
    I limit = (n-active)/2;
    if (S(U,0x298) < (U)limit)
        limit = S(U,0x298);
    U span = S(B,0x1b1)*S(U,0x62c)*S(H,0x282);
    if (span < (U)limit)
        limit = span;
    I reference = (I)center - (I)(width/2);
    I left = reference-limit, right = reference+limit;
    if (left < 0)
        left = 0;
    if (right >= (I)(n-width))
        right = n-width-1;
    if (left > right)
        return;
    const H *p = (const H *)S(U,0x7b4+4*ch);
    U down = !!S(B,0x27b);
    I level = S(short,0x27e)*S(U,0x1c0);
    if (level < 0 || level > 65535)
        return;
    U threshold = (level+down)*width, sum = 0;
    for (U j = 0; j < width; ++j)
        sum += p[left+j];
    I best = 0;
    for (I i = left; i <= right; ++i) {
        U before = sum;
        sum += p[i+width] - p[i];
        if (down ? before >= threshold && sum < threshold :
                   before < threshold && sum >= threshold) {
            I q = i-reference;
            if (q < 0 || !best || q <= -best)
                best = q;
            if (q >= 0)
                break;
        }
    }
    S(short,0x29c) = (short)best;
}

/* Final n is unchanged. The fine search may shift by up to 6*r display
   samples, and the optional boxcar needs half its width on either side.
   Do not consume unacquired data after the coarse trigger displacement. */
FN(padding) void align_margin(void)
{
    U n = S(U,0x2b0), raw = S(U,0x2b4), k = S(U,0x554);
    I coarse = S(short,0x29c);
    U room = raw >= n && raw <= MAX_BANK ? (raw-n)/2 : 0;
    U used = coarse < 0 ? -coarse : coarse;
    room = room > used ? room-used : 0;
    U radius = k && S(B,0x275) ? 6*(S(U,0x55c)/k) : 0;
    U pad = 6 + radius + S(H,0x662)/2;
    if (pad > room)
        pad = room;
    ((void (*)(U))0x4003ffe4u)(n+2*pad);
}

/* Delay is in screen pixels and the trigger works in samples. Search
   bracketed edges and round to the closer sample (right on an exact tie).
   Neither a one-sided look-ahead nor a value outside the processed record
   may become the endpoint of a crossing. */
FN(refine) void align_fine(U ch)
{
    if (ch > 1 || !S(B,0x275) || S(B,0x27c) != ch)
        return;
    S(short,0x29e) = 0;
    U n = S(U,0x7bc), active = S(U,0x2b0), k = S(U,0x554), d = S(U,0x558);
    L t = S(L,0x590), delay = S(L,0x570);
    if (n > MAX_BANK || n < 2 || active > n || !k || !d || d > 50 ||
        t <= 0 || t > 50000000000000LL || delay < -1024*t || delay > 1024*t)
        return;
    I c = (I)(n/2)+(I)divide(delay*d,t);
    if ((U)c >= n)
        return;
    U radius = 6*(S(U,0x55c)/k);
    if (n > active && radius > (n-active)/2)
        radius = (n-active)/2;
    if (radius > 240)
        return;
    const H *p = (const H *)S(U,0x7b4+4*ch);
    I level = S(short,0x27e)*S(U,0x1c0);
    if (level < 0 || level > 65535)
        return;
    U down = S(B,0x27b), distance = radius+1;
    I best = 0;
    I left = c-(I)radius-1, right = c+(I)radius;
    if (left < 0)
        left = 0;
    if (right > (I)n-2)
        right = (I)n-2;
    for (I i = left; i <= right; ++i) {
        I a = p[i], b = p[i+1];
        if (down ? a > level && b <= level : a < level && b >= level) {
            I nearer = down ? a+b >= 2*level : a+b <= 2*level;
            I q = i-c+nearer;
            U gap = q < 0 ? -q : q;
            if (gap <= distance && gap <= radius) {
                best = q;
                distance = gap;
            }
            if (q >= 0)
                break;
        }
    }
    S(short,0x29e) = (short)best;
}
