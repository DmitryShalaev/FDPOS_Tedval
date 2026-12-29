/* Adapted from the supplied DPOS350P PS R41 Sources/gen.c.
   The measurement and verification state machine is R41. Native FNIRSI
   drawing, UTF-8 labels, separate files and hook ABI are T4 changes. */
enum { HOME = 1, MEASURE, REVIEW, VERIFY, RESULT, ZERO, CONNECT, FAILED, CONFIRM };
typedef struct {
    int source, dcGain, dcBias, acGain, acBias;
} Profile; /* gains ppm; offsets mV */
typedef struct {
    unsigned magic, seq, base;
    Profile p;
    unsigned crc;
} Record;
_Static_assert(sizeof(Record) == 36, "T4 CAL layout");
static const Profile identity = {0, 1000000, 0, 1000000, 0};
static Record current, referenceZero;
static Profile live, trial;
static int request, resetPending, badTarget, badValue;
static int loaded, page, step, ext, typed, negative, magnitude, issue, armed;
/* 7 fitting points, at most 3 verification passes of 6 and 2 zero retries. */
static int history[27], accepted, replaying, runMode;
static int mismatch, reading1, reading2, validInputs;
static int pairZero, ch2Readings[5];
static int inputMode; /* 0 CH1, 1 CH2, 2 both */
static const char *inputName(void)
{
    return inputMode == 0 ? "CH1" : inputMode == 1 ? "CH2" : "CH1+CH2";
}
static int activeInput(int k)
{
    return inputMode == 2 || inputMode == k;
}
static int chZero, zeroUsed;
static int dcCodes[3][2], dcCount;
static int before[7], after[6], savedHz, savedAmp, savedOff, savedDuty, savedWave, savedOn;
unsigned rejected;
int effectiveAmp, effectiveOff; /* emulator observes the same corrected commands */
static int clamp(int v, int a, int b)
{
    return v < a ? a : v > b ? b : v;
}
static int absval(int x)
{
    return x < 0 ? -x : x;
}
static unsigned base(void)
{
    return crc((void *)0x42e428e8, 12);
}
static void original_calc(void)
{
    PROC(0x4004d1b4)();
}
static void corrected(void)
{
    int amp = G(int, 4), off = G(int, 8), dc = G(unsigned char, -2) == 13;
    effectiveAmp = amp;
    effectiveOff = off;
    if (loaded && live.source && (armed || current.base == base())) {
        int a = (int)(amp * (double)live.acGain * 0.000001 + 0.5);
        double u = off * (double)live.dcGain * 0.000001;
        int v = (int)(u + (u < 0 ? -0.5 : 0.5)) + live.dcBias + (dc ? 0 : live.acBias);
        G(int, 4) = effectiveAmp = clamp(dc ? amp : a, 0, G(int, 28));
        /* Reserve the larger half on odd Vpp settings. DC has no AC peak. */
        int limit = G(int, 32), half = dc ? 0 : (effectiveAmp + 1) / 2;
        int lower = clamp(G(int, 44) + half, -limit, limit),
            upper = clamp(G(int, 40) - half, -limit, limit);
        G(int, 8) = effectiveOff = clamp(v, lower, upper);
    }
    original_calc();
    G(int, 4) = amp;
    G(int, 8) = off;
}
/* The gate converts the three coefficients before calling validate(). Verify an unused
   midpoint and the first original point after switching CH1 back to range 4. */
int verify_stock(float a, float b, float c)
{
    int ok = 1;
    int span = (int)((double)b * 4700.0);
    if (absval(span) < 4)
        return 0;
    int tol = 3 + absval(span) / 40;
    for (int i = 0; i < 2 && ok; i++) {
        int y = i ? 8900 : 6550;
        G(int, 60) = 8300;
        G(int, 64) = y;
        S(unsigned char, 0x41) = 4;
        PROC(0x4003e708)();
        PROC(0x4004ed18)();
        if (OSC->failed[0] || OSC->failed[1] || JOBS->invalid) return 0;
        int min = 2147483647, max = -2147483647;
        for (int j = 0; j < 3; j++) {
            ((void (*)(unsigned))0x40042cf0)(100);
            PROC(0x400419cc)();
            /* The native SysCal path reads a signed 64-bit microvolt value. */
            int64_t uv = S(int64_t, 0x8f8);
            if (uv != (int32_t)uv)
                ok = 0;
            int m = (int32_t)uv / 1000;
            int predicted = (int)(8300.0 * a + y * (double)b + c);
            if (absval(m - predicted) > tol)
                ok = 0;
            if (m < min)
                min = m;
            if (m > max)
                max = m;
        }
        if (max - min > tol)
            ok = 0;
    }
    G(int, 60) = 1000;
    G(int, 64) = 3650;
    S(unsigned char, 0x41) = 8;
    if (ok)
        rejected = 0;
    return ok;
}
/* Only a missing or malformed file can be treated as an empty journal
   slot. An I/O error leaves the contents unknown. */
