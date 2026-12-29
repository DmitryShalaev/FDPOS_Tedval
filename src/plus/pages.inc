/* R41 interface adapted for the T2 gain and unwrapped phase arrays.
   .pages and the translation table fit inside ui_texts_init (v0.2.7).
   The Bode pages work independently of the optional T4 RAM module. */
#define UI __attribute__((noinline, used, section(".pages")))
#define TABLE 0x40047800u
#define LABELS 0x40048e00u
#define DROP(i) AT(unsigned char, LABELS + 128 + (i))
#define MAIN_FONT 0x42e658d8u
#define SMALL_FONT 0x42e65418u
#define GRAY 0xbbbbbbu
#define ORANGE 0xff8800u
#define BLUE 0x0088ffu
#define FACE(font) ((void (*)(U))0x4002ccccu)(font)
#define EXTRA __attribute__((noinline, used, section(".extra")))

/* These entry points live in the main image, even without the RAM
   extension. Only a deliberate tap can start a sweep or calibration. */
EXTRA U prepare_bode(void)
{
    X(0x45) = 1;
    X(0x47) = 0;
    return 34; /* toolbar window */
}

EXTRA void calibrate(void)
{
    U amplitude = W(0x4c), bias = W(0x50);
    CALL0(0x40039eb8u);
    X(0xad18) = 0;
    W(0x4c) = amplitude;
    W(0x50) = bias;
    /* Calibration uses the trace arrays as scratch. Never present their
       mixed contents as measured data. Restore GEN on failure too. */
    prepare_bode();
    CALL0(0x4004d18cu);
}

EXTRA U waiting(void)
{
    if (!X(0x45) || TOUCH(0x17))
        return 0;
    for (U i = 0x4c; i < 0x60; i += 4)
        if (W(0x1000 + i) != W(i))
            X(0x47) = 0;
    if (X(0x47))
        return 0;
    INK(0);
    ((void (*)(U, U, U, U))0x4002ecc4u)(0, 44, 1022, 508);
    FACE(MAIN_FONT);
    FONT(1);
    INK(GRAY);
    static const char ru[] = "Для пуска нажмите II";
    static const char en[] __attribute__((section(".waiten"))) =
        "Tap II at top right to start";
    const char *label = AT(unsigned char, S + 0x7ac) == 3 ? ru : en;
    U w = ((U (*)(const char *))0x4002d164u)(label);
    TEXT((1022 - w) / 2, 290, label);
    return 1;
}

/* Signed average roll-off between the two cursor readings. Swapping the
   flags reverses both differences. A missing gain or zero spacing is not
   a measurement. Suppress values the stock number formatter would clip. */
__attribute__((noinline, section(".slope"))) static void slope(U x, U y)
{
    if (D(0xac98) == MISSING || D(0xac80) < 1)
        return;
    double v = (D(0xac90) - D(0xac88)) / ONE(0x4005dad1u, D(0xac78) / D(0xac70));
    INK(ORANGE);
    for (const char *unit = "dB/dec\0dB/oct\0"; *unit; unit += 7) {
        if (__builtin_fabs(v) <= 999) {
            NUM(0x40038c00u, x, y, 1, v);
            TEXT(x + 56, y, unit);
        }
        v *= 0.3010299956639812;
        y += 17;
    }
}

static __attribute__((noinline, section(".guides"))) void dashes(U x, U y, U limit, U step)
{
    for (; y + 2 <= limit; y += step)
        ((void (*)(U, U, U))0x4002ebc8u)(x, y, y + 2);
}

/* Keep the stock glyph and drag position. Offset only the flag at either
   edge. Leave the top-right legend and the readout table unobstructed. */
