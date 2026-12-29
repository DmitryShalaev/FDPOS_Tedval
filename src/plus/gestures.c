/* Constrain only waveform drags. The base image owns press timing, tap
   actions, hit priorities, signed 64-bit time shifts and the fine control.
   Reuse its mathematical trace/marker gesture instead of adjusting raw
   touch coordinates. An excursion on a locked axis is still a drag. */
typedef unsigned char B;
typedef unsigned short H;
typedef unsigned U;
#define AT(t,a) (*(volatile t *)(a))
#define S(t,i) AT(t,0x40544e68u+(i))
#define POINT(i) AT(H,0x42e68bb0u+(i))
#define RELEASE_POINT AT(U,0x42e68bb8u)
#define PHASE AT(B,0x42e68bbcu)
#define PICK 0x42e68998u
#define NATIVE AT(B,PICK)
#define REPEAT AT(B,0x42e61ff8u)
#define MATH_ON AT(B,0x4001d314u)
#define HIDDEN AT(B,0x40017254u)
#define FN(name) __attribute__((noinline,section(".plot_" #name)))

/* src/math_view.c, v0.2.7. The tap byte is a nonzero candidate while
   pending. Encode the requested axis there until the drag exceeds slop.
   A new contact always resets owner before classifying a new gesture. */
enum { NORMAL, OVERVIEW, DETAIL };
enum { EMPTY, CH1, CH2, MATH, BODY, PAN, NATIVE_DRAG, MEASURE_ROW };
enum { DIRECT, PENDING, TIME, LEVEL, THRESHOLD, FREE_DRAG, CHANNEL_TAG };
#include "drag.h"

/* Stock paints H over T. Reuse its exact H outline, including the side
   arrows when the zero-time point lies beyond the current viewport.
   The T painter at 0x40024238 uses fixed LCD columns, even in Zoom. */
static FN(marker) U plot_marker(int x, int y, U view)
{
    if (((int (*)(int,int,int))0x40023f9du)(x,y,view))
        return TIME;
    if (x < 931 || x > 949 || !S(B,0x274) || !S(B,0x275))
        return 0;
    int top = S(H,6), h = S(H,10), bottom = top+h;
    int row = h - S(short,0x27e);
    if (view == OVERVIEW) {
        bottom = top + h/3;
        row /= 3;
    } else if (view == DETAIL) {
        top += h/3+1;
        row = row*2/3;
    }
    int cy = top + row;
    if (cy < top+8) cy = top+8;
    if (cy > bottom-8) cy = bottom-8;
    int d = __builtin_abs(y-cy);
    int hit = view == OVERVIEW ? d <= 6 && x >= 936+d : d <= 7 && x >= 931+d;
    return hit ? THRESHOLD : 0;
}

/* Change the trigger relative to the original press. Do not move the
   selected channel, even after crossing into another pane. */
static FN(threshold) int plot_threshold(U event)
{
    volatile Drag *d = DRAG;
    U pos = event == 2 ? 8 : 0;
    REPEAT = event != 2;
    if (event == 2) {
        d->owner = EMPTY;
        if (!RELEASE_POINT) return 1;
    }
    PHASE = 0;
    int delta = (int)POINT(pos+2)-POINT(6);
    if (d->view == OVERVIEW) delta *= 3;
    if (d->view == DETAIL) delta = delta*3/2;
    if (S(B,0x671)) delta /= 10;
    int level = d->trigger-delta, high = S(H,10)-4;
    if (level < 4) level = 4;
    if (level > high) level = high;
    if (level == S(short,0x27e)) return 1;
    S(short,0x27e) = level;
    return 2;
}

static FN(channel) U plot_channel(void)
{
    U mask = (S(B,0x3e) ? 1u : 0u) | (S(B,0x102) ? 2u : 0u);
    mask &= ~HIDDEN;
    return mask == 3 ? CH1+(S(B,0x664)&1u) : mask;
}

/* Include the shared marker in the cursor and measurement gutters.
   Use the stock width except near two overlapping input arrows. */
static FN(full) int gripMargin(int top)
{
    return (MATH_ON ? 32 : 16) << top;
}

static FN(yt) int gripRadius(int zoom)
{
    if (!S(B,0x3e) || !S(B,0x102)) return 7;
    int a = ((int (*)(int,int))0x400546fdu)(0,2*zoom);
    int b = ((int (*)(int,int))0x400546fdu)(1,2*zoom);
    if (__builtin_abs(a-b) > 14) return 7;
    /* H and H1/H2 only affect the upper part of either grid.
       The detail strip ends at 241, plus 14 rows of possible overlap. */
    return gripMargin(a < 256);
}

#include "measure_rows.inc"

static FN(collect) int plot_measure(int x, int y)
{
    if ((U)(x-11) >= 930 || (U)(y-398) >= 151) return 0;
    return measure_rows(x, y);
}

/* The painted 19 x 15 arrow (14 x 13 in Overview) keeps its exact
   priority in math_view.c. Extend the target in the free grid to 72 x 65
   LCD pixels around its projected row. Reuse channel_center: it includes
   clipping at the two rims, the normal one-pixel offset and both Zoom
   scales. With coincident zeros, grab above for CH1 and below for CH2. */
