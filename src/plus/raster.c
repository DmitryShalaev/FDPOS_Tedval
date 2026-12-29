/* Native Y-T, XY and Roll intensity planes, RGB565 output and hit testing.
   Independent of the optional extension, including on an early boot.
   Positions in POINTS are display coordinates in Q6. All grouping happens
   after the acquisition, measurements and per-trace vertical transform. */
#include "projection.h"
typedef unsigned char B;
typedef unsigned short H;
typedef unsigned U;
typedef int I;
#define AT(t,addr) (*(volatile t *)(addr))
#define S(t,off) AT(t,0x40544e68u+(off))
#define FN(name) __attribute__((section(".plot_" #name),noinline))
#define INLINE static inline __attribute__((always_inline))
#define HIT(tr) ((H *)(0x400954a4u + (tr)*0x12be70u))
#define POINTS(tr) ((const H *)(0x411af3e8u + (tr)*600000u))
#define DIVISOR S(U,0x7b0)
#define STRIDE 1022
#define ROWS 600
#define BANKS 50
#define NONE 0x7fffffffu

INLINE U minimum(U a, U b) { return a < b ? a : b; }
INLINE U maximum(U a, U b) { return a > b ? a : b; }
INLINE U sat16(U x) { return minimum(65535, x); }
INLINE U valid(U tr, U w, U h)
{
    return tr < 4 && w && w <= STRIDE && h >= 8 && h <= ROWS;
}

/* Clamp the palette index at the actual end of the ramp. The RGB565
   tables are constant after 63 (solid) and 191 (thermal). Leading and
   trailing halfwords are outside the aligned skips on odd-height plots. */
FN(draw) void plot_draw(U tr, const H *palette, U bias, U roll)
{
    U w = S(H,8), h = S(H,10), left = S(H,4)+1, top = S(H,6);
    U x = roll ? S(U,0x700) : 0;
    H *dst = (H *)AT(U,0x40095498u);
    if (!valid(tr,w,h) || !dst || x >= w || left+w > STRIDE || top+h > ROWS)
        return;
    U end = roll ? x+minimum(w-x,S(H,0x6f8)) : w;
    U d = DIVISOR;
    if (!roll && S(B,0x653) && !S(B,0x652))
        d /= 3;
    d = maximum(1,d);
    for (; x < end; x++) {
        const H *p = HIT(tr) + x*h;
        H *pixel = dst + top*STRIDE + left+x;
        for (U y = 0; y < h; ) {
            if (!((U)(p+y) & 3) && h-y >= 8) {
                U v[4];
                __builtin_memcpy(v,__builtin_assume_aligned(p+y,4),16);
                if (!(v[0]|v[1]|v[2]|v[3])) {
                    y += 8;
                    continue;
                }
            }
            U n = p[y];
            if (n) {
                U q = n/d;
                U j = roll ? q*1000/1333 : (q*100+1)/110;
                pixel[y*STRIDE] = palette[minimum(bias+j,191)];
            }
            ++y;
        }
    }
}

/* On ordinary sweeps the limiter keeps the entire footprint inside
   the plot. A separate path clips the few footprints on an edge. */
INLINE U hit(H *p, U step, U peak)
{
    U value = sat16(*p+step);
    *p = value;
    return maximum(peak,value);
}

static FN(spot) U spot(H *p, U stride, U step, U peak)
{
    H *q = p-stride;
    peak = hit(q-1,step,peak);
    peak = hit(q,step,peak);
    peak = hit(q+1,step,peak);
    peak = hit(p-1,step,peak);
    peak = hit(p,step*3,peak);
    peak = hit(p+1,step,peak);
    q = p+stride;
    peak = hit(q-1,step,peak);
    peak = hit(q,step,peak);
    return hit(q+1,step,peak);
}

/* White or hot spots must not fade when a 16-bit cell fills. Track the
   peak during stamping, including the first and last rows of the plot. */
