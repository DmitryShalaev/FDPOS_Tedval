#include "theme.h"
#define VMODE R(unsigned, 0x430606dc)
#define HOLD R(unsigned, 0x430606f0)
#define AVG R(unsigned, 0x430606f8)
#define VU(k, i) R(uint8_t, 0x43060700 + 128 * (k) + (i))
#define VD(k, i) R(double, 0x43060700 + 128 * (k) + (i))
#define FREQ(k) R(double, 0x43060808 + 8 * (k))
#define TRIG(i) R(unsigned, 0x4305dcc0 + 4 * (i))
#include "generator.inc"
static int rfOff, batOff;
#include "resume.inc"

static int xwin = 647, ywin = 88, sel, grab, bx, by, refOn, writeError;
static double ref[2];
static unsigned lastMeter;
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
        VU(i, 120) = 0;
        VU(i, 121) = 0;
        VU(i, 122) = 0;
    }
    lastMeter = FRAME - 1;
}
static void meterMode(int next)
{
    if (!VMODE) {
        HOLD = AVG = 0;
        refOn = 0;
    }
    VMODE = next;
    grab = 0;
    HOLD = 0;
    invalidateMeter();
    if (!next) {
        refOn = 0;
        AVG = 0;
    }
    dirty();
}
static void getValues(void)
{
    if (HOLD)
        return;
    if (lastMeter == FRAME && !S(uint8_t, 0x28))
        return;
    lastMeter = FRAME;
    for (int k = 0; k < 2; k++) {
        ((void (*)(int))0x4305f871)(k);
    }
    if (VMODE == 1 && S(uint8_t, 0x28))
        ((void (*)(int))0x4305d538)(1);
}
static void vformat(int k, int i, char *buf)
{
    unsigned state = VU(k, 121);
    if (state != 1 || (i == 6 && !(FREQ(k) > 0))) {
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
    mid(x + 84, y + 9, 148, 32, CH(sel), T("Voltmeter", "Вольтметр"), 0);
    key(x + 240, y + 9, 40, 32, "X", 0);
    for (int j = 0; j < 3; j++) {
        int row = y + 47 + 37 * j;
        fill(x + 8, row, 272, 34, 0x111111);
        lineText(x + 17, row + 10, INACTIVE, j == 0 ? "DC" : j == 1 ? "AC RMS" : "F");
        vformat(sel, j == 0 ? 0 : j == 1 ? 2 : 6, buf);
        mid(x + 92, row, 186, 34, CH(sel), buf, 1);
    }
}
static void fullMeter(void)
{
    static const char *names[] = {"DC", "AC RMS", "AC+DC RMS", "Vpp", "DC MIN", "DC MAX", "F"};
    static const unsigned ix[] = {0, 2, 1, 3, 4, 5, 6};
    fill(0, 0, 1022, 600, 0);
    fill(3, 0, 1016, 45, PANEL);
    lineText(21, 15, FG, T("Voltmeter", "Вольтметр"));
    mid(360, 0, 270, 45, HOLD ? WARN : OKAY, HOLD ? "HOLD" : S(uint8_t, 0x3c) ? "STOP" : "RUN", 0);
    lineText(838, 15, INACTIVE, AVG ? "AVG 4" : "FAST");
    if (refOn)
        lineText(934, 15, PICK, "REL");
    for (int k = 0; k < 2; k++) {
        int x = 3 + k * 510;
        fill(x, 49, 506, 488, PANEL);
        fill(x, 49, 506, 3, CH(k));
        lineText(x + 20, 67, CH(k), k ? "CH2" : "CH1");
        mid(x + 300, 55, 190, 37, INACTIVE, S(uint8_t, k ? 0x103 : 0x3f) ? "AC" : "DC", 0);
        for (int j = 0; j < 7; j++) {
            int y = 96 + 62 * j;
            char buf[32];
            fill(x + 14, y, 478, 58, 0x111111);
            lineText(x + 29, y + 21, INACTIVE, names[j]);
            vformat(k, ix[j], buf);
            mid(x + 165, y, 315, 58, CH(k), buf, 1);
        }
    }
    for (int i = 0; i < 6; i++) {
        const char *label = i == 0   ? T("Window", "Окно")
                            : i == 1 ? "HOLD"
                            : i == 2 ? (AVG ? "AVG 4" : T("Fast", "Быстро"))
                            : i == 3 ? "REL"
                            : i == 4 ? T("Reset MIN/MAX", "Сброс MIN/MAX")
                                     : T("Exit", "Выход");
        key(3 + i * 170, 544, 166, 49, label, (i == 1 && HOLD) || (i == 2 && AVG) || (i == 3 && refOn));
    }
}
static int meterTouch(int x, int y, int event)
{
    if (!VMODE)
        return 0;
    if (VMODE == 2) {
        if (event == 2 && y >= 544 && y < 593 && x >= 3 && x < 1019 && (x - 3) % 170 < 166) {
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
                    VU(k, 120) = 0;
                break;
            case 3:
                if (!refOn) {
                    for (int k = 0; k < 2; k++)
                        ref[k] = VU(k, 121) == 1 ? VD(k, 32) : 0;
                }
                refOn = !refOn;
                break;
            case 4:
                for (int k = 0; k < 2; k++) {
                    if (VU(k, 121) == 1) {
                        VD(k, 64) = VD(k, 72) = VD(k, 32);
                    } else
                        VU(k, 122) = 0;
                }
                break;
            case 5:
                meterMode(0);
                break;
            }
        }
        return 1;
    }
    if (event == 1 && hit(x, y, xwin, ywin, 288, 163)) {
        grab = 1;
        bx = x - xwin;
        by = y - ywin;
    }
    if (!grab)
        return 0;
    if (event == 2) {
        if (grab == 1) {
            if (bx >= 240 && by < 44)
                meterMode(0);
            else if (bx < 90 && by < 44)
                sel ^= 1;
            else if (by >= 44)
                meterMode(2);
        }
        grab = 0;
    } else if (TW(13) && (grab == 2 || absval(x - xwin - bx) + absval(y - ywin - by) > 6)) {
        grab = 2;
        xwin = clamp(x - bx, 4, 657);
        ywin = clamp(y - by, 48, 380);
        dirty();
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
    for (unsigned i = 0; i < 5; i++)
        if (hit(x, y, 184, 124 + i * 47, 292, 37))
            TRIG(0) = i;
    if (old && old <= 3) {
        if (hit(x, y, 184, 373, 60, 40) || hit(x, y, 416, 373, 60, 40))
            ((void (*)(unsigned))0x4305b018)(x > 330);
        if (old < 3 && hit(x, y, 184, 426, 292, 36)) {
            unsigned div = x >= 330;
            if (div != (TRIG(7) == 4)) {
                uint64_t ns = ((uint64_t (*)(unsigned, unsigned))0x4305c28c)(TRIG(1), TRIG(7));
                ((void (*)(uint64_t, unsigned, int))0x4305c0cc)(ns, div, 0);
            }
        }
    }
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
/* Called by the two R41 measurement helpers. Draw via the FNIRSI font
   metrics, not the fixed bitmap font used in the donor. */
__attribute__((used, noinline)) unsigned indicator(void *buf, unsigned x, unsigned y,
                                                   const char *message)
{
    (void)buf;
    if (x > 600) {
        if (batOff)
            return 1;
        int p = (message[1] == '1' ? 100 : 0) + (message[2] - '0') * 10 + message[3] - '0';
        if (p < 0 || p > 100)
            return 1;
        lowWarning = message[11] != '+' && p <= (lowWarning ? 13 : 10);
        unsigned c = lowWarning ? ((lastTick() / 500) % 2 ? WARN : FG) : INACTIVE;
        int xx = lowWarning ? 762 : 793, yy = 49;
        fill(xx, yy, 932 - xx, lowWarning ? 27 : 18, 0);
        fill(xx + 2, yy + 4, 19, 10, c);
        fill(xx + 21, yy + 7, 2, 4, c);
        fill(xx + 4, yy + 6, 15, 6, 0);
        int n = (p * 15 + 99) / 100;
        if (n)
            fill(xx + 4, yy + 6, n, 6, c);
        char t[12];
        append(t, numstr(t, p, 0, 0), "%");
        mid(xx + 24, yy, lowWarning ? 68 : 46, lowWarning ? 23 : 18, c, t, lowWarning);
        FACE(FONT12);
        GAP(1);
        at(xx + (lowWarning ? 96 : 72), yy + 3, INACTIVE, message + 6);
    } else {
        unsigned c = y > 56 ? CH2 : CH1;
        FACE(FONT12);
        GAP(1);
        at(x, y + 1, c, y > 56 ? "2 R" : "1 R");
        timing(x + 31, y + 1, c, message + 4);
        at(x + 104, y + 1, c, "F");
        timing(x + 119, y + 1, c, message + 15);
    }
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
    writeError = !(setupDisk(slot, &v, 1) && setupDisk(slot, &check, 0) && validSetup(&check) &&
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
    fill(390, 49, 342, 360, PANEL);
    for (int i = 0; i < 3; i++) {
        int y = 49 + i * 100, n = i == 0 ? resumeOn : i == 1 ? !rfOff : !batOff;
        const char *title = i == 0   ? T("Restore last setup", "Последние настройки")
                            : i == 1 ? T("Rise and fall times", "Время фронта и спада")
                                     : T("Battery on plot", "Заряд на графике");
        lineText(410, y + 21, FG, title);
        key(410, y + 55, 149, 32, T("Off", "Выкл."), !n);
        key(563, y + 55, 149, 32, T("On", "Вкл."), n);
    }
    fill(410, 355, 302, 1, KEY);
    if (writeError || retryLater)
        lineText(410, 374, WARN, T("Save failed", "Ошибка сохранения"));
    else
        lineText(410, 374, INACTIVE,
                 resumeOn ? T("GEN output off at startup", "При старте выход GEN выключен")
                          : T("Use power-on configuration", "Загрузка по конфигурации"));
}
static unsigned panelTouch(void)
{
    int x = PX(4), y = PX(6), ev = TW(12);
    if (!scene())
        return 0;
    if (genmenu() && wizardTouch())
        return 1;
    if (root() == 5 && meterTouch(x, y, ev))
        return 1;
    if (root() == 11 && hit(x, y, 540, 59, 197, 40)) {
        if (ev == 2) {
            closePanel();
            meterMode(1);
        }
        return 1;
    }
    if (root() == 17 && hit(x, y, 164, 49, 332, 502)) {
        if (ev == 2)
            triTouch(x, y);
        return 1;
    }
    if (root() == 6 && hit(x, y, 390, 49, 342, 360)) {
        if (ev == 2)
            for (int i = 0; i < 3; i++) {
                if (hit(x, y, 410, 104 + 100 * i, 302, 32)) {
                    int on = x >= 563;
                    if (!i)
                        saveChoice(on);
                    else if (i == 1)
                        rfOff = !on;
                    else {
                        batOff = !on;
                        lowWarning = 0;
                    }
                }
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
    if (VMODE || R(unsigned, 0x4305dc94))
        PROC(0x4305d240)();
    else if (TRIG(0))
        PROC(0x4305b5e0)();
}
static void renderFrame(void)
{
    if (!scene())
        return;
    unsigned old = R(unsigned, 0x40095498), face = R(unsigned, 0x42e68c74);
    unsigned gap = R(uint16_t, 0x42e68be2), ink = R(unsigned, 0x42e68664);
    R(unsigned, 0x40095498) = 0x41bfbf68;
    if (!loaded && root() == 5) {
        load();
        if (live.source)
            apply();
    }
    resumePoll(0);
    int id = root();
    if (id == 5 && !page && VMODE != 2) {
        if (!rfOff)
            PROC(0x43062163)();
        if (!batOff)
            PROC(0x43061cdd)();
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
        key(540, 59, 197, 40, T("Voltmeter", "Вольтметр"), 0);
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
    R(unsigned, 0x40095498) = old;
    FACE(face);
    GAP(gap);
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
__attribute__((used, section(".api")))
const Interface api = {panelTouch, beforeFrame, renderFrame, corrected, power, validate};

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