__attribute__((noinline)) static int transferSlot(int slot, void *r, unsigned size, int wr)
{
    unsigned done;
    const char *name = slot >= 8   ? (slot == 8 ? "/T4RUN0.CFG" : "/T4RUN1.CFG")
                       : slot >= 6 ? (slot == 6 ? "/T4Z120.CAL" : "/T4Z121.CAL")
                       : slot >= 4 ? (slot == 4 ? "/T4ZCH20.CAL" : "/T4ZCH21.CAL")
                       : slot >= 2 ? (slot == 2 ? "/T4ZERO0.CAL" : "/T4ZERO1.CAL")
                       : slot      ? "/T4GEN1.CAL"
                                   : "/T4GEN0.CAL";
    /* An old valid prefix followed by another record is not a valid
       journal slot. Read the extra byte into a private, aligned buffer. */
    uint64_t tmp[SETUP_BYTES / 8 + 1];
    if (size > SETUP_BYTES)
        return -1;
    unsigned err = rootFile(name, wr ? r : tmp, size + !wr, wr, &done);
    if (err)
        return !wr && err == 4 ? 0 : -1; /* FatFs FR_NO_FILE */
    if (done != size)
        return 0;
    if (!wr)
        ((void (*)(void *, const void *, unsigned))0x40035724u)(r, tmp, size);
    return 1;
}
__attribute__((noinline)) static int disk(int slot, void *r, unsigned size, int wr)
{
    return transferSlot(slot, r, size, wr) == 1;
}
static int valid(const Record *r, int first)
{
    const Profile *p = &r->p;
    if (r->magic != 0x31434750 || r->crc != crc(r, sizeof *r - 4))
        return 0;
    /* A zero record shares the magic and source numbers of a GEN profile,
       but dcGain is an input range in that format, not a gain in ppm. */
    if (first)
        return p->dcBias >= -100 && p->dcBias <= 100 &&
               (p->source == 3 || ((p->source == 4 || (first == 6 && p->source == 5)) &&
                                   p->dcGain >= 9 && p->dcGain <= 11 &&
                                   p->acBias >= -100 && p->acBias <= 100));
    int limit = G(int, 32);
    return p->source >= -5 && p->source <= 5 && p->dcGain >= 200000 && p->dcGain <= 4000000 &&
           p->acGain >= 200000 && p->acGain <= 4000000 && p->dcBias >= -limit &&
           p->dcBias <= limit && p->acBias >= -limit - p->dcBias && p->acBias <= limit - p->dcBias;
}
/* The best readable record remains useful at startup. Saving also
   requires a complete read and the expected alternating slot order. */