__attribute__((noinline, used, section(".flags"))) void draw_flags(void)
{
    if (!X(0xac60))
        return;
    U y0 = H16(2), bottom = y0 + H16(6), x0 = H16(0), w = H16(4);
    U prev = 0, last = 0;
    FACE(SMALL_FONT);
    for (U j = 0; j < 2; j++) {
        U x = W(0xac64 + 4 * j);
        if (x > w)
            x = w;
        U c = x0 + (x < 8 ? 8 : x + 8 > w ? w - 8 : x);
        U y = y0 + (x + 72 >= w ? 54 : 2);
        if (c + 18 - prev <= 36 && y < last + 26)
            y = last + 26;
        prev = c;
        last = y;
        INK(GRAY);
        dashes(x0 + x, y, bottom - (x < 484 ? 61 : 3), 4);
        ((void (*)(U, U, U, U))0x4002ecc4u)(c - 8, y, 17, 14);
        /* Even a shifted flag points at the true sample on the border. */
        for (int i = -8; i <= 8; i++)
            ((void (*)(U, U, U))0x4002ebc8u)(c + i, y + 8,
                y + 24 - __builtin_abs((int)(c + i - (x0 + x))));
        INK(0);
        FONT(2 - j);
        TEXT(c - 3, y, "C");
        TEXT(c - 1 - j, y + 9, j ? "2" : "1");
    }
    FACE(MAIN_FONT);
    FONT(1);
    slope(x0 + 360, bottom - 55);
    readouts();
}

typedef struct {
    H offset;
    signed char dx, dy;
} StringEntry;
_Static_assert(sizeof(StringEntry) == 4, "packed row");

UI void init_text(void)
{
    const StringEntry *e = (const StringEntry *)TABLE;
    for (U i = 0; i < 141; i++)
        for (U k = 0; k < 4; k++, e++) {
            U off = e->offset;
            const char *s =
                (const char *)((off & 0x8000 ? TABLE + 141 * 16 : 0x40089000u) + (off & 0x7fff));
            if (i == 76)
                s = intervals[k];
            ((void (*)(U, const char *, int, int))(0x4004589cu + 48 * k))(i, s, e->dx, e->dy);
        }
}

/* Preserve the serialized one-byte enable field and genuine drag hit zones.
   The adjacent alignment byte is volatile UI state, not serialized. */
static __attribute__((noinline, section(".choice"))) U page(void)
{
    U p = X(0xac61);
    return X(0xac60) ? 2 : (p < 8 && p != 2 ? p : 0);
}
__attribute__((noinline, used, section(".advance"))) void advance_page(void)
{
    U next = (page() + 1) & 7;
    /* Aligned little-endian pair: cursor flag and page index. */
    H16(0xac60) = (next << 8) | (next == 2);
}
UI void caption(U left, U top)
{
    U p = page();
    const char *label = (const char *)(LABELS + 16 * p);
    if (p == 1 && AT(unsigned char, S + 0x7ac) == 3)
        label = "5 уровней";
    U w = ((U (*)(const char *))0x4002d164u)(label);
    U x = left + (w < 166 ? (166 - w) / 2 : 0);
    ((void (*)(U, U, const char *, U, U, U))0x4002d0d4u)(x, top + 25, label, 1, 2, 0);
}

typedef struct {
    double pos, hz, db, phase;
} Mark;
typedef struct {
    Mark left, right;
    double width;
} Band;
static int usable(double v)
{
    return __builtin_fabs(v) <= 300;
}
/* The closest pair of adjacent samples bracketing the chosen drop.
   Never bridge a missing point. Interpolation is in log10(f) and dB. */
static __attribute__((noinline)) Mark crossing(U peak, U n, int direction, double target)
{
    U a = peak;
    double v = DB(a);
    while (a + direction <= n) {
        U b = a + direction;
        double w = DB(b);
        if (!usable(w))
            break;
        if (w <= target && v > target) {
            /* An exact touch inside the passband is not an edge. */
            double y = w;
            U j = b;
            while (y == target && (j += direction) <= n)
                y = DB(j);
            if (y > target && usable(y)) {
                a = j;
                v = y;
                continue;
            }
            double t = (v - target) / (v - w);
            double f = a + direction * t;
            int p = PH(a), q = PH(b);
            double ph = MISSING;
            if (w == target)
                ph = q;
            else if (p != MISSING && q != MISSING)
                ph = p + t * (q - p);
            double hz = interpolate_hz(a, b, n, t, 1);
            if (hz <= 0)
                break;
            return (Mark){f, hz, target, ph};
        }
        a = b;
        v = w;
    }
    return (Mark){-1, 0, MISSING, MISSING};
}
static __attribute__((noinline)) void span(Band *z, U peak, U n, U j)
{
    double target = DB(peak) - DROP(j);
    z->left = crossing(peak, n, -1, target);
    z->right = crossing(peak, n, 1, target);
    z->width = z->left.hz > 0 && z->right.hz > z->left.hz ? z->right.hz - z->left.hz : 0;
}
static void frequency_label(U x, U y, double f)
{
    INK(GRAY);
    if (f > 0)
        NUM(0x40038e40u, x, y, 0, f);
    else
        TEXT(x, y, "--");
}
static void gain_label(U x, U y, double v)
{
    INK(ORANGE);
    /* Only valid peak and edge values reach this formatter. */
    NUM(0x40038dacu, x, y, 1, v);
}
static void phase_label(U x, U y, double ph)
{
    INK(BLUE);
    angle(x, y, 1, ph);
}
/* Marks on one side of the peak have monotone X. Carry the last visible
   marker's X and text baseline. A cluster needs its own row for each tag,
   including when the label flips to the left at the edge of the graph. */
