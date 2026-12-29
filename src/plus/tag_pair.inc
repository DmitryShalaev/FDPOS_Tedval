#include "drag.h"

/* Two zero tags share the same 19 px edge. Keep both numbers on the
   side selected by the normal widened CH1/CH2 target. Only the visible
   joint needs a new contact target, and only on the current grid. */
typedef struct { int16_t first,last,zero; uint8_t ch,tip; } Grip;
static Grip grips[4];

static int gripEnd(const Grip *g, int y)
{
    int extent = g->tip-absval(y-g->zero);
    int body = g->tip == 14 ? 8 : 12;
    return extent < body ? body : extent;
}

/* Midpoint ties follow the selected channel. As the zeros separate
   both outer tips still point at the actual sample references. */
static void gripPaint(Grip *g)
{
    unsigned ink = g->ch ? 0x00ffff : 0xffff00;
    RGB(ink);
    for (int y = g->first; y <= g->last; ++y)
        ((void (*)(int,int,int))0x4002eba8u)(y,1,gripEnd(g,y));
    int mid = (g->first + g->last)/2;
    if (g->last - g->first >= 10 && g->tip == 19) {
        FACE(FONT14);
        at(g->ch ? 4 : 7, mid-6, 0, g->ch ? "2" : "1");
    } else {
        /* Seven clear rows still fit both digits even at a clipped rim. */
        static const uint8_t digits[2][7] = {{12,28,12,12,12,12,30},{30,3,3,6,12,24,31}};
        int base = g->tip == 14 ? 2 : 4;
        for (int j = 0; j < 7; ++j) {
            unsigned bits = digits[g->ch][j];
            for (int k = 0; k < 5; ++k)
                if (bits & (16u>>k)) fill(base+k,mid-3+j,1,1,0);
        }
    }
}

/* Find a clear band on either side of the midpoint. The Math arrow
   and its optional second line are never part of a channel grip. */
static int gripBand(Grip *g, int lo, int hi, int m0, int m1, int fromTop, int height, int minimum)
{
    int first = fromTop ? lo : hi, step = fromTop ? 1 : -1;
    int count = 0;
    for (int y = first; y >= lo && y <= hi; y += step) {
        if (y >= m0 && y <= m1) {
            if (count >= minimum) break;
            count = 0;
        } else {
            if (!count) first = y;
            if (++count == height) break;
        }
    }
    if (count < minimum) return 0;
    g->first = fromTop ? first : first-count+1;
    g->last = g->first+count-1;
    return count;
}