static int readPair(int first, Record *latest)
{
    Record a, b;
    int ra = transferSlot(first, &a, sizeof a, 0);
    int rb = transferSlot(first + 1, &b, sizeof b, 0);
    int va = ra == 1 && valid(&a, first), vb = rb == 1 && valid(&b, first);
    int useB = vb && (!va || (int)(b.seq - a.seq) > 0);
    *latest = useB ? b : va ? a : (Record){0};
    return ra >= 0 && rb >= 0 && (latest->seq & 1) == (unsigned)useB;
}
static void load(void)
{
    readPair(0, &current);
    readPair(2, &referenceZero);
    live = current.magic && current.p.source > 0 && current.base == base() ? current.p : identity;
    loaded = 1;
}
static int storePair(int first, Record *latest, Profile p)
{
    Record r = {0x31434750, latest->seq + 1, base(), p, 0}, v;
    r.crc = crc(&r, sizeof r - 4);
    int slot = first + (r.seq & 1);
    /* A transient read fault at boot or a replaced card must not turn
       the most recent correction into the next overwrite target. */
    if (!valid(&r, first) || !readPair(first, &v) || v.magic != latest->magic ||
        v.seq != latest->seq || v.crc != latest->crc ||
        !disk(slot, &r, sizeof r, 1) || !disk(slot, &v, sizeof v, 0) ||
        !valid(&v, first) || v.seq != r.seq || v.crc != r.crc)
        return 0;
    *latest = r;
    return 1;
}
static int save(Profile p)
{
    if (!storePair(0, &current, p))
        return 0;
    live = p.source > 0 ? p : identity;
    return 1;
}
static int hasZero(void)
{
    return referenceZero.magic && referenceZero.base == base();
}
static int genmenu(void)
{
    return !R(unsigned char, 0x42e68bd0) &&
           (R(unsigned char, 0x42e68bcf) == 18 ||
            (page && R(unsigned short, 0x42e68bc8) == 0x0405 && !R(unsigned char, 0x42e68bcf)));
}
/* Replace the stock GEN menu by the scope scene while the wizard is open. */
static void showGenMenu(int show)
{
    R(unsigned char, 0x42e68bcf) = show ? 18 : 0;
    R(unsigned short, 0x42e68bc8) = show ? 0x0512 : 0x0405;
    if (!show)
        dirty(); /* leave() redraws after restoring GEN on exit. */
}
static void apply(void)
{
    PROC(0x4004d18c)();
}
/* Preserve operator settings in the same units used by the native UI. */
static struct {
    unsigned char resolution, stop, trigger, source;
    unsigned tb;
    unsigned short level;
    uint64_t pan;
} scope;
static unsigned pointTime, lastFrame, stable;
static int preview, previewValid;
static int readings[5], lastMedian, haveMedian, zeroRetries, acRetries, fineZero, fineGain;
static struct InputState {
    unsigned char on, coupling, probe, gain, band;
    unsigned zero, zoom;
} savedInput[2];
__attribute__((target("thumb"), noinline)) static void setupInput(int k, int restore)
{
    unsigned b = k ? 0x102 : 0x3e, zero = k ? 0x120 : 0x60, zoom = k ? 0x1a0 : 0xe0;
    struct InputState *v = &savedInput[k];
    if (!restore) {
        v->on = S(uint8_t, b);
        v->coupling = S(uint8_t, b + 1);
        v->probe = S(uint8_t, b + 2);
        v->gain = S(uint8_t, b + 3);
        v->band = S(uint8_t, b + 8);
        v->zero = S(unsigned, zero);
        v->zoom = S(unsigned, zoom);
    }
    S(uint8_t, b) = restore ? v->on : 1;
    S(uint8_t, b + 1) = restore ? v->coupling : 0;
    S(uint8_t, b + 2) = restore ? v->probe : 0;
    S(uint8_t, b + 3) = restore ? v->gain : 4;
    S(uint8_t, b + 8) = restore ? v->band : 2;
    S(unsigned, zero) = restore ? v->zero : 251;
    S(unsigned, zoom) = restore ? v->zoom : 32;
}
__attribute__((target("thumb"), noinline)) static void scopeConfig(int restore)
{
    for (int k = 0; k < 2; k++)
        if (activeInput(k))
            setupInput(k, restore);
    if (!restore) {
        scope.resolution = S(uint8_t, 0x660);
        scope.stop = S(uint8_t, 0x3c);
        scope.trigger = S(uint8_t, 0x27a);
        scope.source = S(uint8_t, 0x27c);
        scope.level = S(uint16_t, 0x27e);
        scope.tb = S(uint8_t, 0x588);
        scope.pan = S(uint64_t, 0x570);
    }
    S(uint8_t, 0x660) = restore ? scope.resolution : 8;
    S(uint8_t, 0x27a) = restore ? scope.trigger : 0;
    S(uint8_t, 0x27c) = restore ? scope.source : (inputMode == 1);
    S(uint16_t, 0x27e) = restore ? scope.level : 251;
    S(uint8_t, 0x3c) = 0;
    ((void (*)(unsigned))0x4003be50)(restore ? scope.tb : 28);
    S(uint64_t, 0x570) = restore ? scope.pan : 0;
    PROC(0x4004a510)();
    PROC(0x4003e708)();
    S(uint8_t, 0x3c) = restore ? scope.stop : 0;
}
static void leave(void)
{
    live = current.magic && current.p.source > 0 && current.base == base() ? current.p : identity;
    if (armed) {
        gen_enabled = 0;
        if (!ext)
            scopeConfig(1);
        G(int, 0) = savedHz;
        G(int, 4) = savedAmp;
        G(int, 8) = savedOff;
        G(int, 12) = savedDuty;
        G(unsigned char, -2) = savedWave;
        gen_enabled = savedOn;
        apply();
    }
    armed = 0;
    resetPending = 0;
    page = 0;
    issue = 0;
    PROC(0x4003cdc0)();
}
static int square(void)
{
    if (ext == 2)
        return 0;
    return page == MEASURE ? (step == 3 || step == 4)
                           : page == VERIFY && (step == 1 || step == 2 || step >= 4);
}
/* Keep the fit slots stable while visiting DC targets in polarity groups. */
static int measureSlot(void)
{
    static const unsigned char dcOrder[] = {2, 6, 1, 5, 0};
    /* Measure the common zero before testing agreement at either polarity. */
    if (!ext && inputMode == 2 && step < 2)
        return step ^ 1;
    return ext == 2 ? dcOrder[step] : step;
}
static int target(void)
{
    static const int16_t tests[] = {-1000, 0, 1000, 1000, -1000, -750, 750};
    static const int16_t verify[] = {500, 500, -500, 0, 10, -10};
    if (ext == 2 && page == VERIFY) {
        static const int16_t checks[] = {-500, 0, 500};
        return checks[step];
    }
    return page == ZERO ? 0 : page == MEASURE ? tests[measureSlot()] : verify[step];
}
static int fineRange(void)
{
    return (page == VERIFY && step >= 3) || (page == ZERO && step >= 1);
}
__attribute__((target("thumb"), noinline)) static void stimulus(void)
{
    if (replaying)
        return;
    int sq = square();
    if (!ext) {
        unsigned gain = fineRange() ? fineGain : 4;
        unsigned resolution = sq ? 0 : 8;
        int update = S(uint8_t, 0x660) != resolution;
        for (int k = 0; k < 2; k++)
            if (activeInput(k)) {
                int o = k ? 0x105 : 0x41;
                if (S(uint8_t, o) != gain) {
                    S(uint8_t, o) = gain;
                    update = 1;
                }
            }
        if (update) {
            S(uint16_t, 0x27e) = 251;
            S(uint8_t, 0x660) = resolution;
            PROC(0x4004a510)();
            PROC(0x4003e708)();
        }
    }
    G(unsigned char, -2) = sq ? 1 : 13;
    G(int, 0) = sq ? 1000 : 0;
    G(int, 4) = sq ? (page == MEASURE ? 2000 : step >= 4 ? 20 : 1000) : 0;
    G(int, 8) = sq ? 0 : target();
    G(int, 12) = 500;
    gen_enabled = page != ZERO;
    apply();
    typed = magnitude = negative = 0;
    pointTime = R(unsigned, 0x42e68cd8);
    lastFrame = R(unsigned, 0x430606d0);
    previewValid = mismatch = validInputs = 0;
    stable = 0;
}
static void confirm(int mode)
{
    request = mode;
    page = CONFIRM;
    issue = resetPending = 0;
}
static void start(int external)
{
    runMode = external;
    accepted = 0;
    dcCount = 0;
    haveMedian = zeroRetries = acRetries = 0;
    zeroUsed = external == 0 && hasZero();
    if (!replaying)
        pairZero = 0;
    /* A coarse offset can push the first 20 mVpp test outside ±20 mV.
       Allow ±40 mV until a saved input zero specifies the fine range. */
    fineGain = zeroUsed && referenceZero.p.source >= 4 ? clamp(referenceZero.p.dcGain, 9, 11)
                                                        : inputMode == 2 ? 10 : 11;
    chZero = zeroUsed ? referenceZero.p.dcBias : 0;
    resetPending = 0;
    live = identity;
    ext = external == 3 ? 2 : external == 1;
    /* Back and restart replay only the accepted readings. Keep the original
       settings and never pulse the operator's previous signal between steps. */
    if (!armed) {
        savedHz = G(int, 0);
        savedAmp = G(int, 4);
        savedOff = G(int, 8);
        savedDuty = G(int, 12);
        savedWave = G(unsigned char, -2);
        savedOn = gen_enabled;
        armed = 1;
        if (!ext) {
            gen_enabled = 0;
            apply();
            scopeConfig(0);
        }
    }
    page = external == 2 ? ZERO : MEASURE;
    step = issue = 0;
    stimulus();
}
static int channel(int ch, int *mv)
{
    int upper = page == MEASURE ? step == 3 : (step == 1 || step == 4);
    int paired = !ext && inputMode == 2 && (!zeroUsed || referenceZero.p.source == 5);
    return PC->gen_channel(ch, square() ? (upper ? 1 : -1) : 0,
                           paired ? (fineRange() ? fineGain : 4) : 0, mv);
}
static void chooseInput(int mode)
{
    inputMode = mode;
    readPair(2 + 2 * mode, &referenceZero);
}
static int fallback(void)
{
    return page == FAILED && !ext && inputMode == 2;
}
/* Round half-mV ties in the same direction at both polarities.
   Truncation toward zero would reduce a symmetric span by 1 mV. */
