#include "theme.h"
#include "meter.h"
#define TRIG(i) R(unsigned, 0x4305dcc0 + 4 * (i))
#include "generator.inc"
static int rfOff;
#include "resume.inc"

static int xwin = 647, ywin = 88, sel, grab, bx, by, refOn, writeError;
static double ref[2];
static unsigned lastMeter, resetTime;
static int showReset;
static int lastRoll;
static unsigned root(void)
{
    return TW(24);
}
static int scene(void)
{
    return TW(26) == 1 && TW(30) == 5 && !TW(32);
}
static void invalidateMeter(void)
{
    for (int i = 0; i < 2; i++) {
        VU(i, AVG_COUNT) = 0;
        VU(i, READING_STATE) = 0;
        VU(i, LIMITS_VALID) = 0;
    }
    lastRoll = S(uint8_t, 0x28);
}
static void meterMode(int next)
{
    if (!VMODE || !next) {
        AVG = 0;
        refOn = 0;
        invalidateMeter();
        /* Wait for a complete Roll screen. Preserve the last frame and
           MIN/MAX epoch when switching between the two meter layouts. */
        lastMeter = FRAME - !lastRoll;
    }
    showReset = 0;
    VMODE = next;
    grab = 0;
    HOLD = 0;
    dirty();
}
static void resetLimits(void)
{
    /* The R41 core starts a fresh sum when AVG_COUNT is zero and seeds both
       limits from the first complete result when LIMITS_VALID is clear.
       Keep the displayed DC, REL and HOLD intact. Never reuse the old frame. */
    lastMeter = FRAME;
    for (int k = 0; k < 2; k++) {
        VU(k, AVG_COUNT) = 0;
        VU(k, LIMITS_VALID) = 0;
        VD(k, 64) = VD(k, 72) = 0;
    }
    resetTime = lastTick();
    showReset = 1;
    dirty();
}
static void getValues(void)
{
    if (HOLD)
        return;
    if (lastRoll != S(uint8_t, 0x28))
        invalidateMeter();
    if (lastMeter == FRAME)
        return;
    lastMeter = FRAME;
    if (lastRoll) {
        rollValues();
        return;
    }
    for (int k = 0; k < 2; k++)
        ((void (*)(int))0x4305f871)(k);
}
static void vformat(int k, int i, char *buf)
{
    unsigned state = VU(k, READING_STATE);
    if (state != 1 || (i == 6 && !(FREQ(k) > 0)) || ((i == 4 || i == 5) && !VU(k, LIMITS_VALID))) {
        append(buf, 0, state == 2 ? "OFF" : state == 4 ? "OL" : "--");
        return;
    }
    double value = i == 6 ? FREQ(k) : VD(k, 32 + 8 * i);
    if (refOn && (!i || i == 4 || i == 5))
        value -= ref[k];
    if (!(value >= -1e9 && value <= 1e9)) {
        append(buf, 0, "--");
        return;
    }
    double mag = __builtin_fabs(value);
    const char *unit = " V";
    int dp = 3;
    if (i == 6) {
        if (mag >= 1000000) {
            value *= 1e-6;
            unit = " MHz";
        } else if (mag >= 1000) {
            value *= .001;
            unit = " kHz";
        } else
            unit = " Hz";
    } else if (mag > 0.0000005 && mag < 0.99995) {
        value *= 1000;
        dp = 2;
        unit = " mV";
    } else if (mag > 10000) {
        append(buf, 0, "OL");
        return;
    }
    int n = (int)(value * (dp == 3 ? 1000 : 100) + (value < 0 ? -.5 : .5));
    append(buf, numstr(buf, n, dp, 0), unit);
}
static void window(void)
{
    int x = xwin, y = ywin;
    char buf[32];
    fill(x, y, 288, 163, PANEL);
    fill(x, y, 288, 3, CH(sel));
    key(x + 8, y + 9, 76, 32, sel ? "CH2" : "CH1", 0);
    /* REL and AVG survive a switch from the full meter to the window. */
    const char *title = AVG ? T("Voltmeter AVG 4", "Вольтметр AVG 4") : T("Voltmeter", "Вольтметр");
    mid(x + 84, y + 9, 148, 32, CH(sel), title, 0);
    key(x + 240, y + 9, 40, 32, "X", 0);
    for (int j = 0; j < 3; j++) {
        int row = y + 47 + 37 * j;
        fill(x + 8, row, 272, 1, KEY);
        const char *label = j == 0 ? (refOn ? "DC REL" : "DC") : j == 1 ? "AC RMS" : "F";
        lineText(x + 17, row + 10, INACTIVE, label);
        vformat(sel, j == 0 ? 0 : j == 1 ? 2 : 6, buf);
        mid(x + 92, row, 186, 34, CH(sel), buf, 1);
    }
}
static void fullMeter(void)
{
    static const char *names[] = {"DC", "AC RMS", "AC+DC RMS", "Vpp", "DC MIN", "DC MAX", "F"};
    static const unsigned ix[] = {0, 2, 1, 3, 4, 5, 6};
    /* A single opaque background and thin stock separators. Avoid clearing
       the LCD, both panels and all fourteen rows on top of each other. */
    fill(0, 0, 1022, 600, PANEL);
    fill(0, 45, 1022, 4, 0);
    fill(509, 49, 4, 491, 0);
    fill(0, 540, 1022, 4, 0);
    RGB(FG);
    ((void (*)(int, int, unsigned, int, int, int))0x4002f0e8)(21, 12, 0x40089ec8, 2, 2, 0);
    lineText(66, 15, FG, T("Voltmeter", "Вольтметр"));
    int stop = S(uint8_t, 0x3c);
    mid(376, 0, 270, 45, HOLD || stop ? WARN : OKAY, HOLD ? "HOLD" : stop ? "STOP" : "RUN", 0);
    lineText(838, 15, INACTIVE, AVG ? "AVG 4" : "FAST");
    if (refOn)
        lineText(934, 15, PICK, "REL");
    for (int k = 0; k < 2; k++) {
        int x = 3 + k * 510;
        fill(x, 49, 506, 3, CH(k));
        lineText(x + 20, 67, CH(k), k ? "CH2" : "CH1");
        mid(x + 300, 55, 190, 37, INACTIVE, S(uint8_t, k ? 0x103 : 0x3f) ? "AC" : "DC", 0);
        for (int j = 0; j < 7; j++) {
            int y = 96 + 62 * j;
            char buf[32];
            fill(x + 14, y, 478, 1, KEY);
            lineText(x + 29, y + 21, INACTIVE, names[j]);
            vformat(k, ix[j], buf);
            mid(x + 165, y, 315, 58, CH(k), buf, 1);
        }
    }
    if (showReset && lastTick() - resetTime >= 700u)
        showReset = 0;
    const char *resetLabel = showReset ? T("Cleared", "Сброшено") : T("Reset MIN/MAX", "Сброс MIN/MAX");
    for (int i = 0; i < 6; i++) {
        const char *label = i == 0   ? T("Window", "Окно")
                            : i == 1 ? "HOLD"
                            : i == 2 ? (AVG ? "AVG 4" : T("Fast", "Быстро"))
                            : i == 3 ? "REL"
                            : i == 4 ? resetLabel
                                     : T("Exit", "Выход");
        key(3 + i * 170, 544, 166, 49, label,
            (i == 1 && HOLD) || (i == 2 && AVG) || (i == 3 && refOn) || (i == 4 && showReset));
    }
}
static int tapped(int x, int y, int l, int t, int w, int h)
{
    return hit(x, y, l, t, w, h) && hit(PX(8), PX(10), l, t, w, h);
}
static int meterTouch(int x, int y, int event)
{
    if (!VMODE)
        return 0;
    if (VMODE == 2) {
        if (event == 2 && y >= 544 && y < 593 && x >= 3 && x < 1019 && (x - 3) % 170 < 166 &&
            hit(PX(8), PX(10), 3 + (x - 3) / 170 * 170, 544, 166, 49)) {
            switch ((x - 3) / 170) {
            case 0:
                meterMode(1);
                break;
            case 1:
                HOLD = !HOLD;
                break;
            case 2:
                AVG = !AVG;
                for (int k = 0; k < 2; k++)
                    VU(k, AVG_COUNT) = 0;
                break;
            case 3:
                if (!refOn) {
                    if (VU(0, READING_STATE) != 1 && VU(1, READING_STATE) != 1)
                        break;
                    for (int k = 0; k < 2; k++)
                        ref[k] = VU(k, READING_STATE) == 1 ? VD(k, 32) : 0;
                }
                refOn = !refOn;
                break;
            case 4:
                resetLimits();
                break;
            case 5:
                meterMode(0);
                break;
            }
        }
        return 1;
    }
    if (event == 1)
        grab = 0;
    if (event == 1 && hit(x, y, xwin, ywin, 288, 163)) {
        grab = 1;
        bx = x - xwin;
        by = y - ywin;
    }
    if (!grab)
        return 0;
    if (event == 2) {
        if (grab == 1 && x != 0 && absval(PX(8) - x) + absval(PX(10) - y) <= 6) {
            if (tapped(x, y, xwin + 240, ywin + 9, 40, 32))
                meterMode(0);
            else if (tapped(x, y, xwin + 8, ywin + 9, 76, 32))
                sel ^= 1;
            else if (tapped(x, y, xwin + 8, ywin + 47, 272, 108))
                meterMode(2);
        }
        grab = 0;
    } else if (TW(13)) {
        /* GT911 keeps the original press in +4/+6 until release.
           Only +0/+2 track the finger (or the USB pointer). */
        int nx = PX(0) - bx, ny = PX(2) - by;
        if (grab == 2 || absval(nx - xwin) + absval(ny - ywin) > 6) {
            grab = 2;
            nx = clamp(nx, 4, 657);
            ny = clamp(ny, 48, 380);
            if (nx != xwin || ny != ywin) {
                xwin = nx;
                ywin = ny;
                dirty();
            }
        }
    }
    return 1;
}
/* Match the original R41 trigger state and step tables, but use the
   actual FNIRSI two-column selector paint and 14px typeface. */
