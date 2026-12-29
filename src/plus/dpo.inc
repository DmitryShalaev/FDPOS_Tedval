/* Auto trigger may finish by timeout. On the fast timebases FNIRSI
   superimposes up to 24 separate captures. Never blend a forced capture
   into a triggered ensemble or average its rails into the measurement.
   With no trigger at all, retain the normal free-running display. */
typedef struct {
    uint32_t magic, sequence, tick, requested, captured, triggered, displayed, window_us;
} DpoRecord;
_Static_assert(sizeof(DpoRecord) == 32, "DPA9 wire format");
static DpoRecord reportDpo[2] __attribute__((section(".monitor_data")));
static volatile unsigned postedDpo;
static volatile unsigned partialDpo __attribute__((section(".aux_data")));
static unsigned sequenceDpo, requestedDpo, capturedDpo, syncedDpo, windowDpo;
static unsigned restoreDeadline;
static unsigned freeRun, measurementSource, measuredMode;
static unsigned armedAt, showWaiting;
static unsigned midSource;
/* The next acquisition starts before present(). An EP0 request can
   change VMODE while the physical LCD still contains the other layout. */
static unsigned lcdMeter;
static void paintWaiting(void);
static void observeBank(void);
static void firstBank(void);
static void acceptBank(unsigned index);
static OPTIONS void checkLayout(unsigned arming);

static __attribute__((noinline, section(".sync_code"))) unsigned dpoWindow(unsigned count)
{
    /* Expose the programmed duration including the physical record. */
    unsigned bank = (unsigned)(S(uint64_t, 0x528) >> 5);
    return (unsigned)(count * 31250000.0 / bank + 0.5);
}

static OPTIONS unsigned armDpo(unsigned count)
{
    pwmCompleted = 0;
    armedAt = lastTick();
    /* Keep a frozen record untouched. The first new Y-T capture after
       STOP or leaving another screen must start its own average. */
    if (S(uint8_t, 0x3c) || (lcdMeter > 1 && gridAvailable()))
        measuredMode = ~0u;
    showWaiting = !!S(uint8_t, 0x27a) && !S(uint8_t, 0x3c) && !S(uint8_t, 0x28);
    if (showWaiting)
        checkLayout(1);
    requestedDpo = capturedDpo = syncedDpo = 0;
    unsigned blocks = S(uint16_t, 0x550), span = S(unsigned, 0x2b0);
    uint64_t rate = S(uint64_t, 0x528); /* sample clock of one bank, mHz */
    unsigned tb = S(uint8_t, 0x588);
    if (tb < 12 || tb > 29 || blocks < 2 || blocks > 24 ||
        !span || span > 201000 / blocks || rate < 1000 || rate >= (1ull << 37) ||
        S(unsigned, 0x34) || !S(uint8_t, 0x274) || !S(uint8_t, 0x275) ||
        S(uint8_t, 0x27a) || S(uint8_t, 0x28) || S(uint8_t, 0x3c) ||
        S(uint8_t, 0x54f) || S(uint8_t, 0x652) || !gridAvailable() || PC->frequency()) {
        midSource = freeRun = measurementSource = 0;
        return count;
    }
    requestedDpo = blocks;
    /* Normally the entire sweep gets 10 ms, or 417 us per segment at
       24 segments. Allow a full 1 kHz cycle and rearm margin. Go back
       to the short deadline when the preceding sweep never triggered.
       No changes to the sampling clock, depth, timebase or pretrigger. */
    unsigned floor = (unsigned)(rate >> 8) / 3125; /* rate / 800000 */
    if (!freeRun && count < floor)
        S(uint64_t, 0x30) = count = floor;
    windowDpo = dpoWindow(count);
    return count;
}

static METER void startGroup(void)
{
    resetPwm();
    S(uint16_t, 0x86a) = S(uint16_t, 0x86c) = 0;
    S(uint16_t, 0x86e) = S(uint16_t, 0x870) = 1;
    S(uint8_t, 0x872) = S(uint8_t, 0x873) = 0;
    ((void (*)(unsigned, unsigned, unsigned))0x4003570cu)(0x405458d0u, 0, 48);
}

/* The measurement accumulator can span refreshes. Do not mix the last
   partial DC group with the first triggered record, or vice versa. */
static METER void changeSource(unsigned source)
{
    if (measurementSource && source != measurementSource)
        startGroup();
    measurementSource = source;
}

