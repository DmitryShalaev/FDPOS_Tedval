/* Included by monitor.inc. The native display array is written in several
   steps. Never read it from EP0 or infer freshness from changing values. */
typedef struct {
    uint32_t frame, tick, scale;
    uint16_t limit;
    uint8_t probe, ac;
    int64_t value[12]; /* MAX, MIN, AVG, RMS, VP, Vpp (uV), F (mHz),
                          T, T+, T- (ps), D+, D- (0.01 percent) */
} PwmInput;
typedef union {
    struct {
        uint32_t magic, tick, frame, flags;
        uint64_t timebase;
        PwmInput input[2];
    };
    uint64_t words[31];
} PwmReport;
_Static_assert(sizeof(PwmReport) == 248 && __builtin_offsetof(PwmReport, input) == 24,
               "DPW9 wire format");
static PwmReport pwmReports[2] __attribute__((section(".sync_data")));
static volatile unsigned pwmPosted, pwmLayout, pwmSession;
static unsigned pwmCompleted, pwmSampling;

/* Abort a partially accumulated group before a new layout, even when
   Normal must wait indefinitely for its first new trigger. */
static void resetPwm(void)
{
    ++pwmLayout;
    pwmCompleted = 0;
}

static __attribute__((noinline)) const PwmReport *readablePwm(void)
{
    unsigned slot = pwmPosted;
    __asm__ volatile ("dmb sy" ::: "memory");
    const PwmReport *r = pwmReports + slot;
    return r->magic == pwmSession + pwmLayout && !queued &&
           scopeAvailable() && !PC->frequency() ? r : 0;
}

static MONITOR void sendPwm(void)
{
    static PwmReport copy __attribute__((section(".monitor_data")));
    const PwmReport *r = readablePwm();
    for (unsigned j = 0; j < sizeof copy / 8; j++)
        copy.words[j] = r ? r->words[j] : 0;
    copy.magic = 0x39575044u; /* DPW9 */
    SEND_MONITOR(&copy, sizeof copy, sizeof copy);
}

/* The next segment clears both ready bytes at 0x40032d3c. Latch the
   indications before that happens, including DPO's free-running replay. */
static void measureSegment(void)
{
    /* A reset in the USB IRQ invalidates even a partially measured pair.
       Keep the IRQ epoch and all foreground accumulators single-writer. */
    unsigned session = pwmSession;
    if (session != pwmSampling) {
        pwmSampling = session;
        pwmCompleted = 0;
    }
    PROC(0x40034058)();
    if (EXT_ACTIVE)
        EXT_SEEN = S(unsigned, 0x7bc);
    /* Each half-word holds the last completed group size, or zero.
       The adaptive limit can change again before this frame is sent. */
    if (S(uint8_t, 0x872))
        pwmCompleted = (pwmCompleted & 0xffff0000u) | S(uint16_t, 0x86e);
    if (S(uint8_t, 0x873))
        pwmCompleted = (pwmCompleted & 0xffffu) | ((unsigned)S(uint16_t, 0x870) << 16);
}

static METER void publishPwm(unsigned active, unsigned meterFlags)
{
    unsigned prev = pwmPosted;
    const PwmReport *old = &pwmReports[prev];
    PwmReport *r = &pwmReports[prev ^ 1];
    unsigned frame = FRAME;
    unsigned flags = (!!S(uint8_t, 0x3e)) | (!!S(uint8_t, 0x102) << 1) |
                     ((meterFlags & 8) << 1) | ((active && (meterFlags & 64)) << 5) |
                     (!!S(uint8_t, 0x28) << 6) | (!!S(uint8_t, 0x652) << 7) |
                     ((meterFlags & 32) << 3);
    unsigned session = pwmSession;
    r->magic = session + pwmLayout; /* private generation, never sent */
    r->tick = lastTick();
    r->frame = frame;
    r->timebase = S(uint64_t, 0x590);
    unsigned ready = session == pwmSampling && frame != old->frame ? pwmCompleted : 0;
    unsigned keep = old->magic == r->magic && old->timebase == r->timebase ? old->flags : 0;
    unsigned enabled = (flags & 0xe0) == 0x20 ? flags & 3 : 0;
    for (unsigned k = 0; k < 2; k++) {
        PwmInput *v = &r->input[k];
        const PwmInput *last = &old->input[k];
        unsigned scale = S(unsigned, 0x50 + 192 * k);
        unsigned probe = S(uint8_t, 0x40 + 196 * k);
        unsigned ac = S(uint8_t, 0x3f + 196 * k);
        unsigned fresh = (uint16_t)(ready >> (16 * k));
        if (!(enabled & (1u << k)) || (!fresh &&
            (!(keep & (4u << k)) || scale != last->scale || probe != last->probe || ac != last->ac))) {
            *v = (PwmInput){0};
            continue;
        }
        flags |= 4u << k;
        v->scale = scale;
        v->probe = probe;
        v->ac = ac;
        v->frame = fresh ? frame : last->frame;
        v->tick = fresh ? r->tick : last->tick;
        v->limit = fresh ? fresh : last->limit;
        const volatile int64_t *src = fresh ? (volatile int64_t *)(0x40545810u + 96 * k) : last->value;
        for (unsigned j = 0; j < 12; j++)
            v->value[j] = src[j];
    }
    pwmCompleted = 0;
    r->flags = flags;
    __asm__ volatile ("dmb sy" ::: "memory");
    pwmPosted = prev ^ 1;
}
