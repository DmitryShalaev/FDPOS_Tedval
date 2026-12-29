/* Included by panel.c. A snapshot belongs to a completed meter group, not
   a USB poll. The IRQ only reads the published slot. A separate transmit
   copy stays immutable while EP0 fetches the remaining 64-byte packets. */
#define MONITOR __attribute__((noinline, section(".monitor_code")))
#define OPTIONS __attribute__((noinline, section(".options_code")))
#define METER __attribute__((noinline, section(".meter_code")))
#define USB_MIRROR (R(uint8_t, 0x42e68d1f) == 5 && R(uint8_t, 0x400141dc))
#define BATTERY R(unsigned, 0x40031a84)
#define SEND_MONITOR ((void (*)(const void *, unsigned, unsigned))0x40013128u)
#define STALL_MONITOR ((void (*)(void))0x40013108u)
typedef struct {
    uint32_t magic, tick, frame[2], battery;
    uint8_t mode, flags, state[2], input[2], reserved, command;
    uint32_t acquisition;
    double value[2][8]; /* DC, total RMS, AC RMS, Vpp, min, max, Hz, DC reference */
} MeterReport;
_Static_assert(sizeof(MeterReport) == 160 && __builtin_offsetof(MeterReport, value) == 32,
               "DMT9 wire format");
static MeterReport reports[2] __attribute__((section(".monitor_data")));
static MeterReport transmit __attribute__((section(".monitor_data")));
static volatile unsigned published, commandAt, queued, lastCommand;
static unsigned showTrend, sampleId[2], refMask;
static unsigned lastReport;
static uint8_t lowSamples[2];
static int scopeAvailable(void);
static int gridAvailable(void);
#include "pwm.inc"
#include "dpo.inc"
#include "events.inc"
#include "module.inc"

static OPTIONS void lostMonitor(void)
{
    ++pwmSession;
    EVENTS->held = 0;
    if (queued)
        lastCommand = 0x40 | queued;
    queued = 0;
}
static MONITOR void monitorRequest(const uint8_t *q)
{
    static unsigned ack;
    unsigned value = q[2] | q[3] << 8, size = q[6] | q[7] << 8;
    if (q[1] == 0x5e && !value && size == sizeof transmit) {
        unsigned slot = published;
        __asm__ volatile ("dmb sy" ::: "memory");
        transmit = reports[slot];
        transmit.magic = 0x39544d44; /* DMT9 */
        transmit.battery = BATTERY;
        transmit.flags = (transmit.flags & ~32u) | (!!gen_enabled << 5);
        transmit.command = queued ? 0x80 | queued : lastCommand;
        SEND_MONITOR(&transmit, size, size);
    } else if (q[1] == 0x60 && !value && size == sizeof(DpoRecord)) {
        static DpoRecord copy;
        unsigned slot = postedDpo;
        __asm__ volatile ("dmb sy" ::: "memory");
        copy = reportDpo[slot];
        copy.magic = 0x39415044u; /* DPA9 */
        SEND_MONITOR(&copy, size, size);
    } else if (q[1] == 0x60 && value == 1 && size == sizeof(PwmReport)) {
        sendPwm();
    } else if (q[1] == 0x60) {
        extensionRequest(value, size);
    } else if (q[1] == 0x5f && size == 4 && value >= 1 && value <= 2 && !queued) {
        commandAt = lastTick();
        queued = value;
        ack = 0x394b4100 | value; /* command, AK9 */
        SEND_MONITOR(&ack, 4, size);
    } else
        STALL_MONITOR();
}
/* Only the foreground can change the active panel. */
static MONITOR void monitorPoll(void)
{
    unsigned op = queued;
    if (!op)
        return;
    int ok = USB_MIRROR && lastTick() - commandAt < 1500 && !TW(13) && !TW(12) &&
             scene() && root() == 5 && !page && !armed && !PC->frequency();
    if (ok && op == 1) {
        ok = scopeAvailable() || VMODE == 1 || VMODE == 2;
        if (ok && VMODE != 2)
            meterMode(2);
    } else if (ok && op == 2) {
        if (VMODE)
            meterMode(0);
    }
    lastCommand = op | (ok ? 0 : 0x40);
    queued = 0;
}
static MONITOR void publishMeter(int active)
{
    if (!USB_MIRROR) {
        pwmCompleted = 0;
        return;
    }
    unsigned slot = published ^ 1;
    MeterReport *v = reports + slot;
    v->tick = lastReport;
    v->acquisition = FRAME;
    v->mode = active ? VMODE : 0;
    v->flags = (!!HOLD) | (!!AVG << 1) | (!!refOn << 2) | (!!S(uint8_t, 0x3c) << 3) |
               (!!lastRoll << 4) | (!!gen_enabled << 5) | (!!scopeAvailable() << 6) |
               (!!showTrend << 7);
    v->reserved = 0;
    publishPwm(active, v->flags);
    for (unsigned k = 0; k < 2; k++) {
        v->state[k] = v->mode ? VU(k, READING_STATE) : 0;
        v->frame[k] = sampleId[k];
        v->input[k] = (!!S(uint8_t, k ? 0x103 : 0x3f)) |
                      (!!VU(k, LIMITS_VALID) << 1) | ((refOn && (refMask & (1u << k))) << 2);
        for (unsigned j = 0; j < 6; j++)
            v->value[k][j] = v->state[k] == 1 ? VD(k, 32 + j * 8) : 0;
        v->value[k][6] = v->state[k] == 1 ? (lowSamples[k] ? -2.0 : FREQ(k)) : 0;
        v->value[k][7] = v->input[k] & 4 ? ref[k] : 0;
    }
    __asm__ volatile ("dmb sy" ::: "memory");
    published = slot;
}