static void triPanel(void)
{
    int mode = TRIG(0);
    fill(164, 49, 332, 502, PANEL);
    lineText(184, 75, FG, T("Edge qualification", "Отбор фронтов"));
    fill(184, 107, 292, 1, KEY);
    for (int i = 0; i < 5; i++) {
        const char *name = i == 0   ? T("Off", "Выкл.")
                           : i == 1 ? T("Gap", "После паузы")
                           : i == 2 ? T("Interval", "Интервал")
                           : i == 3 ? T("Skip edges", "Пропуск фронтов")
                                    : T("Video", "Видео");
        key(184, 124 + 47 * i, 292, 37, name, i == mode);
    }
    if (mode && mode <= 3) {
        char buf[32];
        int n = TRIG(1);
        int unit = TRIG(7);
        const char *s = unit == 0   ? "us"
                        : unit == 1 ? "ns"
                        : unit == 2 ? "ms"
                        : unit == 3 ? "s"
                                    : T("div", "дел");
        if (mode == 3)
            numstr(buf, TRIG(2), 0, 0);
        else {
            int k = numstr(buf, n, unit == 4 ? 2 : 0, 0);
            buf[k++] = ' ';
            append(buf, k, s);
        }
        key(184, 373, 60, 40, "-", 0);
        key(416, 373, 60, 40, "+", 0);
        mid(244, 373, 172, 40, FG, buf, 0);
        if (mode != 3) {
            key(184, 426, 144, 36, T("Time", "Время"), unit != 4);
            key(332, 426, 144, 36, T("Divisions", "Деления"), unit == 4);
        }
    } else if (mode == 4)
        mid(184, 373, 292, 40, FG, "3.5 - 5.8 us", 0);
    if (mode) {
        int found = TRIG(5) != 0;
        mid(184, 481, 292, 40, found ? OKAY : INACTIVE,
            found ? T("Match", "Совпадение") : T("Waiting", "Ожидание"), 0);
    }
}
static void triTouch(int x, int y)
{
    unsigned old = TRIG(0);
    if (hit(x, y, 184, 124, 292, 5 * 47) && (y - 124) % 47 < 37) {
        unsigned mode = (y - 124) / 47;
        if (old == mode || !hit(PX(8), PX(10), 184, 124 + mode * 47, 292, 37))
            return;
        TRIG(0) = mode;
    } else if (old && old <= 3 &&
               tapped(x, y, x > 330 ? 416 : 184, 373, 60, 40)) {
        ((void (*)(unsigned))0x4305b018)(x > 330);
    } else if (old && old < 3 &&
               tapped(x, y, x >= 332 ? 332 : 184, 426, 144, 36)) {
        unsigned div = x >= 332;
        if (div == (TRIG(7) == 4))
            return;
        uint64_t ns = ((uint64_t (*)(unsigned, unsigned))0x4305c28c)(TRIG(1), TRIG(7));
        ((void (*)(uint64_t, unsigned, int))0x4305c0cc)(ns, div, 0);
    } else
        return;
    TRIG(5) = 0;
    TRIG(6) = ~0u;
    S(uint64_t, 0x570) = 0;
}