static U mark_line(const Mark *m, U n, const char *label, U prev, U colour, U table)
{
    if (!(m->hz > 0))
        return prev;
    U x0 = H16(0), w = H16(4), y0 = H16(2), bottom = y0 + H16(6) - 3;
    U x = x0 + (U)(m->pos * w / n + 0.5);
    if (x <= x0)
        x = x0 + 1;
    if (x >= x0 + w)
        x = x0 + w - 1;
    /* A tag reaches at most 40 px on either side. Reserve the rightmost
       64 px above row 54 for the stock dB/deg legend, including swatches. */
    U y = y0 + (x + 104 >= x0 + w ? 54 : 4);
    if (x + 80 - (prev >> 16) <= 160 && y < (H)prev + 15u)
        y = (H)prev + 15u;
    if (x < x0 + (colour == ORANGE ? 360 : 482))
        bottom = table - 5;
    INK(0x999999u);
    dashes(x, y, bottom, 7);
    FACE(SMALL_FONT);
    FONT(1);
    U tw = ((U (*)(const char *))0x4002d164u)(label);
    U left = x + 3;
    if (left + tw + 3 >= x0 + w)
        left = x - tw - 3;
    INK(0);
    ((void (*)(U, U, U, U))0x4002ecc4u)(left - 1, y, tw + 2, 13);
    INK(colour);
    TEXT(left, y, label);
    FACE(MAIN_FONT);
    FONT(1);
    return x << 16 | y;
}

