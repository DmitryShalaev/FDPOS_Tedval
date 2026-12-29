/* Same drawing calls, font descriptors, channel colours and button dimensions
   as the factory panels. All coordinates refer to the 1022 x 600 LCD. */
#include <stdint.h>
#include "api.h"
#define R(t, a) (*(volatile t *)(uintptr_t)(a))
#define G(t, o) R(t, 0x42e42880 + (o))
#define S(t, o) R(t, 0x40544e68 + (o))
#define PROC(a) ((void (*)(void))(uintptr_t)(a))
/* Two adjacent NUL-terminated literals need one address per caption.
   sizeof(en) includes the separator, even for multibyte text. */
static __attribute__((noinline)) const char *caption(const char *pair, unsigned offset)
{
    return S(unsigned char, 0x7ac) == 3 ? pair + offset : pair;
}
#define T(en, ru) caption(en "\0" ru, sizeof(en))
#define TW(o) R(uint8_t, 0x42e68bb0 + (o))
#define PX(o) R(uint16_t, 0x42e68bb0 + (o))
#define FRAME R(unsigned, 0x430606d0)
#define RGB(c) ((void (*)(unsigned))0x4002ea38u)(c)
#define FACE(p) ((void (*)(unsigned))0x4002ccccu)(p)
#define GAP(n) ((void (*)(unsigned))0x4002dc40u)(n)
/* FNIRSI's initialized menu palette, SYS + 0x3dd550. */
#define FG 0xdddddd
#define INACTIVE 0x999999
#define PANEL 0x222222
/* FDSS clients recognise a modal panel by its 0x2104 RGB565 background.
   Grid readouts use a distinct shade so they leave shortcuts available. */
#define READOUT 0x202428
#define KEY 0x444444
#define PICK 0x0088ff
#define CH1 0xffdd00
#define CH2 0x00ddff
#define OKAY 0x00ee55
#define WARN 0xff5533
#define FONT14 0x42e658d8
#define FONT18 0x42e65d98
#define FONT12 0x42e65418
#define CH(k) ((k) ? CH2 : CH1)
static int hit(int x, int y, int l, int t, int w, int h)
{
    return x >= l && x < l + w && y >= t && y < t + h;
}
static void fill(int x, int y, int w, int h, unsigned c)
{
    if (x < 0 || y < 0 || w < 1 || h < 1 || x + w > 1022 || y + h > 600)
        return;
    RGB(c);
    ((void (*)(unsigned, unsigned, unsigned, unsigned))0x4002ecc4)(x, y, w, h);
}
static unsigned width(const char *s)
{
    return ((unsigned (*)(const char *))0x4002d164)(s);
}
static void at(int x, int y, unsigned col, const char *s)
{
    if (x >= 0 && y >= 0 && x < 1022 && y < 582) {
        RGB(col);
        ((void (*)(int, int, const char *))0x4002ce7c)(x, y, s);
    }
}
static void lineText(int x, int y, unsigned col, const char *s)
{
    FACE(FONT14);
    GAP(1);
    RGB(col);
    ((void (*)(int, int, const char *, int, int, int))0x4002d0d4)(x, y, s, 1, 2, 0);
}
static void mid(int x, int y, int w, int h, unsigned col, const char *s, int large)
{
    int pixels = large ? 19 : 14;
    FACE(large ? FONT18 : FONT14);
    GAP(2);
    int tw = width(s);
    if (tw > w - 6) {
        GAP(1);
        tw = width(s);
    }
    if (tw > w - 6) {
        FACE(FONT12);
        pixels = 12;
        tw = width(s);
    }
    if (tw > w)
        return;
    at(x + (w - tw) / 2, y + (h - pixels) / 2, col, s);
}
static void key(int x, int y, int w, int h, const char *s, int active)
{
    fill(x, y, w, h, active ? PICK : KEY);
    mid(x, y, w, h, active ? 0 : INACTIVE, s, 0);
}
static int numstr(char *out, int n, int dp, int plus)
{
    char tmp[16];
    int i = 0, k = 0;
    unsigned m = n < 0 ? 0u - (unsigned)n : (unsigned)n;
    if (n < 0)
        out[k++] = '-';
    else if (plus)
        out[k++] = '+';
    do {
        tmp[i++] = '0' + m % 10;
        m /= 10;
    } while (m || i <= dp);
    while (i) {
        out[k++] = tmp[--i];
        if (i == dp && dp)
            out[k++] = '.';
    }
    out[k] = 0;
    return k;
}
static void append(char *buf, int k, const char *s)
{
    while (*s)
        buf[k++] = *s++;
    buf[k] = 0;
}
static void dirty(void)
{
    PROC(0x4003cdc0)();
}
static void closePanel(void)
{
    TW(31) = 0;
    R(uint16_t, 0x42e68bc8) = 0x0405;
    dirty();
}
static unsigned lastTick(void)
{
    return R(unsigned, 0x42e68cd8u);
}