static FN(yt) U plot_near_tag(U view, int y)
{
    U hidden = HIDDEN;
    int a = S(B,0x3e) && !(hidden & 1) ?
            y - ((int (*)(int,U))0x400546fdu)(0,view) : 1024;
    int b = S(B,0x102) && !(hidden & 2) ?
            y - ((int (*)(int,U))0x400546fdu)(1,view) : 1024;
    int da = __builtin_abs(a), db = __builtin_abs(b);
    if (da > 32 && db > 32) return EMPTY;
    if (a == b && a) return a < 0 ? CH1 : CH2;
    if (da == db) return CH1 + (S(B,0x664) & 1u);
    return da < db ? CH1 : CH2;
}

FN(choose) void plot_choose(void)
{
    ((void (*)(void))0x40069b0cu)();
    U target = NATIVE;
    volatile Drag *d = DRAG;
    if (AT(B,0x42e68bc7u)) return;
    if (target >= 7 && target <= 13) {
        if (target == 13 && plot_measure(POINT(4),POINT(6))) {
            d->owner = MEASURE_ROW;
            NATIVE = 0;
        } else {
            d->owner = NATIVE_DRAG;
            d->tap = 1;
        }
        return;
    }
    /* Dedicated time handles, cursors, XY and non-plot controls retain
       their own entire gestures, including a press in the corner. */
    if ((target && (target < 3 || target > 6)) || S(B,0x652))
        return;
    U w = S(H,8), h = S(H,10), x = POINT(4)-S(H,4)-1, y = POINT(6)-S(H,6)-1;
    if (x >= w || y >= h)
        return;
    U view = S(B,0x2aa) ? (y < h/3 ? OVERVIEW : DETAIL) : NORMAL;
    U marker = plot_marker(POINT(4),POINT(6),view);
    if (!marker && plot_measure(POINT(4),POINT(6))) {
        d->owner = MEASURE_ROW;
        NATIVE = 0;
        return;
    }
    U dx = w-1-x;
    /* The closest edge wins inside the overlap. Equal distances favour
       time. Use the actual 10 by 8 division grid, including a reduced grid. */
    U right = dx < (w+5)/10, top = y < (h+4)/8;
    U owner = d->owner, axis = marker;
    if (!axis && x < 72) {
        U tag = plot_near_tag(view,POINT(6));
        if (tag) {
            owner = tag;
            axis = CHANNEL_TAG;
        }
    }
    if (!axis)
        axis = right || top ? (right && (!top || dx < y) ? LEVEL : TIME) : FREE_DRAG;
    if (axis == TIME || axis == THRESHOLD) {
        owner = PAN;
        /* H moves the main clock in the overview. The surrounding
           strip still moves the lens relative to that clock. */
        if (marker == TIME && view == OVERVIEW) view = NORMAL;
    } else if (owner == PAN || owner == EMPTY) {
        /* Prefer the picked trace. An empty frame or short STOP record
           can leave entire columns empty. Use the selected visible input
           there, or the Math zero if it is the only visible trace. */
        if (target) {
            owner = CH1+((target-3)&1);
        } else {
            U channel = plot_channel();
            if (channel) owner = channel;
            else if (MATH_ON) owner = BODY;
            else return;
        }
    }
    U delay = view == NORMAL ? 0x570 : 0x578;
    d->delay[0] = S(U,delay);
    d->delay[1] = S(U,delay+4);
    d->original = owner >= MATH ? AT(int,0x4007a8fcu) : S(int,owner == CH1 ? 0x60 : 0x120);
    d->trigger = S(short,0x27e);
    d->view = view;
    d->owner = owner;
    /* Physical traces start with the first pixel as in v0.2.7. */
    d->axis = axis == FREE_DRAG && owner <= CH2 ? FREE_DRAG : PENDING;
    d->tap = axis;
}

/* The XY and cursor handler only compares down/up coordinates for taps.
   Keep its normal motion and clamps. A return to the press is a drag
   even when the last move and the release arrive as one packet. */
static FN(channel) int plot_native_release(int returned)
{
    volatile Drag *d = DRAG;
    d->owner = EMPTY;
    U point = RELEASE_POINT;
    if (point && (!returned || d->tap)) return 0;
    REPEAT = PHASE = 0;
    if (!point) return 1;
    /* Baselines captured by v0.2.7 at 0x400546b8. */
    U value = AT(U,PICK+8), target = NATIVE;
    if (target == 13) {
        S(U,0x60) = value;
        S(U,0x120) = AT(U,PICK+16);
    } else if (target >= 7 && target <= 10) {
        S(U,0x808+(target-7)*4) = value;
    } else if (target == 11 || target == 12) {
        AT(U,0x4091f39cu+(target-11)*4) = value;
    }
    return 2;
}

extern int cursor_top(volatile B *);
extern int cursor_rows(int, int, int *, int);
extern int cursor_row_count(void);
int cursor_x(int y, int h);

