/* Side flags are painted before the six-column measurement area. Compute
   the two limits once per pass so the columns stay aligned as a group.
   Upper rows in Zoom are already to the right of the cursor column. */
typedef struct { int left, right; } RowLimits;

static __attribute__((noinline,section(".row_edges")))
void measure_edges(RowLimits *b, int fullTop, int top)
{
    b->left = 11;
    b->right = 941;
    if (S(B,0x652)) return;
    int zoom = !!S(B,0x2aa);
    int h = S(H,10), y0 = zoom ? 216 : 48;
    int eye = 37, radius = gripRadius(zoom);
    if (MATH_ON) {
        struct { int first,last,top,bottom,arrow; } label;
        ((void (*)(int,void *))0x40018805u)(zoom*2,&label);
        int y = AT(int,0x4007a8fcu);
        if (zoom) y = y0+(y-47)*2/3;
        if (y+7 >= fullTop) b->left = 20;
        if (label.bottom+1 >= fullTop && b->left < label.last+2)
            b->left = label.last+2;
        if (label.arrow) eye = label.last+18;
    }
    for (int i = 0; i < 2; ++i) {
        if (S(B,0x3e + 196*i)) {
            int y = ((int (*)(int,int))0x400546fdu)(i,2*zoom);
            if (y+radius >= fullTop) {
                int edge = HIDDEN & (1u<<i) ? eye+17*(i & HIDDEN) : 20;
                if (b->left < edge) b->left = edge;
            }
        }
        if (S(B,0x803)) {
            int v = S(int,0x810+4*i);
            int y = y0+1+(zoom ? v*2/3 : v);
            if (y+8 >= top) b->right = 926;
        }
    }
    if (b->right == 941 && S(B,0x274) && S(B,0x275)) {
        int v = h-S(short,0x27e);
        if (y0+(zoom ? v*2/3 : v)+7 >= top) b->right = 931;
    }
}

static FN(yt) int measure_list(signed char *ids, int draw)
{
    int math = MATH_ON, n = 0, need = 0;
    if (draw && math) {
        n = ((int (*)(void *))0x40052bc5u)(ids);
        for (int i = 0; i < n; ++i)
            if (ids[i] > 12) need = 1;
        if (need) ((void (*)(void *))0x40018de8u)((void *)0x4001de18u);
    } else {
        /* Touch must not synchronise or rewrite the measurement order. */
        while (n < (math ? 36 : 24)) {
            int id = math ? AT(signed char,0x40052cb8u+n) : S(short,0x880+2*n);
            if (!id) break;
            ids[n++] = id;
        }
    }
    return n;
}

#ifdef PLUS_ACTIVE_ROWS
/* The published block survives a channel toggle. Hide its tiles before
   the formatter draws a stale sign, number or unit. Compact only this
   pass's local copy, identically for drawing and hit testing. Keep Math,
   hidden-but-enabled inputs and the user's saved order intact. */
static __attribute__((noinline,section(".active_rows")))
int active_rows(signed char *ids, int draw)
{
    int n = measure_list(ids, draw);
    int first = S(B,0x3e), second = S(B,0x102);
    int used = 0;
    for (int i = 0; i < n; ++i) {
        int id = ids[i];
        if (id > 12 || (id < 0 ? second : first))
            ids[used++] = id;
    }
    return used;
}
#endif

/* XY uses a 502 px square at x=224. The CH2 arrow covers x=224..242,
   y=center +/- 7. Near the bottom its centre is clipped to 543. */
static FN(channel) int measure_xy(int y, int height)
{
    if (!S(B,0x652)) return 0;
    int v = 550-S(int,0x120);
    if (v > 543) v = 543;
    return (U)(v+7-y) < (U)(height+14);
}

static FN(choose) int measure_bottom(int n, int wide, int *trim)
{
    int need = ((int (*)(int))0x4001d654u)(n)+6+24*wide;
    if (need <= 542) return 542;
    /* The actual number glyph spans y-1 through y+17. Spend
       the remaining bottom margin before touching those pixels. */
    int bottom = need < 545 ? need : 545;
    if (need-bottom > 5*wide) {
        bottom = need-5*wide;
        if (bottom > 549) bottom = 549;
    }
    *trim = need-bottom;
    return bottom;
}

/* x=0 draws. Otherwise hit-test exactly the same rectangles, including
   the stock sloped edge on a partial row. Keep the native formatter and
   the CH1, CH2 and Math sources untouched. */
__attribute__((noinline,section(".row_layout")))
int measure_rows(int x, int y)
{
    if (AT(B,0x42e68bc7u) || S(B,0x29)) return 0;
    signed char ids[36];
#ifdef PLUS_ACTIVE_ROWS
    int n = active_rows(ids,!x);
#else
    int n = measure_list(ids,!x);
#endif
    if (!n) return 0;
    int rows = (n+5)/6, wide = rows < 4 ? rows : 4;
    int inset = MATH_ON && S(B,0x2aa) && S(B,0x803);
    int bottom = 542, trim = 0;
    if (inset) {
        bottom = measure_bottom(n,wide,&trim);
        if (trim > 5*wide) trim = 5*wide;
    }
    RowLimits limits;
    int top = bottom-24*rows+trim;
    if (x && (y < top || y >= bottom)) return 0;
    measure_edges(&limits,inset ? bottom-24*wide+trim : top,top);
    for (int i = 0; i < n; i += 6) {
        int row = i/6;
        int height = 24;
        if (trim && row < wide) height -= (trim+row)/wide;
        bottom -= height;
        int beside = inset && row >= 4;
        /* Leave the first label in place, fit the other five in [243,941).
           This virtual origin makes column one start at 104+139=243. */
        int split = n-i > 1 && measure_xy(bottom,height);
        int left = split ? 104 : beside ? 152 : limits.left;
        int right = limits.right;
        int width = (right-left)/6;
        if (left == 152 && right == 941) width = 130;
        if (x) {
            if (y < bottom) continue;
            if (split && x < 243) return x >= 11 && x < 224;
            return x >= left && x < right &&
                   (n-i >= 6 || x <= left+width*(n-i)-6+y-bottom);
        }
        for (int j = 0; j < 6 && i+j < n; ++j) {
            int l = left+j*width;
            int w = j == 5 ? right-l : width;
            if (split && !j) { l = 11; w = 213; }
            ((void (*)(U))0x4002ea38u)(0x44333333u);
            int slope = j < 5 && i+j == n-1;
            if (slope) w -= 6;
            ((void (*)(int,int,int,int))0x4002ecc4u)(l,bottom,w,height);
            if (slope) {
                for (int k = 0; k < height; ++k)
                    ((void (*)(int,int,int))0x4002eba8u)(bottom+k,l+w,l+w+k);
            }
            int id = ids[i+j], ch = id > 12 ? 2 : id < 0;
            int kind = id > 12 ? id-12 : __builtin_abs(id);
            int text = width == 155 || (split && !j) ? 16+162*j : l+3;
            ((void (*)(int,int,int,int))0x40030af8u)(text,bottom+(height-17)/2,ch,kind);
        }
    }
    return 0;
}
