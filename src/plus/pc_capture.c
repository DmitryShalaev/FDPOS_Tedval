/* FNIRSI 20250619 / Tedval. All acquisition and GEN changes happen on
 * the scope thread. The USB interrupt never programs the front end. */
#include "pc_capture.h"
#include "api.h"

#define AT(t, a) (*(volatile t *)(uintptr_t)(a))
#define S(t, o) AT(t, 0x40544e68u + (o))
#define B(o) S(uint8_t, o)
#define H(o) S(uint16_t, o)
#define W(o) S(uint32_t, o)
#define Q(o) S(uint64_t, o)
#define G(t, o) AT(t, 0x42e42880u + (o))
#define CALL(p) ((void (*)(void))(uintptr_t)(p))()
#define CLOCK_MS AT(uint32_t, 0x42e68cd8u)
#define SEQUENCE AT(uint32_t, 0x430606d0u)
#define BUSY AT(uint8_t, 0x42e68bc7u)

enum { INTERNAL = 1, EXTERNAL = 2, CAPACITY = 201000 };

/* RUN, CH1 and CH2 enabled with DC coupling, AUTO rising edge on CH1,
 * full records even on the 50 ms/div row, one segment, no zoom, normal
 * resolution. Keep the two user-selected probe factors independent. */
static const uint16_t fields[] = {
    0x3c, 0x3e, 0x3f, 0x102, 0x103, 0x274, 0x275, 0x27a, 0x27b, 0x27c,
    0x284, 0x2a9, 0x2aa, 0x54f, 0x652, 0x660, 0x41, 0x105, 0x46, 0x10a
};
static const uint8_t defaults[] = {
    0, 1, 0, 1, 0, 1, 1, 0, 0, 0, 0, 34, 0, 1, 0, 0, 4, 4, 0, 0
};
_Static_assert(sizeof fields / sizeof *fields == sizeof defaults, "scope fields");

static struct {
    uint64_t pan;
    uint32_t zero[2], zoom[2], gen[4];
    uint16_t level, averages[2];
    uint8_t values[sizeof defaults], tb, wave, frozen;
} saved;
static struct {
    uint32_t hz, vpp, frame, start_ms, settle_ms, last_ms;
    int32_t offset;
    uint8_t mode, tb, skip, ready, adjustments, repeat, widened, level_set;
} point;

int pc_active(void)
{
    return point.mode != 0;
}

static void apply_scope(uint8_t tb, uint64_t pan)
{
    B(0x3c) = 0; /* STOP would clamp the requested timebase to the last record. */
    ((void (*)(unsigned))0x4003be50u)(tb);
    Q(0x570) = pan;
    CALL(0x4004a608); /* Recompute both probe-scaled ranges before timing setup. */
    CALL(0x4003e708); /* Native timing, front end and FPGA configuration. */
}

/* STOP and the last trigger visible in Normal/Single own both display
 * arrays. Restore all history slots, not just segment zero. Keep the
 * clock, IRQ fields, storage state, hardware shadows and FRAME live. */
static void preserve_record(unsigned restore)
{
    static const struct { uint32_t address, bytes; } ranges[] = {
        {0x40544e68u + 0x28, 0x5f0 - 0x28},   /* capture geometry and committed timebase */
        {0x40544e68u + 0x868, 0xbb0 - 0x868}, /* sums, completed values, limits */
        {0x40076f34u, 16},                     /* gain and zero for each bank */
        {PC_CH1, 2 * (PC_CH2 - PC_CH1)}
    };
    _Static_assert(PC_FROZEN + (0x5f0-0x28) + (0xbb0-0x868) + 16 +
                   2*(PC_CH2-PC_CH1) <= EVENT_DATA, "frozen PC record overlaps segments");
    uint32_t p = PC_FROZEN;
    for (unsigned i = 0; i < sizeof ranges / sizeof *ranges; i++) {
        uint32_t a = ranges[i].address, n = ranges[i].bytes;
        ((void (*)(uint32_t, uint32_t, unsigned))0x40035724u)(
            restore ? a : p, restore ? p : a, n);
        p += n;
    }
}