FN(xy_hits) void plot_xy_hits(U tr)
{
    U w = S(H,8), h = S(H,10), count = S(H,0x5f4), n = S(U,0x2b0);
    U peak = 0;
    DIVISOR = 1;
    if (!valid(tr,w,h) || !S(H,0x14) || !count || count > BANKS ||
        n <= 20 || n > 300000/count)
        return;
    H *plane = HIT(tr);
    I x0 = ((I)w-(I)h)/2;
    for (U k = 0; k < count; ++k) {
        const H *a = POINTS(0)+k*n, *b = POINTS(1)+k*n;
        for (U j = 10; j < n-10; ) {
            U u = a[j]>>6, v = (b[j]+63u)>>6;
            I x = x0+(I)u, y = (I)h-(I)v;
            U last = j++;
            /* Consecutive Q6 pairs in the same display cell contribute
               one combined stamp, even through saturation. */
            while (j < n-10 && (a[j]>>6) == u && ((b[j]+63u)>>6) == v)
                ++j;
            U step = 5*(j-last);
            if (w >= 3 && (U)(x-1) < w-2 && (U)(y-1) < h-2) {
                peak = spot(plane+x*h+y,h,step,peak);
                continue;
            }
            for (I dx = -1; dx <= 1; ++dx) {
                if ((U)(x+dx) >= w)
                    continue;
                H *col = plane+(x+dx)*h;
                for (I dy = -1; dy <= 1; ++dy) {
                    if ((U)(y+dy) >= h)
                        continue;
                    U z = sat16(col[y+dy]+((dx || dy) ? step : step*3));
                    col[y+dy] = z;
                    peak = maximum(peak,z);
                }
            }
        }
    }
    DIVISOR = maximum(1,peak/200);
}

/* One column of the former whole-frame flag workspace. Low 24 bits
   count hits, upper byte is a signed difference array for the union of
   independent bank spans. Limits below give 50 * 1001 * 64 < 2^24.
   A second column serves as the other side of a moving average. */
#define WORK ((U *)0x426bff94u)
#define MARK (1u<<24)
#define ALPHA 0x00ffffffu
typedef struct {
    U n, banks, limit, h;
    const H *data;
    I offset[BANKS];
} Grid;

static FN(histogram) U histogram(const Grid *g, I left, I right, U *first)
{
    U n = g->n, h = g->h, limit = g->limit;
    U begin = h, end = 0;
    const H *bank = g->data;
    for (U k = 0; k < g->banks; ++k, bank += n) {
        U lo = h, hi = 0;
        I start = left + g->offset[k];
        I stop = right + g->offset[k];
        /* Never take the following bank's first sample as this bank's
           right endpoint. Hold the nearest endpoint for a partial bin. */
        for (I i = start; i <= stop; ++i) {
            U j = i < 0 ? 0 : minimum((U)i,n-1);
            U q = h*64 - minimum(bank[j],h*64-64);
            U y = minimum(q>>6,limit), f = q&63;
            WORK[y-1] += 64-f;
            WORK[y] += 64;
            WORK[y+1] += f;
            lo = minimum(y,lo);
            hi = maximum(y,hi);
        }
        WORK[lo-1] += MARK;
        WORK[hi+2] -= MARK;
        begin = minimum(begin,lo-1);
        end = maximum(end,hi+1);
    }
    *first = begin;
    return end;
}

/* For each radius r use exactly 2r+1 original entries and round to
   nearest. Copy the r edge cells unchanged. Work only inside contiguous
   occupied runs so a blank row never joins two different acquisitions. */
static FN(smooth) U smooth(H *col, U *a, U len, U span)
{
    U *b = WORK+ROWS;
    for (U r = 8; r; r >>= 1) {
        if (4*r > span || 2*r >= len)
            continue;
        U sum = r, width = 2*r+1;
        for (U i = 0; i < r; ++i) {
            b[i] = a[i];
            b[len-1-i] = a[len-1-i];
        }
        for (U i = 0; i < 2*r; ++i)
            sum += a[i];
        for (U i = 2*r; i < len; ++i) {
            sum += a[i];
            b[i-r] = sum/width;
            sum -= a[i-2*r];
        }
        U *tmp = b;
        b = a;
        a = tmp;
    }
    U peak = 0;
    for (U i = 0; i < len; ++i) {
        U v = sat16(a[i]);
        col[i] = v;
        peak = maximum(v,peak);
    }
    return peak;
}