static FN(yt) int cursor_height(int top, int *v)
{
    signed char ids[36];
    int n = S(B,0x29) ? 0 : measure_list(ids,0);
    return cursor_rows(top,S(B,0x2aa) ? 25 : 33,v,n);
}

static __attribute__((noinline,section(".cursor_hit")))
int cursor_hit(int x, int y)
{
    int top = cursor_top((volatile B *)0x40544e68u);
    if (y < top) return 0;
    int v, h = cursor_height(top,&v);
    int split = top+(S(B,0x802) ? 5*h : 0);
    if (y >= split) {
        if (y >= split+v*cursor_row_count()) return 0;
        top = split;
        h = v;
    }
    /* Leave even the unused pixels of an indented row available to the
       enlarged channel target. The painted label still has priority. */
    return x >= 20 || cursor_x(y-(y-top)%h,h) == 9;
}

/* Inspect only a new contact, before the stock Math and cursor pickers.
   A drag that enters the column keeps its original owner through release. */
static __attribute__((noinline,section(".cursor_press")))
int plot_original(void)
{
    if (PHASE == 1 && S(H,0x802) && !S(B,0x652) && !AT(B,0x42e68bc7u) &&
        (!S(B,0x28) || S(B,0x3c)) && (U)(POINT(4)-1) < 145 &&
        cursor_hit(POINT(4),POINT(6))) {
        DRAG->owner = MEASURE_ROW;
        NATIVE = REPEAT = PHASE = 0;
        return 1;
    }
    return ((int (*)(void))0x40024295u)();
}

/* Called before the stock per-window button handler. Preserve stationary
   taps, but never turn a GT911 cancellation into a new tap or motion. */
FN(contact) int plot_contact(void)
{
    U event = PHASE;
    volatile Drag *d = DRAG;
    if (event != 1 && d->owner) {
        U last = event == 2 ? 8 : 0;
        int dx = (int)POINT(last)-POINT(4);
        int dy = (int)POINT(last+2)-POINT(6);
        int moved = __builtin_abs(dx) >= 6 || __builtin_abs(dy) >= 6;
        /* A slightly imprecise tap by the arrow must not select a
           different timebase. Hold off vertical motion until slop. */
        if (d->owner == MEASURE_ROW ||
            (event == 2 && d->tap == CHANNEL_TAG && !moved)) {
            if (event == 2) d->owner = EMPTY;
            REPEAT = PHASE = 0;
            return 1;
        }
        if (d->owner == NATIVE_DRAG) {
            if (moved) d->tap = 0;
            return event == 2 ? plot_native_release(!dx && !dy) : 0;
        }
        if (d->axis == PENDING && d->tap >= TIME && moved) {
            d->axis = d->tap;
            d->tap = 0;
        }
        if (d->axis == THRESHOLD)
            return plot_threshold(event);
        U axis = d->axis;
        if ((axis == TIME || (axis == FREE_DRAG && S(B,0x580))) &&
            (dx || dy || !d->tap) && (event != 2 || RELEASE_POINT)) {
            /* The stock marker path supplies vertical travel with each
               pane's own scale and release handling. Restore signed time
               from the press even at dx == 0 on a reverse drag. */
            U index = d->view == NORMAL ? 0x570 : 0x578;
            U lo = S(U,index), hi = S(U,index+4);
            if (axis == FREE_DRAG)
                ((void (*)(volatile U *,int,U))0x40017d60u)(
                    d->delay,S(B,0x671) ? dx/10 : dx,d->view);
            int vertical = ((int (*)(void))0x40024295u)();
            /* A repeated GT911 position still needs release handling,
               but should not invalidate every window of a stopped UI. */
            if (axis == FREE_DRAG && vertical == 2) return 2;
            return lo != S(U,index) || hi != S(U,index+4) ? 2 : 1;
        }
    }
    return plot_original();
}

/* Keep the cursor column at x=1..145. The input flags occupy x=1..19.
   The native HOR formatter shares one origin for its four numeric rows.
   Headers and voltage rows each have their own origin. */
FN(yt) int cursor_x(int y, int h)
{
    int zoom = !!S(B,0x2aa), r = gripRadius(zoom);
    for (int i = 0; i < 2; ++i) {
        if (!S(B,0x3e + 196*i)) continue;
        int pos = ((int (*)(int,int))0x400546fdu)(i,2*zoom);
        if ((U)(pos+r-y) < (U)(h+2*r)) return 20;
    }
    if (MATH_ON) {
        int pos = AT(int,0x4007a8fcu);
        int limit = S(H,6)+S(H,10)-8;
        int top = zoom ? 224 : 56;
        if (zoom) pos = 216+(pos-47)*2/3;
        if (pos < top) pos = top;
        if (pos > limit) pos = limit;
        if ((U)(pos+7-y) < (U)(h+14)) return 20;
    }
    return 9;
}

FN(yt) int cursor_fill(int x, int y, int w, int h)
{
    int label = cursor_x(y,h);
    int left = label == 20 ? 20 : x;
    ((void (*)(int,int,int,int))0x4002ecc4u)(left,y,w+x-left,h);
    return label;
}