static METER void finalTriggerWindow(void)
{
    /* A 50 Hz input can miss every arm interval, even if the total
       acquisition lasts more than 20 ms. Give only the last segment
       one continuous 25 ms search. A disconnected input falls back to
       the stock deadline from the next frame, without hiding DC data. */
    unsigned ticks = (unsigned)(S(uint64_t, 0x528) >> 6) / 625; /* rate / 40000 */
    /* A bank consumes both pretrigger and posttrigger time. At 500 us/div
       a nominal 25 ms total would leave just under a 50 Hz period. */
    ticks += S(uint16_t, 0x2bc);
    unsigned previous = S(unsigned, 0x30);
    if (previous >= 2 && ticks > previous) {
        restoreDeadline = previous;
        /* 0x400637f8 reconstructs the FIFO pointer from +30 on timeout.
           Keep the software copy in step with FPGA register 0x0e. */
        S(unsigned, 0x30) = ticks;
        ((void (*)(unsigned))0x4003f948u)(ticks);
        windowDpo = dpoWindow(ticks);
    }
}

/* A channel toggle can change the ADC rate and number of words in each
   history record. The stock Normal loop reads +586 before acquiring the
   new record. Drop its old history count on arm, the sums on commit. */
static OPTIONS void checkLayout(unsigned arming)
{
    unsigned mode = S(uint8_t, 0x27a);
    unsigned layout = mode | (!!S(uint8_t, 0x3e) << 2) | (!!S(uint8_t, 0x102) << 3) |
                      (S(unsigned, 0x2b0) << 4);
    if (mode > 2 || (mode != 1 && layout == measuredMode) || S(uint8_t, 0x28) ||
        S(uint8_t, 0x54f) || S(uint8_t, 0x652) || PC->frequency())
        return;
    if (arming) {
        resetPwm();
        if (mode == 2)
            S(uint16_t, 0x586) = 0;
    } else {
        /* Publish every Single before STOP. Keep the initial Auto limit. */
        if (mode || measuredMode)
            startGroup();
        measuredMode = layout;
    }
}

/* The FPGA can report an edge during the post-trigger tail of an Auto
   timeout. At 500 us/div, two "triggered" 100 Hz edges were 350 columns
   apart. Check only centred plain edge triggers, allowing either slope,
   ringing and narrow pulses. Never shift or edit the actual samples. */
static __attribute__((section(".aux_code"), noinline)) int alignedSegment(void)
{
    unsigned k = S(uint8_t, 0x27c);
    if (k > 1 || TRIG(0) || S(uint64_t, 0x570))
        return 1;
    unsigned level = S(uint16_t, 0x27e);
    unsigned unit = S(unsigned, 0x1c0), n = S(unsigned, 0x2b0);
    unsigned radius = S(unsigned, 0x558) * 3 + 6;
    if (level - 5 > 492 || !unit || unit > 128 || radius > 160 || radius >= n / 2)
        return 1;
    const uint16_t *p = (const uint16_t *)(uintptr_t)S(unsigned, 0x7b4 + 4 * k);
    unsigned mid = level * unit, low = 65535, high = 0;
    for (unsigned j = n / 2 - radius; j <= n / 2 + radius; ++j) {
        unsigned sample = p[j];
        if (sample < low) low = sample;
        if (sample > high) high = sample;
    }
    /* A flat plateau in the tolerance band is not an edge. A genuinely
       weak transition may straddle the threshold by only one Q6 word.
       Keep the four-pixel margin for larger, attenuated transitions. */
    if (low <= mid && high >= mid)
        return low != high;
    return high - low >= unit && low <= mid + 4*unit && high >= mid - 4*unit;
}

static void inputDpo(unsigned index)
{
    if (!index)
        checkLayout(0);
    if (requestedDpo && index == capturedDpo && index < requestedDpo) {
        capturedDpo++;
        /* +279 is latched from FPGA register 0x18 bit 0 for each capture. */
        if (S(uint8_t, 0x279) &&
            (S(unsigned, 0x7bc) != S(unsigned, 0x2b0) ||
             !S(uint8_t, S(uint8_t, 0x27c) ? 0x102 : 0x3e) || alignedSegment())) {
            if (EXT_ACTIVE & 2)
                acceptBank(index);
            index = syncedDpo++;
            changeSource(1);
            measureSegment();
        } else {
            if (syncedDpo)
                return;
            if (!freeRun && capturedDpo + 1 == requestedDpo && !TW(21))
                finalTriggerWindow();
        }
        /* Keep the leading untriggered pairs until the first trigger.
           It starts at slot zero, so Math also sees a coherent pair. */
    } else {
        requestedDpo = 0;
        measureSegment();
    }
    /* Track actual writes even when a meter owns the display and the
       segmented DPO counters are disabled. */
    partialDpo = 1;
    ((void (*)(unsigned, unsigned))0x40041094u)(0, index);
    ((void (*)(unsigned, unsigned))0x40041094u)(1, index);
}

