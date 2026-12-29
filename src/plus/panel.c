#include "theme.h"
#include "meter.h"
#include "roll.inc"
#define TRIG(i) R(unsigned, 0x4305dcc0 + 4 * (i))
#include "storage.inc"
#include "generator.inc"
enum { RF_BOTH = 15, RF_20 = 16, RF_MINMAX = 32 };
static unsigned rfOptions = RF_BOTH;
#include "resume.inc"

static int xwin = 662, ywin = 49, sel, grab, bx, by, refOn, writeError, placed;
static int savedX = 662, savedY = 49;
static int winTrim;
static int winHeight(void) { return winTrim ? 154 : 163; }
static double ref[2];
static unsigned lastMeter, resetTime;
static int showReset;
static int lastRoll;
static void meterMode(int next);
static unsigned root(void)
{
    return TW(24);
}
static int scene(void)
{
    return TW(26) == 1 && TW(30) == 5 && !TW(32);
}
#include "monitor.inc"
#include "meter_fast.inc"
#include "meter_alias.inc"
static void invalidateMeter(void)
{
    for (int i = 0; i < 2; i++) {
        VU(i, AVG_COUNT) = 0;
        VU(i, READING_STATE) = 0;
        VU(i, LIMITS_VALID) = 0;
        lowSamples[i] = 0;
        used[i] = sampleId[i] = 0;
    }
    lastRoll = S(uint8_t, 0x28);
}
static void meterMode(int next)
{
    /* A full meter replaces even the narrow seams between native panels.
       Clear its back buffer once before marking all stock windows dirty.
       The LCD keeps showing the previous complete frame during repaint. */
    if (VMODE == 2 && next != 2)
        ((void (*)(unsigned, unsigned, unsigned))0x4003570cu)(0x41bfbf68, 0, 1022 * 600 / 2);
    mixedRate.input = mixedRate.request = 0;
    if (!VMODE || !next) {
        AVG = 0;
        refOn = 0;
        refMask = showTrend = lastReport = 0;
        invalidateMeter();
        /* An interrupted trigger wait can leave old samples in RAM.
           Wait for a fresh frame in Normal/Single and for a complete
           Roll screen. Keep a deliberately stopped trace measurable. */
        lastMeter = FRAME - (!lastRoll &&
            (S(uint8_t, 0x3c) || (!S(uint8_t, 0x27a) && S(uint8_t, 0x38))));
    }
    showReset = 0;
    VMODE = next;
    grab = 0;
    HOLD = 0;
    dirty();
}
static void resetLimits(void)
{
    /* The meter starts a fresh sum when AVG_COUNT is zero and seeds both
       limits from the first complete result when LIMITS_VALID is clear.
       Keep the displayed DC, REL and HOLD intact. Never reuse the old frame. */
    lastMeter = FRAME;
    for (int k = 0; k < 2; k++) {
        VU(k, AVG_COUNT) = 0;
        VU(k, LIMITS_VALID) = 0;
        used[k] = 0;
        VD(k, 64) = VD(k, 72) = 0;
    }
    resetTime = lastTick();
    showReset = 1;
    dirty();
}
static __attribute__((noinline)) unsigned meterPaused(void)
{
    /* A pause or trigger-mode change starts a fresh AVG4. Keep the last
       reading, REL and limits. Single still publishes its final record. */
    static unsigned previousTrigger;
    unsigned hold = HOLD, trigger = S(uint8_t, 0x27a);
    /* A range change or overload can restart just one channel's AVG4.
       Synchronize both partial sums only once both inputs can contribute.
       Never delay the usable input while the other one is off or clipped. */
    if (hold || S(uint8_t, 0x3c) || trigger != previousTrigger ||
        (AVG && !S(uint8_t, 0x28) && VU(0, READING_STATE) <= 1 && VU(1, READING_STATE) <= 1 &&
         VU(0, AVG_COUNT) != VU(1, AVG_COUNT)))
        VU(0, AVG_COUNT) = VU(1, AVG_COUNT) = 0;
    previousTrigger = trigger;
    return hold;
}
static int meterProbe(void);
static void getValues(void)
{
    if (meterPaused())
        return;
    if (lastRoll != S(uint8_t, 0x28)) {
        invalidateMeter();
        if (lastRoll)
            lastMeter = FRAME;
    }
    /* Opening a meter in STOP may remeasure a complete held bank.
       A cancelled DPO prefix is not that bank. Roll and gallery have
       independent sources. Keep any prior complete reading intact. */
    if (lastMeter == FRAME || (!lastRoll && partialDpo && !S(uint8_t, 0x665)))
        return;
    lastMeter = FRAME;
    if (lastRoll)
        rollValues();
    else if (meterProbe())
        return;
    else
        for (int k = 0; k < 2; k++)
            meterFast(k);
    rememberMeter();
    checkMixedRate(0);
}
static int relative(int k)
{
    return refOn && (refMask & (1u << k));
}
static METER void formatValue(double value, int frequency, char *buf)
{
    if (!(value >= -1e9 && value <= 1e9)) {
        append(buf, 0, "--");
        return;
    }
    double mag = __builtin_fabs(value);
    const char *unit = " V";
    int dp = 3;
    if (frequency) {
        if (mag >= 1000000) {
            value *= 1e-6;
            unit = " MHz";
        } else if (mag >= 1000) {
            value *= .001;
            unit = " kHz";
        } else
            unit = " Hz";
    } else if (mag >= 0.000005 && mag < 0.999995) {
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
static METER void vformat(int k, int i, char *buf)
{
    unsigned state = VU(k, READING_STATE);
    if (state == 1 && i == 6 && lowSamples[k]) {
        append(buf, 0, T("Low samples", "Мало точек"));
        return;
    }
    if (state != 1 || (i == 6 && !(FREQ(k) > 0)) || ((i == 4 || i == 5) && !VU(k, LIMITS_VALID))) {
        append(buf, 0, state == 2 ? T("OFF", "Выкл.") : state == 4 ? "OL" : "--");
        return;
    }
    double value = i == 6 ? FREQ(k) : VD(k, 32 + 8 * i);
    if (relative(k) && (!i || i == 4 || i == 5))
        value -= ref[k];
    formatValue(value, i == 6, buf);
}
static void window(void)
{
    int x = xwin, y = ywin, w = 288-winTrim, channel = 76-winTrim/2;
    char buf[32];
    fill(x, y, w, winHeight(), PANEL);
    fill(x, y, w, 3, CH(sel));
    key(x + 8, y + 9, channel, 32, sel ? "CH2" : "CH1", 0);
    /* REL and AVG survive a switch from the full meter to the window. */
    const char *title = AVG ? T("Voltmeter AVG 4", "Вольтметр AVG 4") : T("Voltmeter", "Вольтметр");
    mid(x + 8 + channel, y + 9, w-channel-64, 32, CH(sel), title, 0);
    key(x + w-48, y + 9, 40, 32, "X", 0);
    for (int j = 0; j < 3; j++) {
        int row = y + 47 + (winTrim ? 34 : 37) * j;
        fill(x + 8, row, w-16, 1, KEY);
        const char *label = j == 0 ? (relative(sel) ? "DC REL" : "DC") : j == 1 ? "AC RMS" : "F";
        lineText(x + 17, row + 10, INACTIVE, label);
        vformat(sel, j == 0 ? 0 : j == 1 ? 2 : 6, buf);
        mid(x + 92, row, w-102, 34, CH(sel), buf, 1);
    }
}
static MONITOR void trend(int k, int x)
{
    char buf[32];
    int l = x + 24, n = used[k];
    lineText(l, 104, INACTIVE, relative(k) ? "DC REL" : "DC");
    vformat(k, 0, buf);
    mid(x + 170, 94, 310, 38, CH(k), buf, 1);
    fill(l, 148, 458, 260, 0);
    for (int j = 1; j < 5; j++)
        fill(l, 148 + j * 52, 458, 1, PANEL);
    for (int j = 1; j < 8; j++)
        fill(l + 57 * j, 148, 1, 260, PANEL);
    lineText(l, 423, INACTIVE, T("Readings", "Отсчёты"));
    append(buf, numstr(buf, n, 0, 0), " / 128");
    mid(x + 106, 412, 134, 36, FG, buf, 0);
    if (!n)
        return;
    TrendStats s;
    unsigned elapsed = trendStats(k, &s);
    double bottom = s.low, top = s.high;
    lineText(x + 258, 423, INACTIVE, T("Span", "Интервал"));
    if (elapsed < 1000)
        append(buf, numstr(buf, elapsed, 0, 0), T(" ms", " мс"));
    else
        append(buf, numstr(buf, elapsed / 10 + (elapsed % 10 >= 5), 2, 0), T(" s", " с"));
    mid(x + 338, 412, 147, 36, FG, buf, 0);
    const double *d = HISTORY[k].dc;
    double bias = relative(k) ? ref[k] : 0;
    int prev = 0;
    for (int j = 0; j < n; j++) {
        double v = d[(head[k] - n + j) & 127];
        int y = top > bottom ? 402 - (int)((v - bottom) * 248 / (top - bottom) + .5) : 278;
        if (!j) prev = y;
        int px = l + (128 - n + j) * 456 / 128;
        fill(px, y < prev ? y : prev, 1, absval(y - prev) + 2, CH(k));
        fill(px, y, 4, 2, CH(k));
        prev = y;
    }
    for (int j = 0; j < 2; j++) {
        int y = 451 + 39 * j;
        lineText(l, y + 9, INACTIVE, j ? "DC MAX" : "DC MIN");
        formatValue((j ? top : bottom) - bias, 0, buf);
        mid(x + 88, y, 164, 32, CH(k), buf, 1);
        lineText(x + 258, y + 9, INACTIVE, j ? T("Std dev", "СКО") : T("Mean", "Среднее"));
        formatValue(j ? s.sigma : s.mean - bias, 0, buf);
        mid(x + 330, y, 161, 32, CH(k), buf, 1);
    }
}
static METER void fullMeter(void)
{
    static const char *names[] = {"DC", "AC RMS", "AC+DC RMS", "Vpp", "DC MIN", "DC MAX", "F"};
    static const unsigned ix[] = {0, 2, 1, 3, 4, 5, 6};
    /* Draw the key strip and the wide separators directly into their
       final rectangles, without first filling the covered pixels. */
    fill(0, 0, 1022, 45, PANEL);
    fill(0, 45, 1022, 4, 0);
    fill(0, 49, 1022, 491, PANEL);
    fill(509, 49, 4, 491, 0);
    fill(0, 540, 1022, 4, 0);
    fill(0, 544, 3, 49, PANEL);
    fill(1019, 544, 3, 49, PANEL);
    fill(0, 593, 1022, 7, PANEL);
    RGB(FG);
    ((void (*)(int, int, unsigned, int, int, int))0x4002f0e8)(21, 12, 0x40089ec8, 2, 2, 0);
    lineText(66, 15, FG, T("Voltmeter", "Вольтметр"));
    int stop = S(uint8_t, 0x3c);
    key(200, 6, 154, 33, showTrend ? T("Readings", "Показания") : T("DC trend", "График DC"), showTrend);
    mid(360, 0, 103, 45, HOLD || stop ? WARN : OKAY, HOLD ? "HOLD" : stop ? "STOP" : "RUN", 0);
    char delta[32] = "--";
    if (VU(0, READING_STATE) == 1 && VU(1, READING_STATE) == 1 && sampleId[0] == sampleId[1] &&
        (!refOn || refMask == 3))
        formatValue((VD(0, 32) - VD(1, 32)) - (refOn ? ref[0] - ref[1] : 0), 0, delta);
    lineText(469, 15, INACTIVE, "DC CH1-CH2");
    mid(580, 0, 187, 45, FG, delta, 0);
    lineText(801, 15, INACTIVE, AVG ? "AVG 4" : T("Fast", "Быстро"));
    if (refOn)
        lineText(934, 15, PICK, "REL");
    for (int k = 0; k < 2; k++) {
        int x = 3 + k * 510;
        fill(x, 49, 506, 3, CH(k));
        lineText(x + 20, 67, CH(k), k ? "CH2" : "CH1");
        mid(x + 300, 55, 190, 37, INACTIVE, S(uint8_t, k ? 0x103 : 0x3f) ? "AC" : "DC", 0);
        if (showTrend) {
            trend(k, x);
            continue;
        }
        for (int j = 0; j < 7; j++) {
            int y = 96 + 62 * j;
            char buf[32];
            fill(x + 14, y, 478, 1, KEY);
            lineText(x + 29, y + 21, INACTIVE, !j && relative(k) ? "DC REL" : names[j]);
            vformat(k, ix[j], buf);
            mid(x + 165, y, 315, 58, CH(k), buf, 1);
        }
    }
    if (showReset && lastTick() - resetTime >= 700u)
        showReset = 0;
    const char *resetLabel = showReset ? T("Cleared", "Сброшено") : T("Reset MIN/MAX", "Сброс MIN/MAX");
    for (int i = 0; i < 6; i++) {
        if (i)
            fill(i * 170 - 1, 544, 4, 49, PANEL);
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
#define WINDOW_SLOP 16
static int meterTouch(int x, int y, int event)
{
    if (!VMODE)
        return 0;
    if (VMODE == 2) {
        if (event == 2 && tapped(x, y, 200, 6, 154, 33))
            showTrend ^= 1;
        /* Make the bottom bezel a continuation of the keys. A finger
           lifting near the edge can move up slightly. Never slide into
           another command or accept a press started over a reading. */
        if (event == 2 && y >= 540 && y < 600 && x >= 3 && x < 1019 && (x - 3) % 170 < 166 &&
            hit(PX(8), PX(10), 3 + (x - 3) / 170 * 170, 532, 166, 68)) {
            switch ((x - 3) / 170) {
            case 0:
                meterMode(1);
                break;
            case 1:
                HOLD = !HOLD;
                break;
            case 2:
                AVG = !AVG;
                for (int k = 0; k < 2; k++) {
                    VU(k, AVG_COUNT) = 0;
                    used[k] = 0;
                }
                break;
            case 3:
                if (!refOn) {
                    if (VU(0, READING_STATE) != 1 && VU(1, READING_STATE) != 1)
                        break;
                    refMask = 0;
                    for (int k = 0; k < 2; k++) {
                        if (VU(k, READING_STATE) == 1)
                            refMask |= 1u << k;
                        ref[k] = VU(k, READING_STATE) == 1 ? VD(k, 32) : 0;
                    }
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
    /* A short tap can reach the foreground with both coordinates
       already latched. Keep it out of the scope controls underneath. */
    if ((event == 1 || (event == 2 && !grab)) && hit(x, y, xwin, ywin, 288-winTrim, winHeight())) {
        grab = 1;
        bx = x - xwin;
        by = y - ywin;
    }
    if (!grab)
        return 0;
    if (event == 2) {
        if (grab == 1 && absval(PX(8) - x) <= WINDOW_SLOP && absval(PX(10) - y) <= WINDOW_SLOP) {
            if (tapped(x, y, xwin + 240-winTrim, ywin + 4, 40, 43))
                meterMode(0);
            else if (tapped(x, y, xwin + 8, ywin + 4, 76-winTrim/2, 43))
                sel ^= 1;
            else if (tapped(x, y, xwin + 8, ywin + 47, 272-winTrim, 108))
                meterMode(2);
        }
        grab = 0;
    } else if (TW(13)) {
        /* GT911 keeps the original press in +4/+6 until release.
           Only +0/+2 track the finger (or the USB pointer). */
        int nx = PX(0) - bx, ny = PX(2) - by;
        if (grab == 2 || absval(nx - xwin) > WINDOW_SLOP || absval(ny - ywin) > WINDOW_SLOP) {
            grab = 2;
            nx = clamp(nx, 1, 662+winTrim);
            ny = clamp(ny, 49, 550-winHeight());
            if (nx != xwin || ny != ywin) {
                placed = 1;
                xwin = savedX = nx;
                ywin = savedY = ny;
                dirty();
            }
        }
    }
    return 1;
}
#include "trigger.inc"
#include "center.inc"
static AUX void triPanel(void)
{
    int mode = TRIG(0);
    fill(164, 49, 332, 502, PANEL);
    const char *title = T("Edge qualification", "Отбор фронтов");
    if (mode == T_SHORT || mode == T_LONG)
        title = S(uint8_t, 0x27b) == 1 ? T("Negative pulse", "Отрицательный импульс")
                                       : T("Positive pulse", "Положительный импульс");
    mid(184, 64, 292, 37, FG, title, 0);
    fill(184, 107, 292, 1, KEY);
    for (int i = 0; i < 4; i++) {
        const char *name = i == 0   ? T("Off", "Выкл.")
                           : i == 1 ? T("Gap", "После паузы")
                           : i == 2 ? T("Interval", "Интервал")
                                    : T("Skip edges", "Пропуск фронтов");
        key(184, 124 + 47 * i, 292, 37, name, i == mode);
    }
    key(184, 312, 94, 37, T("Video", "Видео"), mode == T_VIDEO);
    key(283, 312, 94, 37, T("Shorter", "Короче"), mode == T_SHORT);
    key(382, 312, 94, 37, T("Longer", "Длиннее"), mode == T_LONG);
    if (mode && mode != T_VIDEO) {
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
    } else if (mode == T_VIDEO)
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
        if (mode == T_VIDEO) {
            unsigned col = (unsigned)(x-184)/99;
            if (!tapped(x, y, 184 + 99*col, 312, 94, 37))
                return;
            mode += col;
        } else if (!hit(PX(8), PX(10), 184, 124 + mode * 47, 292, 37))
            return;
        if (old == mode)
            return;
        TRIG(0) = mode;
    } else if (old && old != T_VIDEO &&
               tapped(x, y, x > 330 ? 416 : 184, 373, 60, 40)) {
        triStep(x > 330);
    } else if (old && old != T_SKIP && old != T_VIDEO &&
               tapped(x, y, x >= 332 ? 332 : 184, 426, 144, 36)) {
        unsigned div = x >= 332;
        if (div == (TRIG(7) == 4))
            return;
        triChoose(div, 0);
    } else
        return;
    TRIG(5) = 0;
    TRIG(6) = ~0u;
    S(uint64_t, 0x570) = 0;
}

/* Each painted readout owns its visible rectangle. Cache the exact extent
   of this frame, including short warnings and expanded STOP previews. */
enum { NO_PRESS, GRID_PRESS, RF_CARD, RF_DETAIL, EVENT_CARD, EVENT_DETAIL,
       MODULE_CARD, COMPARE_CARD, TRIG_CARD };
typedef struct { uint16_t x, y, w, h; } Readout;
static Readout cards[TRIG_CARD-RF_CARD+1];
static uint16_t cardMask;
static unsigned char cardOwner;
static Readout *cardBox(unsigned id)
{
    return cards+(id-RF_CARD);
}
#include "dock.inc"
#include "tag_pair.inc"
static AUX unsigned cardAt(int x, int y)
{
    for (unsigned id = TRIG_CARD; id >= RF_CARD; --id) {
        const Readout *r = cardBox(id);
        if ((cardMask & (1u<<id)) && hit(x,y,r->x,r->y,r->w,r->h))
            return id;
    }
    return GRID_PRESS;
}
#include "rise_fall.inc"
static void saveChoice(int enable)
{
    if (enable == resumeOn && !writeError && !retryLater && !setupBlocked)
        return;
    Resume v = {0};
    v.magic = 0x34525350;
    v.enabled = enable;
    v.seq = lastSetup.seq + 1;
    captureSetup(&v);
    v.check = setupCRC(&v);
    writeError = !storeSetup(&v);
}
static OPTIONS void autoOffKeys(void)
{
    if (S(uint8_t, 0x7ac) == 3) {
        static const char *names[] = {"Выкл.", "15 мин", "30 мин", "45 мин", "1 час"};
        for (int i = 0; i < 5; i++)
            key(21 + 69 * i, 309, 65, 30, names[i], S(unsigned, 0x658) == 15u * i);
    }
}
#include "module_ui.inc"
#include "compare.inc"
/* Paint in stable reading order. Place a comparison header before
   the stopped detail so that a wide Math label never pushes the
   comparison down into the meter's reserved middle. */
static FIT void dockPaint(void)
{
    dockStart();
    pairPaint();
    if (TRIG(0)) {
        const char *s = TRIG(0) == 1   ? "GAP"
                        : TRIG(0) == 2 ? "TIME"
                        : TRIG(0) == 3 ? "EV"
                        : TRIG(0) == T_SHORT ? "SHORT"
                        : TRIG(0) == T_LONG ? "LONG"
                                       : "VIDEO";
        const Readout *box = readout(60,20,TRIG_CARD);
        mid(box->x, box->y, 60, 20, TRIG(5) ? OKAY : INACTIVE, s, 0);
    }
    if (EXT_ACTIVE & 3) modulePaint();
    int showCompare = (EXT_ACTIVE & 4) && gridAvailable();
    if (showCompare && DOCK->left == CURSOR_END) comparePaint();
    rfPaint();
    if (showCompare && DOCK->left == GRID_L) comparePaint();
    if (rfBoxes && rfFocus) rfDetail(rfFocus-1);
}

/* Let the compact meter follow the other readouts until the first
   manual drag. Leave the measurement strip, cursor values, bank plot
   and comparison unobscured. Never move a target under a finger. */
static AUX void meterWindow(void)
{
    if (!grab) {
        Readout win = {0,0,288,163};
        if (!(placed && dockFit(&win,savedX,savedY,SAVED)) &&
            !dockFit(&win,GRID_R-win.w,GRID_T,FREE)) {
            /* The left and right details stop at x396 and x650. Their
               free middle also fits below all flags, above six rows. */
            win = (Readout){410,242,240,154};
            dockFit(&win,GRID_R-win.w,GRID_T,FREE);
        }
        winTrim = 288-win.w;
        xwin = win.x;
        ywin = win.y;
    }
    window();
}
static AUX void measureToolsTouch(int x, int y)
{
    if (tapped(x, y, ML, VM_Y, MK, KEY_H)) {
        closePanel();
        meterMode(!VMODE);
    } else if (tapped(x, y, ML, CMP_Y, MK, KEY_H)) {
        closePanel();
        EXT_ACTIVE ^= 4;
        compare.status = 0;
    } else if (y < CMP_Y) {
        unsigned right = x >= ML+90;
        int left = ML+90*right;
        unsigned bit = tapped(x, y, left, RF_Y, MOD_W, KEY_H) ? RF_20 :
                       tapped(x, y, left, LEVEL_Y, MOD_W, KEY_H) ? RF_MINMAX : 0;
        rfOptions = (rfOptions & ~bit) | right*bit;
    } else if (tapped(x, y, ML, FILE_Y, MK, KEY_H)) {
        listModules(0);
        dirty();
    } else if (MOD->status == MOD_READY) {
        if (tapped(x, y, ML, MOD_Y, MOD_W, KEY_H))
            MOD->visible ^= 1;
        else if (tapped(x, y, ML+90, MOD_Y, MOD_W, KEY_H))
            clearModule();
    }
}

static __attribute__((noinline)) void setupHint(void)
{
    if (setupBlocked)
        lineText(410, 156, WARN, T("Settings blocked. Restart scope.",
                                  "Сбой настроек. Перезапустите прибор"));
    else if (writeError || retryLater)
        lineText(410, 156, WARN, T("Save failed", "Ошибка сохранения"));
    else
        lineText(410, 156, INACTIVE, T("GEN at startup 0 V", "При старте GEN 0 В"));
}
static OPTIONS void controls(void)
{
    autoOffKeys();
    fill(390, 49, 342, SYSTEM_HEIGHT, PANEL);
    lineText(410, 70, FG, T("Restore last setup", "Последние настройки"));
    key(410, 104, 149, 36, T("Off", "Выкл."), !resumeOn);
    key(563, 104, 149, 36, T("On", "Вкл."), resumeOn);
    setupHint();
    moduleStartupState();
}
#include "transitions.inc"
/* The next acquisition is allowed to wait indefinitely in Normal and
   Single. The grid and its measurements still describe the last record.
   Paint only the Run label on the displayed buffer so the next normal
   presentation restores the stock status without dirtying the scene. */
static MONITOR void paintWaiting(void)
{
    if (lcdMeter != VMODE || (VMODE == 2 && HOLD))
        return;
    PaintState paint;
    unsigned saved = TW(48);
    startPaint(&paint, FRONT);
    const char *wait = T("Waiting", "Ожидание");
    FACE(FONT14);
    GAP(1);
    unsigned w = width(wait);
    if (w && w <= 78) {
        if (lcdMeter == 2) {
            /* The full meter owns the footer. Its status slot is in the
               top bar, between the trend button and the delta reading. */
            fill(360, 8, 103, 29, PANEL);
            lineText(411 - w / 2, 15, 0xff8833, wait);
        } else {
            fill(445, 556, 85, 19, PANEL);
            lineText(525 - w, 558, 0xff8833, wait);
        }
    }
    endPaint(&paint);
    TW(48) = saved;
    PROC(0x4003e6f4)();
    publishMeter(1);
}
/* Latch ownership at the press. New records can add, resize or hide a
   card without transferring a held drag between the grid and readouts. */
static AUX int cardTouch(int x, int y, int event, int tap)
{
    if (!event) {
        if (cardOwner <= GRID_PRESS) return 0;
        if (TW(13) && (absval(PX(0)-x) > 18 || absval(PX(2)-y) > 18))
            cardOwner = 255; /* Keep ownership but cancel the tap. */
        return 1;
    }
    unsigned id = cardOwner ? cardOwner : cardAt(x,y);
    cardOwner = event == 2 ? NO_PRESS : id;
    if (id == GRID_PRESS) return 0;
    if (tap && cardAt(x,y) == id && cardAt(PX(8),PX(10)) == id) {
        if (id == EVENT_CARD || id == EVENT_DETAIL)
            eventTouch(id,x);
        if (id == RF_CARD || id == RF_DETAIL)
            rfTouch(x,y,1);
    }
    return 1;
}
static unsigned panelTouch(void)
{
    int x = PX(4), y = PX(6), ev = TW(12);
    monitorPoll();
    if (!scene())
        return 0;
    if (genmenu() && wizardTouch())
        return 1;
    int tap = ev == 2 && absval(PX(8) - x) <= 18 && absval(PX(10) - y) <= 18;
    if (root() == 5) {
        if (ev == 1) cardOwner = NO_PRESS;
        if (!cardOwner && meterTouch(x, y, ev))
            return 1;
        if (cardTouch(x,y,ev,tap)) return 1;
        return ev == 1 && pairPress(x,y);
    }
    if (root() == 11 && catalog.open) {
        /* Returning to Enable after sliding off the button is not a tap.
           Do not replace the current program or disarm a pending ACQ. */
        if (ev == 1) catalogDrag = 0;
        if (!ev && TW(13) && (absval(PX(0)-x) > 18 || absval(PX(2)-y) > 18))
            catalogDrag = 1;
        if (tap && !catalogDrag) {
            catalogTouch(x, y);
            if (root() == 11) dirty();
        }
        return 1;
    }
    if (root() == 11 && rfKeys(x, y, 0, tap))
        return 1;
    if (root() == 11 && hit(x, y, MX, MY, MW, MH)) {
        if (tap)
            measureToolsTouch(x, y);
        return 1;
    }
    if (root() == 16 && hit(x, y, BX, BY, BW, BH)) {
        if (tap)
            touchEvents(x, y);
        return 1;
    }
    if (root() == 17 && hit(x, y, 164, 49, 332, 502)) {
        if (tap)
            triTouch(x, y);
        return 1;
    }
    if (root() == 6 && hit(x, y, 390, 49, 342, SYSTEM_HEIGHT)) {
        if (tap) {
            int left = x >= 563 ? 563 : 410;
            if (tapped(x, y, left, 104, 149, 36))
                saveChoice(x >= 563);
        }
        return 1;
    }
    return 0;
}
#include "meter_timing.inc"
static int beforeFrame(void)
{
    /* STOP and Roll can bypass armDpo. A previous 50% tap must not
       apply later, after returning to the former channel or mode. */
    if (midSource && midSource != midChannel(&S(uint8_t, 0)))
        midSource = 0;
    if (PC->frequency()) {
        static unsigned lastGrid;
        if (lastTick() - lastGrid < 200 && !S(uint8_t, 0x28))
            return 1;
        lastGrid = lastTick();
        return 0;
    }
    if ((page || armed) && (!scene() || !genmenu()))
        leave();
    if (!scene() || page || armed)
        return 0;
    if (VMODE == 2 && root() != 5)
        meterMode(0);
    /* Full-record autorange forces timebase 32. Roll uses the factory
       statistics at the user's actual timebase instead. */
    if ((VMODE == 2 && !S(uint8_t, 0x28)) || R(unsigned, 0x4305dc94)) {
        unsigned tb = S(uint8_t, 0x588);
        PROC(0x4305d240)();
        adjustMeterTime();
        checkMixedRate(1);
        /* R41 restores the timebase index only. The stock footer (panel
           3) reads time/div and ADC rate before panel 5 refreshes them.
           Recompute the stock timing fields once on return to the grid. */
        if (VMODE != 2 && S(uint8_t, 0x588) != tb)
            PROC(0x4003a984)();
    }
    if (VMODE != 2 && TRIG(0))
        triPreview();
    return VMODE == 2 && !S(uint8_t, 0x28);
}
static void genFooter(void)
{
    if (OSC->failed[0] || OSC->failed[1] || JOBS->invalid) {
        fill(670, 575, 130, 25, PANEL);
        lineText(677, 580, WARN, OSC->failed[0] ? "CLK0 !" : OSC->failed[1] ? "CLK1 !" : "FPGA !");
    } else if (!gen_enabled) {
        fill(670, 575, 130, 25, PANEL);
        lineText(677, 580, INACTIVE, T("0 V", "0 В"));
    }
}
static void renderFrame(unsigned caller)
{
    PaintState paint;
    /* Native AutoSet draws the footer and prompt itself. Refresh only
       the idle GEN label. Measurement and menu state must stay intact. */
    if (caller == 0x4004c9dcu || caller == 0x4004ce20u) {
        startPaint(&paint, SCENE);
        genFooter();
        goto restore;
    }
    lcdMeter = scene() && root() == 5 && !page ? VMODE : 3;
    if (catalog.open && (!scene() || root() != 11))
        closeCatalog();
    if (!scene()) {
        publishMeter(0);
        /* The native submenus keep System on the left. Restrict this
           path to its visible labels, without enabling main-menu actions. */
        if (TW(26) == 1 && TW(30) == 5 && TW(31) == 6 &&
            ((root() >= 7 && root() <= 9) || (root() >= 29 && root() <= 31))) {
            startPaint(&paint, SCENE);
            autoOffKeys();
            genFooter();
            endPaint(&paint);
        }
        return;
    }
    startPaint(&paint, SCENE);
    if (!loaded && root() == 5) {
        load();
        if (live.source)
            apply();
    }
    cardMask = 0;
    unsigned hz = PC->frequency();
    if (hz) {
        publishMeter(0);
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
        dockPaint();
    }
    menuKeys(id);
    if (id == 5 && VMODE && !page) {
        getValues();
        if (VMODE == 2)
            fullMeter();
        else
            meterWindow();
    }
    publishMeter(id == 5 && !page);
    genPaint();
    /* The grid, System, Functions through GEN and the right-hand scroll
         strip leave the GEN footer visible. The Math style list covers it. */
    if (VMODE != 2 &&
        !(id == 10 && R(uint8_t, 0x4001d315) == 2) &&
        (id == 5 || id == 6 || (id >= 10 && id <= 19)))
        genFooter();
restore:
    endPaint(&paint);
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
static int gridAvailable(void)
{
    /* The overlay shares the active Y-T capture. The full-screen meter
       and the GEN wizard temporarily own the acquisition settings. */
    return scene() && root() == 5 && !TW(31) && !TW(23) && !page && !armed &&
           VMODE < 2 && !R(unsigned, 0x4305dc94) && !S(uint8_t, 0x665);
}
static int scopeAvailable(void)
{
    /* Remote acquisitions still require the bare grid. */
    return !VMODE && gridAvailable();
}
__attribute__((used, section(".api")))
const Interface api = {panelTouch, beforeFrame, renderFrame, corrected, power, validate, scopeAvailable,
                       monitorRequest, lostMonitor, menuOpen, segments, extensionStartup, extensionFrame};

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