/* The stock font lacks < and >. Draw the inequality as five short strokes. */
static void timing(int x, int y, unsigned c, const char *s)
{
    char field[9];
    int i = 0;
    if (*s == '<' || *s == '>') {
        for (int j = -4; j <= 4; j++)
            fill(x + (*s == '<' ? absval(j) : 4 - absval(j)), y + 6 + j, 2, 1, c);
        s++;
        x += 8;
    }
    while (i < 8 && s[i] && s[i] != 'F') {
        field[i] = s[i];
        i++;
    }
    field[i] = 0;
    at(x, y, c, field);
}
/* Render the R41 rise/fall readout using the instrument fonts. */
__attribute__((used, noinline)) unsigned indicator(void *buf, unsigned x, unsigned y,
                                                   const char *message)
{
    (void)buf;
    unsigned c = y > 56 ? CH2 : CH1;
    FACE(FONT12);
    GAP(1);
    at(x, y + 1, c, y > 56 ? "2 R" : "1 R");
    timing(x + 31, y + 1, c, message + 4);
    at(x + 104, y + 1, c, "F");
    timing(x + 119, y + 1, c, message + 15);
    return 1;
}
static void saveChoice(int enable)
{
    if (enable == resumeOn && !writeError && !retryLater)
        return;
    Resume v = {0}, check = {0};
    v.magic = 0x34525350;
    v.enabled = enable;
    v.seq = lastSetup.seq + 1;
    captureSetup(&v);
    v.check = setupCRC(&v);
    unsigned slot = v.seq & 1;
    writeError = !(validSetup(&v) && setupDisk(slot, &v, 1) && setupDisk(slot, &check, 0) && validSetup(&check) &&
                   check.check == v.check);
    if (!writeError) {
        lastSetup = v;
        resumeOn = enable;
        resumeReady = haveSetup = wroteThisBoot = 1;
        retryLater = 0;
        lastWrite = lastTick();
    }
}
static void controls(void)
{
    fill(390, 49, 342, 260, PANEL);
    for (int i = 0; i < 2; i++) {
        int y = 49 + i * 100, n = i == 0 ? resumeOn : !rfOff;
        const char *title = i == 0 ? T("Restore last setup", "Последние настройки")
                                   : T("Rise and fall times", "Время фронта и спада");
        lineText(410, y + 21, FG, title);
        key(410, y + 55, 149, 32, T("Off", "Выкл."), !n);
        key(563, y + 55, 149, 32, T("On", "Вкл."), n);
    }
    fill(410, 255, 302, 1, KEY);
    if (writeError || retryLater)
        lineText(410, 274, WARN, T("Save failed", "Ошибка сохранения"));
    else
        lineText(410, 274, INACTIVE,
                 T("GEN at startup: 0 V", "При старте GEN 0 В"));
}
/* Math moves the first Measure hit row up to y=95. Keep the whole
   Voltmeter tile inside the remaining header in both layouts. */