/* Preserve the original overlay colours without a call per pixel. */
HERTZ static void shade(U rows, U width)
{
    U height = 17 * rows + 2, left = H16(0) + 6, bottom = H16(2) + H16(6) - 4;
    H *fb = (H *)AT(U, 0x40095498u);
    if (!fb || left + width > 1022 || bottom > 596 || bottom < height)
        return;
    for (U y = bottom - height; y < bottom; y++)
        for (U x = left; x < left + width; x++) {
            H *p = fb + y * 1022 + x;
            U v = *p;
            if (v)
                *p = ((shade6[(v >> 11) * 2 + 1] >> 1) << 11) |
                     (shade6[(v >> 5) & 63] << 5) | (shade6[(v & 31) * 2 + 1] >> 1);
        }
    INK(GRAY);
}
static const char levels[5][7] = {"0dB", "-3dB", "-6dB", "-10dB", "-20dB"};
static void markers(const Mark *peak, U n, U count, const Band *b)
{
    /* R41 shows one slope here. Prefer the left when both -3 and -6
       are present, otherwise the right. A low/high-pass works as well. */
    U left = b[0].left.hz > 0 && b[1].left.hz > 0;
    if (!left && !(b[0].right.hz > 0 && b[1].right.hz > 0))
        left = b[0].left.hz > 0;
    U x = H16(0) + 10, y = H16(2) + H16(6) - 4 - 17 * count;
    U prev = 0, table = y;
    for (U k = 0; k < count; k++, y += 17) {
        const Mark *m = k ? (left ? &b[k - 1].left : &b[k - 1].right) : peak;
        prev = mark_line(m, n, levels[k], prev, ORANGE, table);
        INK(ORANGE);
        TEXT(x, y, levels[k]);
        frequency_label(x + 66, y, m->hz);
        if (m->hz > 0) {
            gain_label(x + 171, y, m->db);
            phase_label(x + 265, y, m->phase);
        }
    }
}
static void peak_info(U x, U y, const Mark *peak, double bw3)
{
    INK(GRAY);
    TEXT(x, y, "Fpk");
    frequency_label(x + 48, y, peak->hz);
    INK(ORANGE);
    TEXT(x, y + 17, "Max");
    gain_label(x + 60, y + 17, peak->db);
    INK(GRAY);
    TEXT(x, y + 34, "Q");
    if (bw3 > 0) {
        double q = peak->hz / bw3;
        /* Q is dimensionless. Keep two decimals and round instead of
           truncating it through the stock +/-999 dB level formatter. */
        if (q < 10000)
            ((void (*)(U, U, U, U, U))0x4002d6f8u)(x + 60, y + 34, (U)(q * 100 + 0.5), 0, 2);
        else
            TEXT(x + 60, y + 34, "10000+");
    } else
        TEXT(x + 60, y + 34, "--");
}
static void bandwidth(const Mark *peak, U n, const Band *z, double bw3)
{
    U x = H16(0) + 10, y = H16(2) + H16(6) - 55;
    U prev = 0;
    for (U i = 0; i < 2; i++) {
        const Mark *m = i ? &z->right : &z->left;
        const char *tag = i ? "C2" : "C1";
        prev = mark_line(m, n, tag, prev, GRAY, y);
        INK(GRAY);
        TEXT(x, y + 17 * i, tag);
        frequency_label(x + 48, y + 17 * i, m->hz);
        if (m->hz > 0)
            phase_label(x + 168, y + 17 * i, m->phase);
    }
    INK(GRAY);
    TEXT(x, y + 34, "BW");
    frequency_label(x + 48, y + 34, z->width);
    peak_info(x + 320, y, peak, bw3);
}
static void summary(const Mark *peak, const Band *b)
{
    U x = H16(0) + 10, y = H16(2) + H16(6) - 89;
    INK(GRAY);
    TEXT(x + 66, y, "C1");
    TEXT(x + 184, y, "C2");
    TEXT(x + 302, y, "BW");
    for (U j = 0; j < 4; j++) {
        U yj = y + 17 * (j + 1);
        INK(ORANGE);
        TEXT(x, yj, levels[j + 1]);
        frequency_label(x + 66, yj, b[j].left.hz);
        frequency_label(x + 184, yj, b[j].right.hz);
        frequency_label(x + 302, yj, b[j].width);
    }
    peak_info(x + 446, y + 34, peak, b[0].width);
}
UI void overlay(void)
{
    if (TOUCH(0x17) || !X(0x47) || H16(4) < 650 || H16(6) < 220)
        return;
    U p = page(), n = W(0x5c);
    if (p == 2) {
        shade(3, 478);
        CALL0(0x40037c3cu);
        return;
    }
    if (!X(0xad19) || !X(0xad1a) || n == 0 || n > 500 || !(D(0x8d18) > 0))
        return;
    U peak = 0;
    double best = MISSING;
    for (U i = 0; i <= n; i++) {
        double v = DB(i);
        if (usable(v) && v > best) {
            best = v;
            peak = i;
        }
    }
    if (best == MISSING)
        return;
    Mark pk = {peak, frequency(peak, n), best, PH(peak)};
    Band bands[4];
    /* All bandwidth pages need -3 dB for Q. Avoid searching the trace
       and converting logarithmic frequencies for unused thresholds. */
    for (U j = 0; j < (p ? 4u : 2u); j++)
        if (p < 4 || !j || j == p - 4)
            span(&bands[j], peak, n, j);
    FACE(MAIN_FONT);
    FONT(1);
    shade((p == 1 || p == 3) ? 5 : 3, p < 2 ? 354 : (p == 3 ? 606 : 476));
    if (p < 2)
        markers(&pk, n, p ? 5 : 3, bands);
    else if (p == 3)
        summary(&pk, bands);
    else
        bandwidth(&pk, n, &bands[p - 4], bands[0].width);
}