static void start(uint32_t external)
{
    point.mode = external ? EXTERNAL : INTERNAL;
    saved.frozen = B(0x3c) || B(0x27a);
    if (saved.frozen)
        preserve_record(0);
    if (!external) {
        saved.wave = G(uint8_t, -2);
        for (unsigned i = 0; i < 4; ++i)
            saved.gen[i] = G(uint32_t, 4 * i);
    }
    saved.pan = Q(0x570);
    saved.tb = B(0x588);
    saved.level = H(0x27e);
    saved.averages[0] = H(0x86e);
    saved.averages[1] = H(0x870);
    for (unsigned i = 0; i < sizeof defaults; ++i) {
        saved.values[i] = B(fields[i]);
        B(fields[i]) = defaults[i];
    }
    H(0x27e) = H(0xe);
    for (unsigned k = 0; k < 2; ++k) {
        unsigned off = 192 * k;
        saved.zero[k] = W(off + 0x60);
        saved.zoom[k] = W(off + 0xe0);
        W(off + 0x60) = H(0xe);
        W(off + 0xe0) = 32;
    }
}

void pc_end(void)
{
    if (!point.mode)
        return;
    if (point.mode == INTERNAL) {
        gen_enabled = 0;
        G(uint8_t, -2) = saved.wave;
        for (unsigned i = 0; i < 4; ++i)
            G(uint32_t, 4 * i) = saved.gen[i];
        CALL(0x4004d18c); /* Rebuild the previous waveform with output disabled. */
    }
    for (unsigned i = 0; i < sizeof defaults; ++i)
        B(fields[i]) = saved.values[i];
    H(0x27e) = saved.level;
    W(0x60) = saved.zero[0];
    W(0x120) = saved.zero[1];
    apply_scope(saved.tb, saved.pan);
    Q(0x570) = saved.pan;
    W(0x60) = saved.zero[0];
    W(0x120) = saved.zero[1];
    W(0xe0) = saved.zoom[0];
    W(0x1a0) = saved.zoom[1];
    H(0x86e) = saved.averages[0];
    H(0x870) = saved.averages[1];
    B(0x3c) = saved.values[0];
    if (saved.frozen)
        preserve_record(1);
    point.mode = 0;
    point.ready = 0;
    CALL(0x4003cdc0);
}

static int fail(int reason)
{
    pc_end();
    return reason;
}

static int wait_frame(unsigned settle_ms, unsigned skip)
{
    point.ready = 0;
    point.frame = SEQUENCE;
    point.last_ms = point.start_ms = CLOCK_MS;
    point.settle_ms = settle_ms;
    point.skip = skip;
    point.repeat = !skip;
    point.widened = 0;
    point.adjustments = 0;
    return PC_CAPTURE_WAIT;
}

int pc_next(void)
{
    if (!point.mode || !point.ready)
        return fail(PC_CAPTURE_MODE);
    return wait_frame(0, 0);
}

/* Native GEN limits at 0x4004cf34. Reserve both peaks symmetrically and
 * round an odd Vpp outward so a half-mV peak cannot exceed a rail. */
struct pc_limits pc_gen_limits(uint32_t vpp_mv)
{
    int32_t hi = G(int32_t, 40), lo = G(int32_t, 44);
    int32_t vpp = G(int32_t, 28), offset = G(int32_t, 32);
    if (hi <= 0 || lo >= 0 || vpp <= 0 || offset < 0 || vpp_mv > 5000)
        return (struct pc_limits){0, 0};
    int32_t rail = hi > 3000 ? 3000 : hi;
    if (lo > -rail)
        rail = -lo;
    if (vpp > 5000)
        vpp = 5000;
    if (vpp > 2 * rail)
        vpp = 2 * rail;
    if (offset > 2500)
        offset = 2500;
    int32_t headroom = rail - (int32_t)((vpp_mv + 1) / 2);
    if (offset > headroom)
        offset = headroom > 0 ? headroom : 0;
    return (struct pc_limits){offset, vpp};
}

int pc_gen_valid(uint32_t vpp_mv, int32_t offset_mv)
{
    if (!vpp_mv)
        return offset_mv == 0;
    struct pc_limits limits = pc_gen_limits(vpp_mv);
    return vpp_mv >= 10 && vpp_mv <= limits.max_vpp &&
           offset_mv >= -limits.max_offset && offset_mv <= limits.max_offset;
}