static METER void measureFreeRun(unsigned count)
{
    /* No hardware trigger in this frame. Replay the exact committed
       pre-filter Q6 records in acquisition order, before frame blending. */
    changeSource(2);
    unsigned a = S(unsigned, 0x7b4), b = S(unsigned, 0x7b8);
    for (unsigned i = 0; i < count; i++) {
        unsigned offset = 2 * S(unsigned, 0x2c4 + 4 * i);
        S(unsigned, 0x7b4) = 0x42ac7cf4u + offset;
        S(unsigned, 0x7b8) = 0x42b29f44u + offset;
        measureSegment();
    }
    S(unsigned, 0x7b4) = a;
    S(unsigned, 0x7b8) = b;
}

#define LEVEL_SECTION __attribute__((section(".monitor_code")))
#include "trigger_levels.h"
#undef LEVEL_SECTION

/* Find the two Q6 endpoints of a contiguous record or a complete frame. */
static __attribute__((noinline, section(".meter_timing"))) U triggerRange(
    const uint16_t *p, U n)
{
    U lo = 65535, hi = 0;
    for (U i = 0; i < n; ++i) {
        U v = p[i];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
    }
    return (lo << 16) | hi;
}

static __attribute__((noinline, section(".center_record"))) void centerHistogram(
    const uint16_t *p, U n, uint16_t *h)
{
    triggerHistogram(p, n, h);
}

/* Find the second sample from either end. Ignore isolated extrema only
   during vertical centring and only if a real swing remains. In particular
   preserve single-sample pulses and the true midpoint of very short traces. */
static __attribute__((noinline, section(".center_vertical"))) U centerTrim(
    const uint16_t *h, U lo, U hi)
{
    U l = lo, r = hi;
    if (h[l+1] == 1)
        while (l < hi && !h[++l+1]) {}
    if (h[r+1] == 1)
        while (r > lo && !h[--r+1]) {}
    return l + 8 <= r ? (l << 16) | r : (lo << 16) | hi;
}

/* Refine well separated plateaus in Q6 within two bins on each side.
   Residual sums fit int32 because 201000 * 160 < 2^31. Leave the robust
   histogram result untouched on ramps, sines or a poorly resolved rail. */
static __attribute__((noinline, section(".meter_timing"))) U triggerRefine(
    const uint16_t *p, U n, U lo, U hi)
{
    U mid = (lo + hi) << 5, nl = 0, nh = 0;
    int sl = 0, sh = 0;
    if (hi - lo < 5)
        return mid;
    for (U i = 0; i < n; ++i) {
        int l = (int)p[i] - (int)(lo << 6);
        int h = (int)p[i] - (int)(hi << 6);
        if ((U)(l + 160) < 320) {
            sl += l;
            nl++;
        } else if ((U)(h + 160) < 320) {
            sh += h;
            nh++;
        }
    }
    U rest = n - nl - nh;
    if (16 * rest <= n && rest < nl && rest < nh)
        mid += (sl / (int)nl + sh / (int)nh) / 2;
    return mid;
}

/* Return a Q6 ordinate for 1..201000 Q6 samples. Explicit lo and hi
   are Q6 endpoints. (2,0) measures both endpoints, retaining the centre
   even for DC. (1,0) rejects free-run ripple below eight pixels. */
__attribute__((noinline, section(".trigger_steps")))
U triggerCenter(const uint16_t *p, U n, U lo, U hi)
{
    U white = lo == 2 && !hi;
    if (!p || n - 1 >= 201000)
        return ~0u;
    if (lo > hi) {
        U limits = triggerRange(p, n);
        hi = limits & 65535;
        if (lo == 1 && hi - (limits >> 16) < 8 * 64)
            return ~0u;
        lo = limits >> 16;
    }
    if (hi > 503 * 64)
        return ~0u;
    if (hi - lo < 8 * 64)
        return (lo + hi) / 2;
    lo = (lo + 32) >> 6;
    hi = (hi + 32) >> 6;
    uint16_t h[506];
    centerHistogram(p, n, h);
    if (white) {
        U limits = centerTrim(h, lo, hi);
        lo = limits >> 16;
        hi = limits & 65535;
    }
    triggerLevels(h, &lo, &hi);
    if (white)
        return triggerRefine(p, n, lo, hi);
    /* Preserve half pixels when a held trace is enlarged vertically. */
    return (lo + hi) << 5;
}