static int pairMean(void)
{
    return (reading1 + reading2 + 1) >> 1;
}
static int sample(int *m)
{
    if (inputMode < 2)
        return channel(inputMode, m);
    validInputs = channel(0, &reading1);
    validInputs |= channel(1, &reading2) << 1;
    if (validInputs != 3) {
        mismatch = 0;
        return 0;
    }
    *m = pairMean();
    return 1;
}
static void sort(int *v, int n)
{
    for (int i = 1; i < n; i++) {
        int x = v[i], j = i;
        while (j && v[j - 1] > x) {
            v[j] = v[j - 1];
            j--;
        }
        v[j] = x;
    }
}
/* Filter each input independently. Opposite excursions must not cancel in
   an average and make an unstable or disconnected input look trustworthy. */
static int settled(int m)
{
    int both = inputMode == 2;
    readings[stable] = both ? reading1 : m;
    if (both)
        ch2Readings[stable] = reading2;
    if (++stable < 5)
        return 0;
    stable = mismatch = 0;
    int limit = page == ZERO || fineRange() ? 2 : 8;
    sort(readings, 5);
    if (readings[3] - readings[1] > limit)
        return 0;
    if (!both) {
        lastMedian = readings[2];
        return 1;
    }
    sort(ch2Readings, 5);
    if (ch2Readings[3] - ch2Readings[1] > limit)
        return 0;
    reading1 = readings[2];
    reading2 = ch2Readings[2];
    int diff = reading1 - reading2;
    if (!step && (page == MEASURE || page == ZERO)) {
        /* Bound the initial differential to one pixel at 1 V/div.
           Never use it as an absolute GEN offset or on the fine range. */
        mismatch = absval(diff) > 16;
        if (!mismatch)
            pairZero = diff;
    } else
        mismatch = absval(diff - (fineRange() ? 0 : pairZero)) > 2 + absval(target()) / 100;
    if (mismatch)
        return 0;
    lastMedian = pairMean();
    return 1;
}
__attribute__((target("thumb"), noinline)) static int dcFit(int *gain, int *bias)
{
    const int x[] = {-1000, -750, 0, 750, 1000},
              y[] = {before[0], before[5], before[1], before[6], before[2]};
    int slopes[10], offsets[5], n = 0;
    for (int i = 0; i < 5; i++)
        for (int j = i + 1; j < 5; j++) {
            int dy = y[j] - y[i], dx = x[j] - x[i];
            if (4 * dy < dx || dy > dx * 5)
                return 0;
            slopes[n++] = (1000000 * dx + dy / 2) / dy;
        }
    sort(slopes, 10);
    *gain = (slopes[4] + slopes[5] + 1) / 2;
    for (int i = 0; i < 5; i++) {
        double off = x[i] - y[i] * (*gain * 1e-6);
        offsets[i] = (int)(off + (off < 0 ? -.5 : .5));
    }
    sort(offsets, 5);
    *bias = offsets[2];
    return offsets[4] - offsets[0] <= 60;
}
static int pass(void);
static void abortCal(int reason)
{
    leave();
    page = reason == 3 ? FAILED : HOME;
    issue = reason;
}
static const char *failure;
static int failedStage;
static void rejectResponse(const char *label, int expected, int actual)
{
    failedStage = page;
    failure = label;
    badTarget = expected;
    badValue = actual;
    abortCal(4);
    page = FAILED;
}
__attribute__((target("thumb"), noinline)) static void record(int m)
{
    if (!replaying) {
        if (ext) {
            if (!typed) {
                issue = 2;
                return;
            }
            m = negative ? -magnitude : magnitude;
        }
        if (accepted >= 27) {
            abortCal(3);
            return;
        }
        history[accepted++] = m;
    }
    if (page == ZERO) {
        if (!replaying && (absval(m) > 100 || (activeInput(0) && S(uint64_t, 0x9d0) > 30000) ||
                           (activeInput(1) && S(uint64_t, 0xa30) > 30000))) {
            abortCal(3);
            return;
        }
        if (!step) {
            chZero = m;
            fineGain = absval(m) <= 6 ? 11 : absval(m) <= 25 ? 10 : 9;
            step = 1;
            stimulus();
            return;
        }
        if (step == 1) {
            fineZero = m;
            step = 2;
            stimulus();
            return;
        }
        if (absval(m - fineZero) > 1) {
            rejectResponse(T("Input zero / repeat", "Ноль входа и повтор"), fineZero, m);
            return;
        }
        Profile z = identity;
        /* Source 5 in a T4Z12 file identifies zeros taken from paired Q6
           records. Older zeros must still use the original Vavg conversion. */
        z.source = inputMode == 2 ? 5 : 4;
        z.dcGain = fineGain;
        z.dcBias = chZero;
        z.acBias = m;
        if (!storePair(2 + 2 * inputMode, &referenceZero, z)) {
            abortCal(5);
            return;
        }
        fineZero = m;
        leave();
        page = CONNECT;
        return;
    }
    if (!ext)
        m -= (page == VERIFY && step >= 3)
                 ? (zeroUsed && referenceZero.p.source >= 4 ? referenceZero.p.acBias : 0)
                 : chZero;
    issue = 0;
    if (page == MEASURE) {
        int slot = measureSlot();
        if (slot < 3) {
            if (!replaying) {
                dcCodes[slot][0] = G(unsigned, 60) & 65535;
                dcCodes[slot][1] = G(unsigned, 64) & 65535;
            }
            dcCount++;
        }
        before[slot] = m;
        step++;
        if (step == (ext == 2 ? 5 : 3)) {
            int span = before[2] - before[0];
            if (span < 500 || span > 10000) {
                rejectResponse(T("DC span", "Размах DC"), 2000, span);
                return;
            }
        }
        if (ext == 2 && step == 5) {
            trial = current.base == base() && current.p.source > 0 ? current.p : identity;
            int acCenter = trial.dcBias + trial.acBias;
            if (!dcFit(&trial.dcGain, &trial.dcBias)) {
                rejectResponse(T("DC fit", "Расчёт DC"), 1000, before[2]);
                return;
            }
            if (absval(trial.dcBias) > G(int, 32)) {
                rejectResponse(T("DC offset limit", "Предел сдвига DC"), G(int, 32), trial.dcBias);
                return;
            }
            trial.acBias = acCenter - trial.dcBias;
            trial.source = 3;
            live = trial;
            page = VERIFY;
            step = 0;
        } else if (step == 7) {
            int ac = before[3] - before[4];
            if (ac < 500 || ac > 10000) {
                rejectResponse(T("AC span", "Размах AC"), 2000, ac);
                return;
            }
            int midpoint = (before[0] + before[2]) / 2;
            if (absval(2 * before[1] - before[0] - before[2]) > 60) {
                rejectResponse(T("DC midpoint", "Середина DC"), midpoint, before[1]);
                return;
            }
            trial = (Profile){ext              ? 2
                              : inputMode == 0 ? 1
                                               : inputMode + 3,
                              0, 0, (2000000000 + ac / 2) / ac, 0};
            if (!dcFit(&trial.dcGain, &trial.dcBias)) {
                rejectResponse(T("DC fit", "Расчёт DC"), 1000, before[2]);
                return;
            }
            /* The AC centre uses the same inverse slope as the DC fit.
               Cancel its complete offset once, including half-mV centres. */
            double bias = -(before[3] + before[4]) * (trial.dcGain * 0.0000005);
            trial.acBias = (int)(bias + (bias < 0 ? -0.5 : 0.5)) - trial.dcBias;
            if (absval(trial.dcBias) > G(int, 32) || absval(trial.acBias + trial.dcBias) > G(int, 32)) {
                rejectResponse(T("GEN offset limit", "Предел сдвига GEN"), G(int, 32),
                               absval(trial.dcBias) > G(int, 32) ? trial.dcBias
                                                                 : trial.dcBias + trial.acBias);
                return;
            }
            live = trial;
            page = VERIFY;
            step = 0;
            stimulus();
            return;
        }
    } else {
        if (ext == 2) {
            int goal = target();
            if (absval(m - goal) > (goal ? 25 : 1)) {
                rejectResponse(T("DC verification", "Проверка DC"), goal, m);
                return;
            }
            after[step++] = m;
            if (step == 3) {
                if (!save(trial)) {
                    abortCal(5);
                    return;
                }
                leave();
                page = RESULT;
                return;
            }
            stimulus();
            return;
        }
        if (step == 3 && absval(m) > 1 && absval(m) <= 50 && zeroRetries < 2) {
            int shift = (int)(m * (double)trial.dcGain / 1000000.0 + (m < 0 ? -0.5 : 0.5));
            if (shift) {
                trial.dcBias -= shift;
                trial.acBias += shift;
                live = trial;
                zeroRetries++;
                stimulus();
                return;
            }
        }
        after[step++] = m;
        if (step == 6) {
            int mid2 = after[4] + after[5], span = after[4] - after[5];
            if (absval(mid2) > 2 && absval(mid2) <= 80 && absval(span - 20) <= 4 && acRetries < 2) {
                double adjust = mid2 * (double)trial.dcGain / 2000000.0;
                int shift = (int)(adjust + (adjust < 0 ? -0.5 : 0.5));
                if (shift) {
                    trial.acBias -= shift;
                    live = trial;
                    acRetries++;
                    step = 0;
                    stimulus();
                    return;
                }
            }
            if (!pass()) {
                static const int16_t goals[] = {500, 500, -500, 0, 10, -10},
                                     limits[] = {25, 25, 25, 1, 2, 2};
                for (int i = 0; i < 6; i++)
                    if (absval(after[i] - goals[i]) > limits[i]) {
                        badTarget = goals[i];
                        badValue = after[i];
                        break;
                    }
                if (absval(mid2) > 2 && absval(after[4] - 10) <= 2 && absval(after[5] + 10) <= 2) {
                    badTarget = 0;
                    badValue = mid2 / 2;
                }
                rejectResponse(T("Verification", "Проверка"), badTarget, badValue);
                return;
            }
            if (!save(trial)) {
                abortCal(5);
                return;
            }
            leave();
            page = RESULT;
            return;
        }
    }
    stimulus();
}
/* Rebuild the prefix of the unfinished run. Only the selected target is
   applied to GEN. A prefix cannot contain the terminal save operation. */