static __attribute__((noinline)) void pairPaint(void)
{
    for (int i=0; i<4; ++i) grips[i].tip = 0;
    if (TW(23) || S(uint8_t,0x652) || !S(uint8_t,0x3e) || !S(uint8_t,0x102) ||
        (R(uint8_t,0x40017254)&3)) return;
    int zoom = !!S(uint8_t,0x2aa);
    for (int v = zoom; v <= 2*zoom; ++v) {
        int a = ((int (*)(int,int))0x400546fdu)(0,v);
        int b = ((int (*)(int,int))0x400546fdu)(1,v);
        int r = v == 1 ? 6 : 7, tip = v == 1 ? 14 : 19;
        if (absval(a-b) > 2*r) continue;
        int upper = a>b, p = upper ? b : a, q = upper ? a : b;
        int mid = (p+q-1)/2;
        if (!((p+q)&1) && (S(uint8_t,0x664)&1) == upper) ++mid;
        int h = S(uint16_t,10), split = h/3;
        int top = GRID_T+(v == 2 ? split+1 : 0);
        int bot = GRID_T-2+(v == 1 ? split : h);
        int math = R(uint8_t,0x4001d314);
        int span = (math ? 32 : 16) << (a < 256);
        int lo = p-span, hi = q+span;
        if (lo < top) lo = top;
        if (hi > bot) hi = bot;
        /* The native H and H1/H2 shapes have already been reserved.
           They own their pixels and press priority, including clipping. */
        for (int i = 0; i < DOCK->count; ++i) {
            Bounds *z = DOCK->occupied+i;
            if (z->t == top && z->l <= tip && z->r > 1 &&
                ((DOCK->times & (1u<<i)) || (z->r == 20 && z->b == top+15 &&
                  ((int (*)(int,int,int))0x40023f9du)(1,top+7,v))) && lo < z->b)
                lo = z->b;
        }
        int m0 = -1, m1 = -1;
        if (math) {
            int m = R(int,0x4007a8fc);
            m = clamp(v ? top-1+(m+2-GRID_T)*v/3 : m,top+7,bot-7);
            m0 = m-7;
            m1 = m+7;
            struct { int first,last,top,bottom,arrow; } label;
            ((void (*)(int,void *))0x40018805u)(v,&label);
            if (label.first <= tip) {
                if (label.top < m0) m0 = label.top;
                if (label.bottom > m1) m1 = label.bottom;
            }
        }
        Grip *g = grips + 2*(v==2);
        if (!gripBand(g,lo,mid,m0,m1,0,2*r+1,7) ||
            !gripBand(g+1,mid+1,hi,m0,m1,1,2*r+1,7)) {
            /* Against H or the end of the grid use a short shared tag
               at the closest free side. Keep the two coloured halves. */
            int rows = gripBand(g,lo,hi,m0,m1,mid-lo < hi-mid,22,14);
            if (!rows) continue;
            g[1].last = g->last;
            g[1].first = g->first+rows/2;
            g->last = g[1].first-1;
            /* A displaced tab has a flat side, never a false zero tip. */
        }
        for (int i=0; i<2; ++i) {
            g[i].zero = i ? q : p;
            g[i].ch = upper^i;
            g[i].tip = tip;
            gripPaint(g+i);
        }
        if (DOCK->left == GRID_L)
            reserve(1,g->first,tip+1,g[1].last+1);
    }
}

/* Start the original direct vertical gesture. The rest of the contact,
   including a reversal, fine movement and cancellation, stays native. */
static int pairPress(int x, int y)
{
    if ((unsigned)(x-1) >= 19 || S(uint8_t,0x652) || TW(31)) return 0;
    /* In v0.2.7 the channel picker runs before the cursor picker. A
       covered CH/M shape must not take the press through a visible H1
       or H2. Dispatch exactly as if plot_contact had passed it on. */
    if (S(uint8_t,0x802) && (!S(uint8_t,0x28) || S(uint8_t,0x3c))) {
        int row = y-GRID_T-(S(uint8_t,0x2aa) ? S(uint16_t,10)/3+1 : 0);
        if ((unsigned)row < 25) {
            for (int j=0; j<2; ++j) {
                int dx = absval(x-S(int,0x808+4*j));
                if (dx <= 8 && dx+row < 25) {
                    DRAG->owner = DRAG->axis = 0;
                    /* The native distance comparison is strict. Include
                       the painted eighth pixel for this press only. */
                    unsigned limit = R(unsigned,0x42e6899c);
                    if (limit == 8) R(unsigned,0x42e6899c) = 9;
                    PROC(0x400525d4)();
                    if (limit == 8) R(unsigned,0x42e6899c) = limit;
                    return 1;
                }
            }
        }
    }
    if (!S(uint8_t,0x3e) || !S(uint8_t,0x102) || (R(uint8_t,0x40017254)&3)) return 0;
    for (int i=0; i<4; ++i) {
        const Grip *g = grips+i;
        if (!g->tip || y<g->first || y>g->last || x>gripEnd(g,y)) continue;
        int ch = g->ch;
        volatile Drag *d = DRAG;
        d->original = S(int,0x60+192*ch);
        d->trigger = S(int16_t,0x27e);
        d->owner = ch+1;
        d->view = i>=2 ? 2 : !!S(uint8_t,0x2aa);
        d->axis = d->tap = 0;
        R(uint8_t,0x42e61ff8) = 1;
        return 1;
    }
    return 0;
}