static void midApply(unsigned kept)
{
    U k = S(uint8_t, 0x27c);
    U n = S(U, 0x2b0);
    if (midSource != k + 1 || n <= 20 || n != S(U, 0x7bc))
        return;
    const uint16_t *p = (const uint16_t *)(k ? 0x42b29f44u : 0x42ac7cf4u);
    U count = kept * n;
    U lo = 1, hi = 0;
    if (syncedDpo) {
        U limits = triggerRange(p, count);
        lo = limits >> 16;
        hi = limits & 65535;
        if (hi == lo)
            return;
        /* Use the accepted copy. The ADC scratch buffer may already
           contain a rejected timeout. Preserve the detector margins
           when the last synchronised record has enough span. */
        U block = 0xb28 + k * 28;
        if (128 * S(U, block + 8) >= hi - lo) {
            p += count - n + 10;
            count = n - 20;
            lo = S(U, block + 4) * 64;
            hi = S(U, block) * 64;
        }
    }
    /* In free run the two levels can reside in distinct records. */
    U mid = triggerCenter(p, count, lo, hi);
    if (mid != ~0u)
        S(uint16_t, 0x27e) = mid >> 6;
}

static OPTIONS __attribute__((noipa)) unsigned midChannel(const volatile uint8_t *s)
{
    unsigned k = s[0x27c];
    if (k > 1 || (s[0x27a] | s[0x3c] | s[0x28] | s[0x54f] | s[0x652]) ||
        !s[k ? 0x102 : 0x3e] || !gridAvailable() || PC->frequency())
        return 0;
    return k + 1;
}

static METER void midRequest(void)
{
    /* Scope Auto only. Resolve on the next fresh capture in case the
       user has just changed gain. Never retime or rescale the trace. */
    midSource = reportDpo[postedDpo].sequence ? midChannel(&S(uint8_t, 0)) : 0;
    if (!midSource)
        PROC(0x4006382c)();
}

static unsigned segments(unsigned event, unsigned value)
{
    if (event == DPO_BANK) {
        unsigned active = EXT_ACTIVE;
        if ((active & 2) && requestedDpo && capturedDpo < requestedDpo)
            observeBank();
        if ((active & (4 | EXT_RAW)) && !capturedDpo && !EXT_SEEN)
            firstBank();
        return 0;
    }
    if (event == DPO_MID) {
        midRequest();
        return 0;
    }
    if (event == DPO_ARM)
        return armDpo(value);
    if (event == DPO_INPUT) {
        inputDpo(value);
        return 0;
    }
    if (event == DPO_WAIT) {
        /* Stop waiting as on a physical tap if a real USB command needs
           the foreground loop. Status reads never release the trigger. */
        int transition = showWaiting && lcdMeter != VMODE;
        if ((transition || queued || PC->wake()) && scene() && root() == 5 &&
            !TW(23) && !TW(31) && !page && !armed && !S(uint8_t, 0x665))
            return 1;
        if (showWaiting && value - armedAt >= 300) {
            showWaiting = 0;
            if (!transition && !PC->frequency() &&
                (scopeAvailable() || (VMODE && scene() && root() == 5 && !TW(23) &&
                 !TW(31) && !page && !armed && !S(uint8_t, 0x665))))
                paintWaiting();
        }
        return 0;
    }
    showWaiting = 0;
    if (restoreDeadline) {
        S(unsigned, 0x30) = restoreDeadline;
        ((void (*)(unsigned))0x4003f948u)(restoreDeadline);
        restoreDeadline = 0;
    }
    unsigned slot = postedDpo ^ 1;
    DpoRecord *r = reportDpo + slot;
    /* A cancelled group can overwrite part of the display buffer without
       advancing FRAME. Keep that fact across STOP and empty retries. */
    unsigned complete = S(uint8_t, 0x38);
    if (complete)
        partialDpo = 0;
    if (requestedDpo && capturedDpo && complete) {
        unsigned kept = syncedDpo ? syncedDpo : capturedDpo;
        freeRun = !syncedDpo;
        if (freeRun)
            measureFreeRun(kept);
        S(uint16_t, 0x550) = S(uint16_t, 0x5d0) = kept;
        S(unsigned, 0x2c0) = kept * S(unsigned, 0x2b0);
        if (midSource)
            midApply(kept);
        if (!++sequenceDpo)
            sequenceDpo = 1;
        *r = (DpoRecord){0, sequenceDpo, lastTick(), requestedDpo, capturedDpo,
                         syncedDpo, kept, windowDpo};
    } else {
        *r = (DpoRecord){0};
    }
    midSource = requestedDpo = 0;
    __asm__ volatile ("dmb sy" ::: "memory");
    postedDpo = slot;
    return 0;
}