__attribute__((target("thumb"), noinline)) static void rewindRun(int count)
{
    replaying = 1;
    start(runMode);
    if (!count)
        pairZero = 0;
    for (int i = 0; i < 7; i++)
        before[i] = 0;
    for (int i = 0; i < 6; i++)
        after[i] = 0;
    for (int i = 0; i < count; i++)
        record(history[i]);
    replaying = 0;
    accepted = count;
    stimulus();
}
static int canEdit(void)
{
    return page == MEASURE || page == VERIFY || page == ZERO || page == FAILED;
}
static void box(int x, int y, int w, int h, unsigned col)
{
    fill(x - 5, y + 45, w, h, col == 0x1083 ? PANEL : KEY);
}
static void text(int x, int y, const char *s)
{
    FACE(FONT14);
    GAP(1);
    at(x - 5, y + 48, FG, s);
}
static void number(int x, int y, int n)
{
    char s[13];
    numstr(s, n, 0, 0);
    text(x, y, s);
}
__attribute__((target("thumb"), noinline)) static void coefficient(int x, unsigned bits)
{
    unsigned e = (bits >> 23) & 255;
    if (e > 146) {
        text(x, 375, "--");
        return;
    }
    int scaled = 0;
    if (e >= 106) {
        unsigned shift = 150 - e;
        uint64_t mant = (bits & 0x7fffff) | 0x800000;
        scaled = (int)((mant * 1000 + ((uint64_t)1 << (shift - 1))) >> shift);
    }
    char buf[16], *p = buf + 15;
    *p = 0;
    for (int i = 0; i < 3; i++) {
        *--p = '0' + scaled % 10;
        scaled /= 10;
    }
    *--p = '.';
    do {
        *--p = '0' + scaled % 10;
        scaled /= 10;
    } while (scaled);
    if (bits >> 31)
        *--p = '-';
    text(x, 375, p);
}
static void button(int x, int y, int w, const char *s)
{
    int on = (x == 430 && y == 82) || (x == 332 && y == 178) || (y == 277) ||
             (x == 535 && y == 219 && live.source);
    key(page ? x - 5 : x, page ? y + 45 : y, w, page ? 32 : 42, s, on);
}
static int pass(void)
{
    return absval(after[0] - 500) <= 25 && absval(after[1] - 500) <= 25 &&
           absval(after[2] + 500) <= 25 && absval(after[3]) <= 1 && absval(after[4] - 10) <= 2 &&
           absval(after[5] + 10) <= 2 && absval(after[4] + after[5]) <= 2;
}
__attribute__((target("thumb"), noinline)) static void factors(const Profile *p, int y)
{
    text(332, y, T("DC gain (ppm)", "DC масштаб ppm"));
    number(523, y, p->dcGain - 1000000);
    text(627, y, T("DC offset (mV)", "DC ноль мВ"));
    number(836, y, p->dcBias);
    text(332, y + 24, T("AC gain (ppm)", "AC масштаб ppm"));
    number(523, y + 24, p->acGain - 1000000);
    text(627, y + 24, T("AC extra offset (mV)", "AC сдвиг мВ"));
    number(836, y + 24, p->acBias);
}
__attribute__((target("thumb"), noinline)) static void drawWizard(void)
{
    box(310, 4, 644, 403, 0x1083);
    fill(325, 98, 604, 1, KEY);
    lineText(323, 64, FG, T("GEN CALIBRATION", "Калибровка генератора"));
    lineText(638, 64, PICK, "Plus");
    button(731, 10, 104, T("Screenshot", "Снимок"));
    button(844, 10, 92, T("Exit", "Выход"));
    if (page == HOME) {
        text(332, 89, T("Input", "Вход"));
        button(430, 82, 194, inputName());
        text(332, 137, T("Active profile:", "Поправка"));
        text(510, 137,
             live.source == 1   ? T("CH1", "По CH1")
             : live.source == 4 ? "CH2"
             : live.source == 5 ? "CH1+CH2"
             : live.source == 3 ? "DC EXT"
             : live.source == 2 ? T("External", "Внешняя")
                                : T("Stock", "Штатная"));
        button(332, 178, 194, "AUTO GEN");
        button(535, 178, 194, T("External DC", "Внешний DC"));
        button(738, 219, 194, resetPending ? "OK?" : T("Restore stock", "Сброс поправки"));
        if (current.p.source && current.base == base())
            button(535, 219, 194,
                   current.p.source > 0 ? T("GEN CAL: ON / OFF", "Отключить")
                                        : T("GEN CAL: OFF / ON", "Включить"));
        else {
            box(535, 219, 194, 32, 0x18e3);
            text(572, 225, T("GEN CAL: OFF", "Поправка выкл."));
        }
        button(332, 219, 194, T("Input zero", "Ноль входа"));
        button(738, 178, 194, T("EXT DC + AC", "Внешний DC + AC"));
        if (hasZero()) {
            text(332, 264, T("Input zero (mV)", "Ноль входа, мВ"));
            number(515, 264, referenceZero.p.dcBias);
        }
        factors(&live, 304);
        text(332, 375, "SysCal A/B/C");
        for (int i = 0; i < 3; i++)
            coefficient(470 + 126 * i, G(unsigned, 104 + i * 4));
        if (rejected)
            text(332, 287,
                 T("SysCal rejected: generator response missing.",
                   "SysCal отклонена. Проверьте подключение GEN."));
    } else if (page == CONFIRM) {
        key(327, 308, 194, 38, T("Cancel", "Отмена"), 0);
        if (request == 2) {
            lineText(327, 131, WARN, T("Save input zero?", "Сохранить ноль входа?"));
            text(623, 84, inputName());
            if (gen_enabled) {
                text(332, 129, T("Turn off the GEN output first.", "Сначала выключите выход GEN."));
                text(332, 166, T("Press Exit, then GEN 0 V.", "Нажмите Выход, затем GEN 0 В."));
                return;
            }
            text(332, 124, T("Disconnect probes from GEN and all circuits.",
                             "Отсоедините щупы от GEN и всех цепей."));
            text(332, 159, T("Set probes to 1x. Short each tip to its own ground clip.",
                             "Щупы 1x. Замкните каждый щуп на его общий провод."));
            text(332, 194, T("A successful result will be saved automatically.",
                             "После проверки ноль сохранится автоматически."));
        } else {
            lineText(327, 131, WARN, T("GEN output will turn on", "Включится выход GEN"));
            text(332, 129,
                 T("Disconnect the circuit under test.", "Отключите проверяемую схему от GEN."));
            if (request == 0) {
                text(332, 166, T("Connect GEN to", "Подключите GEN к"));
                text(510, 166, inputName());
                text(651, 166, T("Probe switch: 1x", "Щупы в положении 1x"));
            } else
                text(332, 166,
                     T("Connect the reference meter to GEN.", "Подключите эталонный прибор к GEN."));
            text(332, 203,
                 T("Test levels up to 1 V DC or 2 Vpp", "Уровни до 1 В по модулю или 2 В пик-пик"));
        }
        key(733, 308, 194, 38, T("Start", "Старт"), 1);
    } else if (fallback()) {
        text(332, 86, T("Check both inputs", "Проверьте оба входа"));
        text(332, 121, "CH1 (mV)");
        text(620, 121, "CH2 (mV)");
        if (validInputs & 1)
            number(450, 121, reading1);
        else
            text(450, 121, "--");
        if (validInputs & 2)
            number(738, 121, reading2);
        else
            text(738, 121, "--");
        text(332, 159, T("Restart on one input", "Повторить на одном входе"));
        if (validInputs != 2)
            button(332, 198, 194, "CH1");
        if (validInputs != 1)
            button(535, 198, 194, "CH2");
    } else if (page == FAILED && issue == 3) {
        text(332, 86, inputName());
    } else if (page == FAILED) {
        text(332, 86, failure);
        text(332, 116, T("SET / READ (mV)", "Задано / факт, мВ"));
        number(505, 116, badTarget);
        number(602, 116, badValue);
        if (failedStage == MEASURE && step == (ext == 2 ? 5 : 3) && dcCount == 3 && badTarget == 2000) {
            text(332, 156, T("SET mV", "Задано"));
            text(422, 156, T("READ mV", "Измерено"));
            text(524, 156, T("CODE 31h", "Код 31h"));
            text(650, 156, T("CODE 32h", "Код 32h"));
            for (int i = 0; i < 3; i++) {
                int y = 185 + 27 * i;
                number(332, y, (i - 1) * 1000);
                number(422, y, before[i]);
                number(524, y, dcCodes[i][0]);
                number(650, y, dcCodes[i][1]);
            }
        } else if (failedStage != ZERO) {
            text(332, 152, "DC (mV)");
            static const int16_t cmd[] = {-1000, -750, 0, 750, 1000}, ix[] = {0, 5, 1, 6, 2};
            for (int i = 0; i < 5; i++) {
                number(346 + i * 104, 182, cmd[i]);
                number(346 + i * 104, 206, before[ix[i]]);
            }
            if (ext != 2) {
                text(332, 250, T("AC HIGH / LOW (mV)", "AC верх / низ, мВ"));
                number(526, 250, before[3]);
                number(634, 250, before[4]);
            }
        }
    } else if (page == ZERO) {
        text(332, 114, T("Zeroing input", "Измерение нуля"));
        text(520, 114, inputName());
    } else if (page == CONNECT) {
        text(332, 77, T("Saved", "Сохранено"));
        text(332, 111, T("Input zero (mV)", "Ноль входа, мВ"));
        number(515, 111, chZero);
        text(595, 111, T("Fine (mV)", "Точно, мВ"));
        number(739, 111, fineZero);
        text(332, 133, T("mV/div", "мВ/дел"));
        number(393, 133, fineGain == 11 ? 5 : fineGain == 10 ? 10 : 20);
        text(332, 154, T("Remove shorts before connecting GEN.",
                         "Снимите замыкание до подключения GEN."));
        text(742, 154, inputName());
        button(332, 178, 194, "AUTO GEN");
    } else if (page == MEASURE || page == VERIFY) {
        text(332, 84,
             page == MEASURE ? T("Measure reference", "Измерение эталона")
                             : T("Verify corrected output", "Проверка поправки"));
        text(332, 109,
             square() ? ((page == MEASURE ? step == 3 : (step == 1 || step == 4))
                             ? T("Square: upper plateau", "Меандр, верхний уровень")
                             : T("Square: lower plateau", "Меандр, нижний уровень"))
                      : T("DC level", "Уровень DC"));
        text(602, 109, T("Target (mV)", "Задано, мВ"));
        number(760, 109, target());
        if (ext) {
            text(332, 141, T("Measured (mV)", "Измерено, мВ"));
            text(501, 141, negative ? "-" : "+");
            if (typed)
                number(521, 141, magnitude);
            else
                text(521, 141, "--");
            if (ext == 1) {
                text(670, 178, "CH1 (mV)");
                if (previewValid)
                    number(670, 204, preview);
                else
                    text(670, 204, "--");
            }
            const char *keys[] = {"1", "2", "3", "4",   "5", "6",
                                  "7", "8", "9", "+/-", "0", T("Del", "Стереть")};
            for (int i = 0; i < 12; i++)
                button(335 + (i % 3) * 72, 174 + (i / 3) * 36, 66, keys[i]);
        } else {
            text(332, 149, inputName());
            if (previewValid)
                number(447, 149, preview);
            else
                text(447, 149, T("Waiting for valid capture", "Ожидание захвата"));
        }
        if (!ext && haveMedian) {
            text(332, 180, T("Median (mV)", "Медиана, мВ"));
            number(458, 180, lastMedian);
        }
        if (ext)
            button(669, 277, 194, T("Accept reading", "Принять показание"));
    } else {
        text(332, 89, T("Saved", "Сохранено"));
        factors(&live, 126);
        if (ext == 2) {
            text(332, 193, "DC -500 / 0 / +500 (mV)");
            for (int i = 0; i < 3; i++)
                number(332 + i * 137, 223, after[i]);
            return;
        }
        if (!ext)
            text(332, 179, T("Median / 5", "Медиана из 5"));
        text(332, 197, T("GEN zero before / after (mV)", "Ноль GEN до и после, мВ"));
        number(641, 197, before[1]);
        number(742, 197, after[3]);
        text(332, 233, T("Checks (mV): DC +500 / High +500 / Low -500", "Проверка DC и меандра, мВ"));
        number(332, 257, after[0]);
        number(465, 257, after[1]);
        number(598, 257, after[2]);
        text(332, 282, "20 mVpp (+10 / -10 mV)");
        number(566, 282, after[4]);
        number(645, 282, after[5]);
        if (zeroUsed) {
            text(332, 312, T("Input zero (mV)", "Ноль входа, мВ"));
            number(595, 312, chZero);
        }
        if (!ext && inputMode == 2) {
            text(332, 340, T("CH1 - CH2 at 1 V/div (mV)", "CH1 - CH2 при 1 В/дел, мВ"));
            number(595, 340, pairZero);
        }
    }
    if (canEdit()) {
        if (accepted && page != FAILED)
            button(560, 353, 135, T("Back", "Назад"));
        button(706, 353, 215, T("Restart run", "Начать заново"));
    }
    if (issue && !fallback()) {
        const char *msg[] = {
            "",
            "",
            T("Enter a measured value.", "Введите показание"),
            runMode == 2 ? T("Check input shorts.", "Проверьте замыкание входов")
                         : T("Check input cable.", "Проверьте кабель GEN"),
            T("Response invalid.", "Проверьте отклик"),
            T("Card error. Check corrections after restart.",
              "Ошибка карты. После перезапуска проверьте поправки.")};
        text(332, canEdit() ? 327 : 348, msg[issue]);
    }
}
static void genKeys(void)
{
    fill(32, 358, 269, 126, PANEL);
    key(49, 369, 114, 42, T("GEN 0 V", "GEN 0 В"), !gen_enabled);
    key(170, 369, 114, 42, T("GEN On", "GEN Вкл."), gen_enabled);
    button(49, 422, 235, T("GEN CAL", "Калибровка GEN"));
}
static void genPaint(void)
{
    if (!genmenu()) {
        if (page)
            leave();
        return;
    }
    if (!page) {
        genKeys();
        return;
    }
    /* A paint can occur several times for one acquisition. Use the same
       settled sample for both the median and its preview, once per frame. */
    if (armed && ext != 2) {
        unsigned age = R(unsigned, 0x42e68cd8) - pointTime, frame = R(unsigned, 0x430606d0);
        if (ext) {
            if (age >= 200 && frame != lastFrame) {
                lastFrame = frame;
                previewValid = channel(0, &preview);
            }
        } else if (age >= 8000 && mismatch) {
            rejectResponse("CH1 / CH2 (mV)", reading1, reading2);
        } else if (age >= 8000)
            abortCal(3);
        else if (age >= 200 && frame != lastFrame) {
            lastFrame = frame;
            previewValid = sample(&preview);
            if (!previewValid)
                stable = 0;
            else if (settled(preview)) {
                haveMedian = 1;
                record(lastMedian);
            }
        }
    }
    drawWizard();
}
/* The wizard draws relative to (−5,45). A release outside the button
   must never confirm output, erase a correction or enter a nearby digit. */