int pc_point(uint32_t hz, uint32_t vpp_mv, uint32_t settle_ms, int32_t offset_mv)
{
    unsigned external = !vpp_mv;
    if (hz < 10 || hz > 30000000 || settle_ms > 60000 || (external && offset_mv))
        return fail(PC_CAPTURE_INVALID);
    if (BUSY || B(0x665) || B(0x40) > 2 || B(0x104) > 2 ||
        (point.mode && point.mode != external + 1))
        return fail(PC_CAPTURE_MODE);
    if (!external && (hz > G(uint32_t, 24) || !pc_gen_valid(vpp_mv, offset_mv)))
        return fail(PC_CAPTURE_GEN);

    /* Target at least eight periods, or five at 10 Hz. Rows 17..33
     * have a physical two-channel rate without digital interpolation. */
    unsigned tb = 17;
    while (tb < 33 && Q(0xbd0 + tb * 8) * H(0x1e) * hz < 8000000000000ULL)
        ++tb;
    if (!Q(0xbd0 + tb * 8) || !H(0x1e) || tb < B(0x2a8) || tb > B(0x2a7))
        return fail(PC_CAPTURE_MODE);
    if (!point.mode)
        start(external);
    if (point.offset && !offset_mv)
        H(0x27e) = H(0xe); /* Return to electrical zero within a mixed sweep. */
    point.level_set = 0;
    point.hz = hz;
    point.vpp = vpp_mv;
    point.offset = offset_mv;
    point.tb = tb;
    if (!external) {
        /* The foreground owns GEN throughout this sweep. Use the same
         * manual output gate as the GEN panel, never the SysCal byte. */
        G(uint8_t, -2) = 0;
        G(uint32_t, 0) = hz;
        G(uint32_t, 4) = vpp_mv;
        G(int32_t, 8) = offset_mv;
        G(uint32_t, 12) = 500;
        if (pc_cancelled())
            return PC_CAPTURE_WAIT;
        gen_enabled = 1;
        CALL(0x4004d18c);
        if (!gen_enabled || OSC->failed[1] ||
            G(uint32_t, 0) != hz || G(uint32_t, 4) != vpp_mv || G(int32_t, 8) != offset_mv ||
            G(uint8_t, -2) || BUSY || !pc_gen_valid(vpp_mv, offset_mv))
            return fail(PC_CAPTURE_GEN);
        /* A USB stop/reset can interrupt the native waveform builder. */
        if (pc_cancelled())
            return PC_CAPTURE_WAIT;
    }
    apply_scope(tb, 0);
    return wait_frame(settle_ms, 1);
}

/* Only segment zero owns the calibration snapshot. The 0x5xx fields
 * are committed by runtime_state_commit_copy after acquisition. */
static int describe(struct pc_frame *out)
{
    uint32_t start = W(0x2c4), count = W(0x454), step = W(0x5d4);
    uint64_t rate = Q(0x5a8);
    if (start >= CAPACITY || !count || count > CAPACITY - start ||
        !step || step > 50 || !rate || rate > 19000000000000ULL ||
        B(0x28) || B(0x29) || B(0x652) || !B(0x3e) || !B(0x102) ||
        W(0xe0) != 32 || W(0x1a0) != 32 || W(0x1bc) != 6 || W(0x264) != 6 ||
        W(0x1c0) != 64 || W(0x268) != 64 || !H(0x20))
        return 0;
    out->sequence = SEQUENCE;
    out->start = start;
    out->count = count;
    out->step = step;
    out->rate_mhz = rate;
    out->ydiv = H(0x20);
    out->q = 64;
    for (unsigned k = 0; k < 2; ++k) {
        out->gain_uv[k] = AT(uint32_t, 0x40076f34u + 8 * k);
        out->zero[k] = AT(int32_t, 0x40076f38u + 8 * k);
        if (!out->gain_uv[k] || out->gain_uv[k] > 2000000000u)
            return 0;
    }
    return 1;
}

int pc_frame(struct pc_frame *out)
{
    if (!out || (point.mode && (!point.ready || point.frame != SEQUENCE)))
        return 0;
    return describe(out);
}

/* The generator bias is not the voltage at the ADC. Use CH1's measured
 * midpoint in the same upward-positive Q6 coordinates as the FPGA. Hold
 * the level through repeats and ignore small jitter between frequencies. */
