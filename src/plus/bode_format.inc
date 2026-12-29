/* Stock number and text renderers, including the layout-only query used
   for centring tick labels. Round at the final displayed resolution. */
#define LEVEL __attribute__((noinline, used, section(".level")))
#define HERTZ __attribute__((noinline, used, section(".hertz")))
#define LABEL_DATA __attribute__((section(".fmt_data")))
#define INTEGER(x, y, sign, n, digits) \
    ((void (*)(U, U, long long, U))((sign) ? 0x4002d6d4u : 0x4002d6f8u))(x, y, n, digits)

LEVEL void level_number(U x, U y, U sign, double v)
{
    double mag = __builtin_fabs(v);
    if (!(mag <= 999.0)) {
        TEXT(x, y, "--");
        return;
    }
    U digits = mag < 9.995 ? 2 : mag < 99.95 ? 1 : 0;
    int n = (int)(mag * (digits == 2 ? 100.0 : digits == 1 ? 10.0 : 1.0) + 0.5);
    INTEGER(x, y, sign & 255, v < 0 ? -n : n, digits);
}

HERTZ U frequency_number(U x, U y, U width_only, double hz)
{
    /* Stock unit strings, shared with the factory label set. */
    static const char *const units[] LABEL_DATA = {
        (const char *)0x40039238, (const char *)0x4003923c,
        (const char *)0x40039248, (const char *)0x40039250};
    if (!(hz >= 0.0 && hz < 1e10))
        return 0;
    U step = 1, unit = 0, digits = 0;
    while (step < 10000000 && hz >= 999.5 * step) {
        step *= 10;
        if (!digits) {
            digits = 2;
            unit++;
        } else
            digits--;
    }
    U n = (U)(hz / step + 0.5);
    if (width_only & 255) {
        U width = ((U (*)(long long, U))0x4002d71cu)(n, digits);
        /* WIDTH includes the two trailing pixels the stock text width
           routine omits. The unit starts a further four pixels to the right. */
        return width + 6 + ((U (*)(const char *))0x4002d164u)(units[unit]);
    }
    INTEGER(x, y, 0, n, digits);
    TEXT(x + WIDTH + 4, y, units[unit]);
    return 0;
}

/* The control counts intervals. An inclusive sweep of 20 intervals returns
   21 rows. Leave the firmware's persistent configuration and limits intact. */
static const char intervals[4][20] LABEL_DATA = {
    "区间数", "Intervals", "Интервалы", "Intervalos"
};

/* RGB565 black over the trace, opacity as in the original panel. Each
   6-bit channel c becomes ((4*c + 3)*80/255) >> 2. A 5-bit channel
   uses entry 2*c+1 shifted right once. No multiply inside the pixel loop. */
static const unsigned char shade6[64] LABEL_DATA = {
    0, 0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4, 4,
    5, 5, 5, 6, 6, 6, 7, 7, 7, 8, 8, 8, 9, 9, 9, 9,
    10, 10, 10, 11, 11, 11, 12, 12, 12, 13, 13, 13, 14, 14, 14, 14,
    15, 15, 15, 16, 16, 16, 17, 17, 17, 18, 18, 18, 19, 19, 19, 20
};