static int wizardHit(int x, int y, int l, int t, int w, int h)
{
    return hit(x, y, l, t, w, h) && hit(PX(8) + 5, PX(10) - 45, l, t, w, h);
}
static int inside(int x, int y, int l, int t, int w)
{
    return wizardHit(x, y, l, t, w, 32);
}
__attribute__((target("thumb"), noinline)) static unsigned wizardTouch(void)
{
    int x = PX(4), y = PX(6);
    if (!page && !hit(x, y, 49, 369, 235, 95))
        return 0;
    if (TW(12) != 2 || absval(PX(8) - x) > 18 || absval(PX(10) - y) > 18)
        return 1;
    if (!page) {
        int on = x >= 170, left = on ? 170 : 49;
        if (hit(x, y, left, 369, 114, 42) && hit(PX(8), PX(10), left, 369, 114, 42)) {
            if (gen_enabled != (unsigned)on) {
                gen_enabled = on;
                apply();
                dirty();
            }
        } else if (y >= 422 && hit(PX(8), PX(10), 49, 422, 235, 42)) {
            resetPending = 0;
            page = HOME;
            issue = 0;
            showGenMenu(0);
        }
        return 1;
    }
    x += 5;
    y -= 45;
    if (!inside(x, y, 738, 219, 194))
        resetPending = 0;
    if (fallback()) {
        if (validInputs != 2 && inside(x, y, 332, 198, 194)) {
            chooseInput(0);
            confirm(runMode);
            return 1;
        }
        if (validInputs != 1 && inside(x, y, 535, 198, 194)) {
            chooseInput(1);
            confirm(runMode);
            return 1;
        }
    }
    if (canEdit()) {
        if (page == FAILED && inside(x, y, 706, 353, 215)) {
            confirm(runMode);
            return 1;
        }
        if (accepted && page != FAILED && inside(x, y, 560, 353, 135)) {
            rewindRun(accepted - 1);
            return 1;
        }
        if (inside(x, y, 706, 353, 215)) {
            rewindRun(0);
            return 1;
        }
    }
    if (inside(x, y, 731, 10, 104)) {
        PROC(0x4003506c)();
        return 1;
    }
    if (inside(x, y, 844, 10, 92)) {
        showGenMenu(1);
        leave();
        return 1;
    }
    if (page == CONFIRM) {
        if ((request != 2 || !gen_enabled) && wizardHit(x, y, 738, 263, 194, 38))
            start(request);
        else if (wizardHit(x, y, 332, 263, 194, 38))
            page = HOME;
    } else if (page == HOME) {
        if (inside(x, y, 430, 82, 194)) {
            chooseInput((inputMode + 1) % 3);
        } else if (inside(x, y, 332, 178, 194))
            confirm(0);
        else if (inside(x, y, 535, 178, 194))
            confirm(3);
        else if (inside(x, y, 738, 178, 194))
            confirm(1);
        else if (inside(x, y, 332, 219, 194))
            confirm(2);
        else if (inside(x, y, 535, 219, 194) && current.p.source && current.base == base()) {
            Profile switched = current.p;
            switched.source = -switched.source;
            if (save(switched)) {
                issue = 0;
                apply();
            } else
                issue = 5;
        } else if (inside(x, y, 738, 219, 194)) {
            if (!resetPending)
                resetPending = 1;
            else if (save(identity)) {
                apply();
                leave();
            } else
                issue = 5;
        }
    } else if (page == CONNECT && inside(x, y, 332, 178, 194)) {
        confirm(0);
    } else if (page == MEASURE || page == VERIFY) {
        if (ext && inside(x, y, 669, 277, 194))
            record(0);
        else if (ext && hit(x, y, 335, 174, 216, 144)) {
            int row = (y - 174) / 36, col = (x - 335) / 72;
            if (!inside(x, y, 335 + 72 * col, 174 + 36 * row, 66))
                return 1;
            int k = row * 3 + col;
            if (k == 9)
                negative = !negative;
            else if (k == 11) {
                magnitude /= 10;
                typed = magnitude != 0;
            } else if (magnitude < 1000) {
                magnitude = magnitude * 10 + (k == 10 ? 0 : k + 1);
                typed = 1;
                issue = 0;
            }
        }
    }
    return 1;
}
