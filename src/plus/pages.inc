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
#define ORANGE 0xffa000u
#define BLUE 0x0088ffu
#define FACE(font) ((void (*)(U))0x4002ccccu)(font)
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
            ((void (*)(U, const char *, int, int))(0x4004589cu + 48 * k))(i, s, e->dx, e->dy);
        }
}

/* Preserve the serialized one-byte enable field and genuine drag hit zones.
   The adjacent alignment byte is volatile UI state, not serialized. */
static U page(void)
{
    U p = X(0xac61);
    return X(0xac60) ? 2 : (p < 8 && p != 2 ? p : 0);
}
__attribute__((noinline, used, section(".advance"))) void advance_page(void)
{
    U next = (page() + 1) & 7;
    X(0xac61) = next;
    X(0xac60) = next == 2;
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
    return v >= -300 && v <= 300;
}
static double frequency(double pos, U n)
{
    return ((double (*)(double, double))0x4005d4a5u)(10.0, D(0x8d08) + D(0x8d18) * (pos / n));
}
/* The closest pair of adjacent samples bracketing the chosen drop.
   Never bridge a missing point. Interpolation is in log10(f) and dB. */
static __attribute__((noinline)) Mark crossing(U peak, U n, int direction, double target)
{
    U a = peak;
    double v = DB(a);
    while (direction > 0 ? a < n : a > 0) {
        U b = a + direction;
        double w = DB(b);
        if (!usable(w))
            break;
        if (w <= target && v > target) {
            double t = (v - target) / (v - w);
            double f = a + direction * t;
            int p = PH(a), q = PH(b);
            double ph = MISSING;
            if (w == target)
                ph = q;
            else if (p != MISSING && q != MISSING)
                ph = p + t * (q - p);
            return (Mark){f, frequency(f, n), target, ph};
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
    if (usable(v))
        NUM(0x40038dacu, x, y, 1, v);
    else
        TEXT(x, y, "--");
}
static void phase_label(U x, U y, double ph)
{
    INK(BLUE);
    angle(x, y, 1, ph);
}
static U mark_line(const Mark *m, U n, const char *label, U tier, U colour)
{
    if (!(m->hz > 0))
        return 0;
    U x0 = H16(0), w = H16(4), y0 = H16(2), bottom = y0 + H16(6) - 3;
    U x = x0 + (U)(m->pos * w / n + 0.5);
    if (x <= x0)
        x = x0 + 1;
    if (x >= x0 + w)
        x = x0 + w - 1;
    INK(0x999999u);
    for (U y = y0 + 3; y + 2 <= bottom; y += 7)
        ((void (*)(U, U, U))0x4002ebc8u)(x, y, y + 2);
    INK(colour);
    FACE(SMALL_FONT);
    FONT(1);
    U tw = ((U (*)(const char *))0x4002d164u)(label);
    U left = x + 3;
    if (left + tw + 3 >= x0 + w)
        left = x - tw - 3;
    TEXT(left, y0 + 4 + tier * 15, label);
    FACE(MAIN_FONT);
    FONT(1);
    return x;
}

/* Use the stock rectangle's exact RGB565 blender on the grid and curves.
   Most of this area is already black: black over black changes no pixel. */
static void shade(U rows, U width)
{
    U height = 17 * rows + 2, left = H16(0) + 6, bottom = H16(2) + H16(6) - 4;
    const H *fb = (const H *)AT(U, 0x40095498u);
    if (!fb || left + width > 1022 || bottom > 596)
        return;
    INK(0x50000000u);
    for (U y = bottom - height; y < bottom; y++)
        for (U x = left; x < left + width; x++)
            if (fb[y * 1022 + x])
                ((void (*)(U, U))0x4002ea88u)(x, y);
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
    U prev = 0, tier = 0;
    for (U k = 0; k < count; k++, y += 17) {
        const Mark *m = k ? (left ? &b[k - 1].left : &b[k - 1].right) : peak;
        U col = m->hz > 0 ? H16(0) + (U)(m->pos * H16(4) / n + 0.5) : 0;
        if (k && col && col + 53 > prev && prev + 53 > col)
            tier++;
        else
            tier = 0;
        prev = mark_line(m, n, levels[k], tier, ORANGE);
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
    TEXT(x, y + 17, "Peak");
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
    U close = z->left.hz > 0 && z->right.hz > 0 && (z->right.pos - z->left.pos) * H16(4) < n * 28;
    for (U i = 0; i < 2; i++) {
        const Mark *m = i ? &z->right : &z->left;
        const char *tag = i ? "C2" : "C1";
        mark_line(m, n, tag, i * close, GRAY);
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
    if (TOUCH(0x17) || !X(0x47) || H16(4) < 650 || H16(6) < 160)
        return;
    U p = page(), n = W(0x5c);
    if (p == 2) {
        shade(3, 330);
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