#define METER_TOP (R(uint8_t, 0x4001d314) ? 55 : 59)
static unsigned panelTouch(void)
{
    int x = PX(4), y = PX(6), ev = TW(12);
    if (!scene())
        return 0;
    if (genmenu() && wizardTouch())
        return 1;
    if (root() == 5 && meterTouch(x, y, ev))
        return 1;
    int tap = ev == 2 && absval(PX(8) - x) <= 18 && absval(PX(10) - y) <= 18;
    if (root() == 11 && hit(x, y, 540, METER_TOP, 197, 40)) {
        if (tap && hit(PX(8), PX(10), 540, METER_TOP, 197, 40)) {
            closePanel();
            meterMode(1);
        }
        return 1;
    }
    if (root() == 17 && hit(x, y, 164, 49, 332, 502)) {
        if (tap)
            triTouch(x, y);
        return 1;
    }
    if (root() == 6 && hit(x, y, 390, 49, 342, 260)) {
        if (tap) {
            int left = x >= 563 ? 563 : 410;
            if (tapped(x, y, left, 104, 149, 32))
                saveChoice(x >= 563);
            else if (tapped(x, y, left, 204, 149, 32))
                rfOff = x < 563;
        }
        return 1;
    }
    return 0;
}
static void beforeFrame(void)
{
    if ((page || armed) && (!scene() || !genmenu()))
        leave();
    if (!scene() || page || armed)
        return;
    if (VMODE == 2 && root() != 5)
        meterMode(0);
    /* Full-record autorange forces timebase 32. Roll uses the factory
       statistics at the user's actual timebase instead. */
    if ((VMODE == 2 && !S(uint8_t, 0x28)) || R(unsigned, 0x4305dc94))
        PROC(0x4305d240)();
    else if (TRIG(0))
        PROC(0x4305b5e0)();
}
static void renderFrame(void)
{
    if (!scene())
        return;
    unsigned old = R(unsigned, 0x40095498), face = R(unsigned, 0x42e68c74);
    unsigned layout = R(unsigned, 0x42e68be0), metrics = R(unsigned, 0x42e68be4);
    unsigned ink = R(unsigned, 0x42e68664);
    TW(48) = 0; /* Left origin for all panels, even after centered stock text. */
    R(unsigned, 0x40095498) = 0x41bfbf68;
    if (!loaded && root() == 5) {
        load();
        if (live.source)
            apply();
    }
    unsigned hz = PC->frequency();
    if (hz) {
        char text[24];
        append(text, numstr(text, hz, 0, 0), " Hz");
        fill(267, 49, 472, 39, PANEL);
        lineText(278, 60, PICK, T("PC Bode", "ПК АЧХ"));
        lineText(369, 60, FG, text);
        lineText(522, 60, WARN, T("Touch to stop", "Касание для остановки"));
        goto restore;
    }
    resumePoll(0);
    int id = root();
    if (id == 5 && !page && VMODE != 2) {
        if (!rfOff)
            PROC(0x43062163)();
        if (TRIG(0)) {
            const char *s = TRIG(0) == 1   ? "GAP"
                            : TRIG(0) == 2 ? "TIME"
                            : TRIG(0) == 3 ? "EV"
                                           : "VIDEO";
            lineText(703, 50, TRIG(5) ? OKAY : INACTIVE, s);
        }
    }
    if (id == 6)
        controls();
    if (id == 11)
        key(540, METER_TOP, 197, 40, T("Voltmeter", "Вольтметр"), 0);
    if (id == 17)
        triPanel();
    if (id == 5 && VMODE && !page) {
        getValues();
        if (VMODE == 2)
            fullMeter();
        else
            window();
    }
    genPaint();
    /* The grid, System, Functions through GEN and the right-hand scroll
       strip leave the GEN footer visible. Keep full-screen views untouched. */
    if (!gen_enabled && !page && VMODE != 2 &&
        (id == 5 || id == 6 || (id >= 10 && id <= 19))) {
        fill(670, 575, 130, 25, PANEL);
        lineText(677, 580, INACTIVE, T("0 V", "0 В"));
    }
restore:
    R(unsigned, 0x40095498) = old;
    FACE(face);
    R(unsigned, 0x42e68be0) = layout;
    R(unsigned, 0x42e68be4) = metrics;
    RGB(ink);
}
static unsigned validate(unsigned a, unsigned b, unsigned c)
{
    union {
        unsigned w;
        float f;
    } x = {a}, y = {b}, z = {c};
    int sane = __builtin_isfinite(x.f) && __builtin_isfinite(y.f) && __builtin_isfinite(z.f) &&
               x.f != 0 && y.f != 0 && __builtin_fabsf(x.f) < 1000 && __builtin_fabsf(y.f) < 1000 &&
               __builtin_fabsf(z.f) < 1e7;
    if (sane && verify_stock(x.f, y.f, z.f))
        return 1;
    rejected = 1;
    return 0;
}
static void power(void)
{
    resumePoll(1);
}
static int scopeAvailable(void)
{
    /* The GEN wizard temporarily hides the stock menu during calibration. */
    return scene() && root() == 5 && !TW(31) && !TW(23) && !page && !armed &&
           !VMODE && !R(unsigned, 0x4305dc94) && !S(uint8_t, 0x665);
}
__attribute__((used, section(".api")))
const Interface api = {panelTouch, beforeFrame, renderFrame, corrected, power, validate, scopeAvailable};

void *memset(void *dst, int c, unsigned n)
{
    unsigned char *p = dst;
    while (n--)
        *p++ = c;
    return dst;
}
void *memcpy(void *dst, const void *src, unsigned n)
{
    unsigned char *p = dst;
    const unsigned char *q = src;
    while (n--)
        *p++ = *q++;
    return dst;
}