/* 128 completed observations per input, separate from the USB snapshot and
   analyzer table. The two ranges can invalidate at different times. */
typedef struct {
    double dc[128];
    uint32_t time[128];
} History;
#define HISTORY ((History *)0x43be0000u)
static unsigned head[2], used[2], settings[2][4];
static int needLonger(unsigned k);

/* During an Auto range decision the other channel may already require
   a longer record. Suppress a candidate below eight samples per cycle
   until the shared timebase is resolved. Neither compact readings nor
   stopped traces can silently move to another range. */
static __attribute__((noinline)) int pendingPair(unsigned k)
{
    return VMODE == 2 && R(unsigned, 0x4305dc94) && !S(uint8_t, 0x3c) &&
           !S(uint8_t, 0x54f) && S(uint8_t, 0x588) < 32 &&
           VU(1-k, READING_STATE) == 1 && !VU(1-k, AVG_COUNT) && needLonger(1-k);
}

/* Rates are in mHz. Check both the acquisition and physical sample
   limits. An unset limit cannot disqualify an otherwise valid reading.
   Split the unsigned 64-bit rate for exact conversion without libgcc. */
static MONITOR int sparseFrequency(unsigned k)
{
    if (lastRoll)
        return 0;
    double threshold = FREQ(k) * 4000;
    for (unsigned off = 0x530; off <= 0x538; off += 8) {
        uint64_t rate = S(uint64_t, off);
        if (!rate) continue;
        double fs = (unsigned)rate + (unsigned)(rate >> 32)*0x1p32;
        if (threshold > fs || (2*threshold > fs && pendingPair(k)))
            return 1;
    }
    return 0;
}
static MONITOR void rememberMeter(void)
{
    unsigned now = lastTick();
    for (unsigned k = 0; k < 2; k++) {
        /* In Fast mode R41 can invalidate and reseed its limits within
           one call. Compare its four saved settings after acquisition. */
        for (unsigned j = 0; j < 4; j++) {
            unsigned v = ((volatile unsigned *)&VU(k, 104))[j];
            if (settings[k][j] != v) {
                settings[k][j] = v;
                used[k] = 0;
            }
        }
        if (!VU(k, LIMITS_VALID) || VU(k, READING_STATE) != 1)
            used[k] = 0;
        if (VU(k, AVG_COUNT) || VU(k, READING_STATE) != 1)
            continue;
        lowSamples[k] = sparseFrequency(k);
        sampleId[k] = lastMeter;
        lastReport = now;
        HISTORY[k].dc[head[k]] = VD(k, 32);
        HISTORY[k].time[head[k]] = now;
        head[k] = (head[k] + 1) & 127;
        if (used[k] < 128)
            used[k]++;
    }
}
typedef struct {
    double low, high, mean, sigma;
} TrendStats;

/* Shift the origin to the first reading before accumulating deviations.
   At most 128 readings, one deviation is exactly zero. Even with a large
   DC component the two sums retain the small variation of the signal. */
static OPTIONS unsigned trendStats(unsigned k, TrendStats *s)
{
    unsigned n = used[k], first = (head[k] - n) & 127;
    if (!n)
        return 0;
    const History *h = HISTORY + k;
    double origin = h->dc[first], sum = 0, squares = 0;
    s->low = s->high = origin;
    for (unsigned j = 1; j < n; j++) {
        double v = h->dc[(first + j) & 127], delta = v - origin;
        if (v < s->low) s->low = v;
        if (v > s->high) s->high = v;
        sum += delta;
        squares += delta * delta;
    }
    double mean = sum / n, variance = squares / n - mean * mean;
    s->mean = origin + mean;
    s->sigma = variance > 0 ? __builtin_sqrt(variance) : 0;
    return h->time[(head[k] - 1) & 127] - h->time[first];
}
