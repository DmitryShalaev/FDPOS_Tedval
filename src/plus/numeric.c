/* Numeric editor shared by GEN, Bode and the spectrum analyser.
   Fields and key numbers are the existing UI ABI. */
#include <stdint.h>
#include <stddef.h>

typedef unsigned U;
typedef uint8_t B;
#define CODE(name) __attribute__((section("." #name),noinline))
typedef struct {
    B flags, mode, owner, text[20], size, point, negative;
    double value, *real;
    int64_t *wide;
    int *narrow;
    double scratch;
    int64_t scratch64;
    int scratch32;
    B notify;
    void (*apply)(void);
} Edit;
_Static_assert(offsetof(Edit, size) == 23 && offsetof(Edit, value) == 32 &&
    offsetof(Edit, scratch) == 56 && offsetof(Edit, apply) == 80, "keypad offsets");
#define INPUT ((Edit *)0x42e68a88u)

CODE(number_reset) void numberReset(void)
{
    Edit *e = INPUT;
    /* Byte 2 belongs to the window that opened the editor. */
    e->flags = e->mode = 0;
    for (U j=0; j<sizeof e->text; ++j)
        e->text[j] = 0;
    e->size = e->point = e->negative = e->notify = 0;
    e->value = 0;
    e->real = &e->scratch;
    e->wide = &e->scratch64;
    e->narrow = &e->scratch32;
    e->apply = 0;
}

CODE(number_char) void numberAdd(U key)
{
    Edit *e = INPUT;
    if (e->size >= sizeof e->text-1)
        return;
    e->text[e->size++] = key;
    e->text[e->size] = 0;
}

CODE(number_erase) void numberErase(void)
{
    Edit *e = INPUT;
    if (!e->size || e->size >= sizeof e->text)
        return;
    U key = e->text[--e->size];
    if (key == '-')
        e->negative = 0;
    if (key == '.')
        e->point = 0;
    e->text[e->size] = 0;
}

CODE(number_sign) void numberSign(void)
{
    Edit *e = INPUT;
    U n = e->size;
    if (n >= sizeof e->text)
        return;
    if (e->negative && *e->text != '-') {
        if (n >= sizeof e->text-1) {
            e->negative = 0;
            return;
        }
        for (U j=n+1; j>0; j--)
            e->text[j] = e->text[j-1];
        e->text[0] = '-';
        e->size++;
    } else if (!e->negative && n && *e->text == '-') {
        for (U j=1; j<=n; j++)
            e->text[j-1] = e->text[j];
        e->size--;
    }
}

CODE(number_parse) U numberParse(U key)
{
    Edit *e = INPUT;
    U mode = e->mode;
    if (mode-1 > 5 || key < 14 || key > 16 ||
        (key > 14 && mode != 1 && !(mode == 4 && key == 15)))
        return 0;
    U n = e->size, negative = *e->text == '-';
    if (n >= sizeof e->text || e->text[n] || (negative && (mode < 2 || mode > 4)))
        return 0;
    /* <=10 entered digits. Integer significand and powers of ten are
       exact in binary64. Apply the unit BEFORE the one division, so
       an exact number of Hz / mV cannot round just below that integer. */
    U digits = 0, point = 0, places = 0;
    double v = 0;
    for (U j=negative; j<n; j++) {
        U ch = e->text[j];
        if (ch == '.' && !point) {
            point = 1;
            continue;
        }
        U d = ch-'0';
        if (d > 9 || ++digits > 10)
            return 0;
        v = 10*v+d;
        places += point;
    }
    if (!digits)
        return 1;   /* Close an empty editor without programming zero. */
    U shift = mode == 6 ? 1 : (key-14)*3;
    while (shift > places) {
        v *= 10;
        --shift;
    }
    if (places > shift) {
        double denominator = 1;
        while (places-- > shift)
            denominator *= 10;
        v /= denominator;
    }
    if (negative)
        v = -v;
    int i = v > INT32_MAX ? INT32_MAX : v < -INT32_MAX ? -INT32_MAX : (int)v;
    e->value = *e->real = v;
    *e->wide = i;
    *e->narrow = i;
    if (e->notify && e->apply)
        e->apply();
    return 1;
}

/* Oscilloscope spectrum window. All stored frequencies are integer Hz.
   Represent an odd span with its extra Hz on the high side so that the
   centre always equals floor((start+stop)/2), even after a redraw. */
#define A(t,off) (*(t *)(0x42e68668u+(off)))
typedef int64_t Hz;
static inline __attribute__((always_inline)) U positive(Hz v,U last)
{
    return v < 0 ? 0 : v > last ? last : (U)v;
}

static inline __attribute__((always_inline)) U nyquist(void)
{
    Hz n = A(Hz,0x108);
    return n > 0 && n <= 500000000 ? (U)n : 500000000;
}

CODE(axis_limits) void axisLimits(void)
{
    U limit = nyquist(), mode = A(U,0x18c);
    U lo = positive(A(Hz,0x120),limit-1);
    U hi = positive(A(Hz,0x128),limit);
    if (!hi)
        hi = 1;
    if (mode == 3 || mode == 4) {
        U centre = positive(A(Hz,0x130),limit-1);
        U span = positive(A(Hz,0x138),limit);
        if (!span)
            span = 1;
        if (mode == 3) {
            /* Centre key takes priority. Reduce only as far as necessary
               at DC or Nyquist. Keep the requested odd/even width if it fits. */
            if (span > centre*2+1)
                span = centre*2+1;
            if (span > 2*(limit-centre))
                span = 2*(limit-centre);
        }
        lo = centre > span/2 ? centre-span/2 : 0;
        if (lo > limit-span)
            lo = limit-span;
        hi = lo+span;
    } else if (lo >= hi) {
        if (mode == 1)
            lo = hi-1;
        else if (mode == 2)
            hi = lo+1;
        else {
            lo = 0;
            hi = limit;
        }
    }
    A(Hz,0x120) = lo;
    A(Hz,0x128) = hi;
    A(Hz,0x130) = lo+(hi-lo)/2;
    A(Hz,0x138) = hi-lo;
}

CODE(axis_scale) void axisScale(void)
{
    if (*(volatile B *)0x42e68bc7)
        return;
    axisLimits();
    double reference = A(double,0x148), div = A(double,0x140);
    A(double,0x148) = !(reference >= -60) ? -60 : reference > 260 ? 260 : reference;
    A(double,0x140) = !(div >= 1) ? 1 : div > 260 ? 260 : div;
}

CODE(axis_auto) void axisAuto(void)
{
    if (!A(B,4))
        return;
    double peak = A(double,0x10), middle = (A(double,0x20)+A(double,0x28))*.5;
    double div = (peak-middle)/6;
    if (!(div >= 1))
        div = 1;
    A(double,0x140) = div;
    A(double,0x148) = peak+.5*div;
    /* Use the original threshold-band midpoint. With an empty spectrum
       or a band in the upper half, display through Nyquist. */
    U limit = nyquist();
    double centre = A(double,0x48);
    A(U,0x18c) = 0;
    A(Hz,0x120) = 0;
    A(Hz,0x128) = centre >= .5 && centre < limit*.5 ? (U)(2*centre+.5) : limit;
    axisScale();
}