static int follow_bias(unsigned lo, unsigned hi)
{
    if (!point.offset || point.level_set || !lo || hi > 32191 || hi - lo < 129)
        return 0;
    point.level_set = 1;
    unsigned level = (lo + hi + 64) >> 7;
    unsigned old = H(0x27e);
    if (old + 2 >= level && level + 2 >= old && lo < old * 64 && old * 64 < hi)
        return 0;
    H(0x27e) = level;
    return 1;
}

/* Inspect the actual fresh segment, not the previous display statistics.
 * Use peak distance from electrical zero so a DC component cannot drive
 * the input into clipping when AC amplitude alone is small. */
static int range(const struct pc_frame *f, unsigned k)
{
    const volatile uint16_t *samples = (const volatile uint16_t *)(k ? PC_CH2 : PC_CH1);
    unsigned lo = 65535, hi = 0;
    for (unsigned i = f->start; i < f->start + f->count; ++i) {
        unsigned v = samples[i];
        if (v < lo)
            lo = v;
        if (v > hi)
            hi = v;
    }
    unsigned mid = H(0xe) * 64;
    unsigned peak = (lo < mid) ? mid - lo : 0;
    if (hi > mid + peak)
        peak = hi - mid;
    unsigned off = k ? 0x105 : 0x41;
    unsigned gain = B(off);
    if (peak * 5 > mid * 4 && gain) {
        /* Once this input needed more headroom, don't immediately retry
         * the smaller range. Noise near a 2.5x step could oscillate. */
        point.widened |= 1u << k;
        B(off) = gain - 1;
    } else if (peak * 10 < mid * 3 && gain < 11 && !(point.widened & (1u << k))) {
        /* 1-2-5 range ladder. Only skip an intermediate range when even
           its largest possible gain would still be below 30% of full
           scale. Keep both post-switch captures and all repeat frames. */
        unsigned jump = peak * 100 < mid * 6 ? 3 : peak * 100 < mid * 12 ? 2 : 1;
        B(off) = gain + jump > 11 ? 11 : gain + jump;
    } else
        return !k && follow_bias(lo, hi);
    if (!k)
        point.level_set = 0;
    return 1;
}

int pc_poll(void)
{
    if (!point.mode)
        return PC_CAPTURE_WAIT;
    if (point.mode == INTERNAL && (!gen_enabled || G(uint8_t, -2) ||
        G(uint32_t, 0) != point.hz || G(uint32_t, 4) != point.vpp || G(int32_t, 8) != point.offset))
        return fail(PC_CAPTURE_GEN);
    if (B(0x3c) || B(0x27a) || B(0x588) != point.tb || B(0x3f) || B(0x103))
        return fail(PC_CAPTURE_MODE);
    if (point.ready)
        return PC_CAPTURE_READY;
    uint32_t now = CLOCK_MS, elapsed = now - point.start_ms;
    if (elapsed > point.settle_ms + 18000 || now - point.last_ms > 5000)
        return fail(PC_CAPTURE_TIMEOUT);
    if (point.frame == SEQUENCE)
        return PC_CAPTURE_WAIT;
    point.frame = SEQUENCE;
    point.last_ms = now;
    if (elapsed < point.settle_ms)
        return PC_CAPTURE_WAIT;
    if (point.skip) {
        point.skip = 0;
        return PC_CAPTURE_WAIT;
    }
    struct pc_frame f;
    /* A raw PC sweep must carry physical samples. Fail closed if a
     * timebase change left a resampled grid or stale committed timing. */
    if (!describe(&f) || B(0x5b0) != point.tb || f.rate_mhz != Q(0x538) ||
        f.count < 128 * f.step ||
        f.rate_mhz < (uint64_t)point.hz * 4000 * f.step ||
        (uint64_t)f.count * point.hz * 1000 < 3 * f.rate_mhz)
        return fail(PC_CAPTURE_DATA);
    /* A repeat must preserve the transfer function of both input ranges. */
    int changed = 0;
    if (!point.repeat) {
        changed = range(&f, 0);
        changed |= range(&f, 1);
    }
    if (changed) {
        if (++point.adjustments > 14)
            return fail(PC_CAPTURE_DATA);
        apply_scope(point.tb, 0);
        point.skip = 1;
        return PC_CAPTURE_WAIT;
    }
    point.ready = 1;
    return PC_CAPTURE_READY;
}