static FN(finish) U finish(H *col, U first, U last, U base)
{
    U run = first, active = 0, peak = 0;
    for (U y = first; y <= last+1; ++y) {
        U v = WORK[y];
        active += v & ~ALPHA;
        if (active) {
            WORK[y] = (v & ALPHA)+base;
        } else {
            if (run < y) {
                U value = smooth(col+run,WORK+run,y-run,last-first);
                peak = maximum(value,peak);
                while (run < y)
                    WORK[run++] = 0;
            }
            WORK[y] = 0;
            run = y+1;
        }
    }
    return peak;
}

FN(lines) void plot_lines(U tr, U roll)
{
    if (roll && S(U,0x6fc) < S(U,0x708))
        return;
    U w = S(H,8), h = S(H,10), banks = S(H,0x5f4), n = S(U,0x2b0);
    U z = S(U,tr < 2 ? 0x5f8 : 0x610), region = tr < 2 ? 0x10 : 0x16;
    U x = roll ? S(U,0x700) : S(H,region);
    DIVISOR = 1;
    if (!valid(tr,w,h) || !S(H,region+4) || x >= w ||
        !n || !banks || banks > BANKS || !z || z > 500 || n > 300000/banks)
        return;
    U end = roll ? x+minimum(w-x,S(H,0x6f8)) : minimum(w,S(H,region+2));
    /* The main window leaves one look-ahead column on the right.
       Roll already reports the exact width of the accepted stripe. */
    if (!roll && end)
        --end;
    if (end <= x)
        return;
    Grid g;
    g.n = n;
    g.banks = banks;
    g.h = h;
    g.limit = (tr < 2 && S(B,0x2aa) ? h/2 : h)-3;
    g.data = POINTS(tr);
    struct projection axis = {0, (I)(z*65536)};
    if (!roll && z > 1)
        project_axis(&axis,tr,z);
    /* Advance two overlapping boundaries at the true sample spacing.
       Integer scales still include exactly 2*z+1 points per bank. */
    long long pos = axis.offset + ((I)x-(I)(w/2))*(long long)axis.step + 32768;
    for (U k = 0; k < banks; ++k) {
        U origin = S(U,0x2c4+4*k), center = S(U,0x38c+4*k);
        g.offset[k] = (S(U,0x454+4*k) == n && center-origin < n) ?
            (I)(center-origin) - (I)((w&1)*z/2) : (I)(w/2*z);
    }
    /* Full frames are cleared by 0x4003c550 before acquisition. Roll
       replaces a stripe, without losing the remainder of the sweep. */
    if (roll)
        ((void (*)(H *,U,U))0x400356f4u)(HIT(tr)+x*h,0,(end-x)*h);
    ((void (*)(U *,U,U))0x4003570cu)(WORK,0,h);
    U peak = 0;
    for (; x < end; ++x) {
        U first, last = histogram(&g,(I)(pos>>16),(I)((pos+2*axis.step)>>16),&first);
        pos += axis.step;
        U v = finish(HIT(tr)+x*h,first,last,20+5*banks);
        peak = maximum(peak,v);
    }
    DIVISOR = maximum(1,roll ? 45*z/50 : peak/75);
}

/* The four stock probes feed one cursor/channel priority decision. Search
   occupied pixels, not an envelope spanning unrelated acquisitions. */
FN(distance) void plot_distance(U tr)
{
    if (tr >= 4)
        return;
    U radius = minimum(AT(U,0x42e6899cu),STRIDE);
    I x0 = AT(short,0x42e68bb4u)-S(H,4)-1;
    I y0 = AT(short,0x42e68bb6u)-S(H,6);
    U w = S(H,8), h = S(H,10), best = NONE;
    if (valid(tr,w,h) && (U)x0 < w && (U)y0 < h &&
        (!S(B,0x2aa) || (tr < 2 ? (U)y0 <= h/3 : (U)y0 >= h/3))) {
        U left = (U)x0 > radius ? (U)x0-radius : 0;
        U end = minimum(w,(U)x0+radius+1);
        for (U x = left; x < end; ++x) {
            I dx = (I)x-x0;
            U d = dx*dx;
            const H *p = HIT(tr)+x*h;
            for (U dy = 0; dy < h && dy*dy+d < best; ++dy) {
                if (((U)y0 >= dy && p[y0-dy]) || ((U)y0+dy < h && p[y0+dy])) {
                    best = dy*dy+d;
                    break;
                }
            }
        }
        if (best != NONE)
            best = (U)__builtin_sqrt((double)best);
    }
    AT(U,0x42e689d0u+4*tr) = best;
}
