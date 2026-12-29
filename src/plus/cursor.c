/* The native panel keeps signed picoseconds, mHz and microvolts. Derive
   the intervals from the two cursor coordinates, independently of the
   rounded endpoint readings. Y cursors stay in full-height coordinates
   when Zoom projects them into the detail pane. */
#include <stdint.h>
typedef int64_t I;
#define S(type,offset) (*(volatile type *)(0x40544e68u+(offset)))

/* Denominators are positive, except at coincident time cursors (no 1/dt).
   Bound for the fastest reciprocal numerator: 10^15 * 95 < 2^57.
   The widest interval is 950 * 50 * 10^12 ps before division. */
static __attribute__((noinline)) I nearest(I n, I d)
{
    if (!d) return 0;
    I half = d >> 1;
    /* Select A32 explicitly, as in interpolation.c. A linker import of
       the bare __aeabi_ldivmod address lacks the instruction-set tag. */
    return ((I (*)(I,I))0x4003453cu)(n + (n < 0 ? -half : half), d);
}

static __attribute__((noinline)) void vertical(volatile I *pair, volatile I *delta,
                                               int zero, I gain)
{
    int a = S(int,0x810), b = S(int,0x814);
    int dy = S(uint16_t,0x20);
    pair[0] = nearest((zero-a)*gain, dy);
    pair[1] = nearest((zero-b)*gain, dy);
    *delta = nearest((a-b)*gain, dy);
}

void cursor_values(void)
{
    int top = S(uint16_t,0x0a)-2;
    vertical(&S(I,0x838), &S(I,0x858), top-S(int,0x60), S(I,0x50));
    vertical(&S(I,0x848), &S(I,0x860), top-S(int,0x120), S(I,0x110));

    I ps = S(I,0x590);
    int dx = S(uint16_t,0x1c), zero = S(uint16_t,0xc);
    int a = S(int,0x808)-zero, b = S(int,0x80c)-zero;
    I span = (b-a)*ps;
    S(I,0x818) = nearest(a*ps, dx);
    S(I,0x820) = nearest(b*ps, dx);
    S(I,0x830) = nearest(span, dx);
    /* Do not use the already rounded ps value for the reciprocal.
       At 5 ns/div a single pixel is 52.631... ps, not 53 ps. */
    I freq = nearest(1000000000000000LL*dx, span < 0 ? -span : span);
    S(I,0x828) = span < 0 ? -freq : freq;
}

__attribute__((section(".cursor_m_values")))
void cursor_math(I *values)
{
    int zero = *(volatile int *)0x4007a8fcu - S(uint16_t,6) - 1;
    vertical(values, values+2, zero, *(volatile unsigned *)0x40076f30u);
}

/* The original scaler applies its carry to signed input before removing
   the sign. Restore it for time values (kind 8). The native D-T painter
   then takes the magnitude. D-F is always drawn as a magnitude. */
extern void stock_cursor_scale(int, int, I, I *, int *, int *);
__attribute__((section(".cursor_units")))
void cursor_units(int kind, int unused, I value, I *digits, int *decimals, int *unit)
{
    (void)unused;
    stock_cursor_scale(kind, 0, value < 0 ? -value : value, digits, decimals, unit);
    if (value < 0 && kind == 8)
        *digits = -*digits;
}

/* The native 145px column starts at x=1. Keep the time flags clear
   only where it would shade them. In Zoom it starts in Detail, so the
   Overview clock must not displace the column. */
__attribute__((section(".cursor_top"), noinline))
int cursor_top(volatile uint8_t *s)
{
    int zoom = s[0x2aa];
    int top = *(volatile uint16_t *)(s+6)+(zoom ? 169 : 1);
    if (s[0x802] && (*(volatile int *)(s+0x808) < 154 ||
                     *(volatile int *)(s+0x80c) < 154))
        return top+25;
    if (s[0x580]) {
        int d = zoom ? 0x578 : 0x570;
        /* Same signed delay projection as the native H painter. */
        int x = 475u + ((int (*)(volatile void *,volatile void *))0x40080a70u)(
            s+d, s+(zoom ? 0x5a0 : 0x590));
        if (x < 153) return top+(x < 8 ? 15 : 19);
    }
    return top;
}

/* Return row heights to the original painter and use them again for
   the end of the Zoom column. The four lowest measurement rows occupy
   the entire width. Rows five and six are inset beside the column. */
__attribute__((section(".cursor_end"), noinline))
int cursor_row_count(void)
{
    int n = 0;
    /* visible(group), the same entry used by cursor_background. */
    for (int i = 1; i <= 3; ++i)
        if (((int (*)(int))0x40031ba8u)(i)) n += 4;
    return n;
}

__attribute__((section(".cursor_rows"), noinline))
int cursor_rows(int top, int factory, int *voltage, int n)
{
    int time = S(uint8_t,0x802) ? 5 : 0;
    int rows = cursor_row_count();
    if (n < 0) n = S(uint8_t,0x29) ? 0 : ((int (*)(void *))0x40052bc5u)(0);
    if (S(uint8_t,0x2aa) && n > 24) n = 24;
    int space = 542 - 24*((n+5)/6) - top;
    if (space > 13*factory) space = 13*factory;
    int h = factory;
    if (space < (time + rows)*factory) h = space/(time + rows);
    *voltage = h;
    /* At least 204 pixels remain for <=17 rows. If h < 17, both
       the HOR group and at least two voltage groups are present. */
    if (h < 17) {
        h = 17;
        *voltage = (space-85)/rows;
        if (*voltage < 12) *voltage = 12;
    }
    return h;
}

__attribute__((section(".cursor_end")))
int cursor_end(int n)
{
    int top = cursor_top((volatile uint8_t *)0x40544e68u), voltage;
    int interval = cursor_rows(top,25,&voltage,n);
    return top + (S(uint8_t,0x802) ? 5*interval : 0) + cursor_row_count()*voltage;
}
