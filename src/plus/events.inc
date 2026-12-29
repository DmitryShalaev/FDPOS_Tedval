/* DSE1. Read the FPGA's *existing* per-bank status and both physical
   ADC streams. There are no new FPGA writes, extra arms or clock changes.
   The report distinguishes a latched edge from a bank accepted for DPO.
   Only frame-local durations have a sample clock. Ring addresses are
   positions, not timestamps. */
#define EVENT __attribute__((section(".aux_code"), noinline))
enum {
    BANKS = 24, TRACE_POINTS = 256,
    PAGE_WORDS = 201000, PAGE_STRIDE = 0x64000,
    SAVE_WORDS = 2*51000, SAVE_STRIDE = 0x32000, BLOCK_WORDS = 2040,
    EDGE_LATCH = 1, EDGE_KEPT = 2, SAT1 = 4, SAT2 = 8, QUIET = 16,
    SHORT_SPAN = 32, HIGH_SPAN = 64, INVALID_BANK = 128, NO_INPUT = 256
};
typedef struct {
    uint16_t ring, flags, lo[2], hi[2], pulses, violations;
    uint32_t high, low, crossing;  /* unsigned Q16.16 ADC intervals */
    uint16_t start, mid;
} BankInfo;
typedef struct {
    uint32_t magic, sequence, frame;
    uint16_t index, size;
    BankInfo info;
    uint16_t trace[2][TRACE_POINTS];  /* converted Q6, never interpolated */
} Preview;
typedef struct {
    uint32_t magic, sequence, frame, tick, epoch, threshold;
    uint64_t rate, division;          /* physical mHz, ps/div */
    uint32_t samples, scale[2];
    int32_t zero[2];
    uint16_t ydiv, unit;
    uint8_t mode, channel, enabled, state;
    uint8_t requested, captured, accepted, best;
    uint32_t latched, kept, pulses, violations, high, low, clipped, invalid;
    uint32_t frames, total, savedSequence, savedFrame, savedWidth;
    uint8_t savedIndex, savedFlags;
    uint16_t ringSize;
    BankInfo bank[BANKS];
} EventReport;
_Static_assert(sizeof(BankInfo) == 32 && sizeof(Preview) == 1072 &&
               __builtin_offsetof(EventReport, bank) == 128 && sizeof(EventReport) == 896, "DSE1 ABI");
typedef struct {
    uint32_t magic, sequence, frame;  /* DBC1, captured page or sticky bank */
    uint16_t value, count;
    uint16_t data[BLOCK_WORDS];
} BankBlock;
typedef struct {
    EventReport report;
    Preview saved;
    uint16_t *stream, *sticky;
    unsigned stride;                 /* per enabled input, in words */
} EventPage;
typedef struct {
    /* IRQ pins the page selected by the latest DSE1 request until the
       next request. The foreground always has one free page, even while
       USB reads a slower stream of individual segment previews. */
    EventPage *volatile published, *volatile held, *work;
    unsigned mode, limit, epoch, changed, limitQ;
    volatile unsigned once;          /* only the local ACQ button can arm */
    unsigned showSaved;              /* 0 hidden, 1 minimum, 2+i current bank */
    unsigned layout[20];
    EventReport transmit;
    Preview preview;
    BankBlock block;
    EventPage pages[3];
    Preview local;                   /* foreground only, never pinned or sent by EP0 */
} EventState;
#define EVENTS ((EventState *)0x43be2000u)
_Static_assert(sizeof(BankBlock) == 4096 && sizeof(EventState) <= PC_FROZEN - 0x43be2000u &&
               2*PAGE_WORDS <= PAGE_STRIDE && EVENT_DATA + 3*PAGE_STRIDE <= EVENT_STICKY &&
               2*SAVE_WORDS <= SAVE_STRIDE && EVENT_STICKY + 3*SAVE_STRIDE <= 0x43e96000u,
               "segment RAM");

static inline unsigned shortest(unsigned a, unsigned b)
{
    return a && (!b || a < b) ? a : b;
}

static inline unsigned saturatedAdd(unsigned a, unsigned b)
{
    return a + b < a ? ~0u : a + b;
}

static inline void eventCopy(void *dst, const void *src, unsigned bytes)
{
    ((void (*)(void *, const void *, unsigned))0x40035728u)(dst, src, bytes / 2);
}

static inline unsigned bankWords(const EventPage *page)
{
    return page->stride << (page->report.enabled == 3);
}

static EVENT void eventReset(unsigned mode, unsigned ns)
{
    EventState *s = EVENTS;
    s->once = 0;
    s->showSaved = 0;
    s->published = 0;
    s->mode = mode;
    s->limit = ns;
    s->work = 0;
    s->changed = 1;
    EXT_ACTIVE = (EXT_ACTIVE & ~2u) | (!!mode << 1);
}

static EVENT void eventInit(unsigned mode, unsigned ns)
{
    /* Large data pages are never accessible until separately initialized. */
    __builtin_memset(EVENTS, 0, __builtin_offsetof(EventState, transmit));
    eventReset(mode, ns);
}

static __attribute__((noinline, section(".trigger_steps"))) int movedTrigger(int now, int expected)
{
    return now != expected && now != clamp(expected, 4, 499);
}

enum { LAYOUT_DISPLAY = 2 };
/* Sum only the deltas written by triMatch. Subtracting them in unsigned
   arithmetic leaves every external pan visible, including a return to
   zero or a manual move immediately followed by another match. */
static volatile uint64_t triAutoShift __attribute__((section(".aux_data")));
static EVENT unsigned changedLayout(unsigned *previous, unsigned samples, int update)
{
    /* Historical reports survive cancellation. Do not label a partially
       overwritten STOP buffer with the last completed group's values. */
    if (update != 1 && partialDpo && S(uint8_t, 0x3c))
        return 1;
    uint64_t pan = S(uint64_t, 0x570);
    unsigned tri = TRIG(0);
    if (tri) {
        pan -= triAutoShift;
        /* Mode 1..6, time step 1..512, count 1..255, unit 0..4. */
        tri |= (TRIG(1) << 3) | (TRIG(2) << 13) | (TRIG(7) << 21);
    }
    unsigned layout[] = {
        S(uint8_t, 0x588), S(uint8_t, 0x660), S(uint16_t, 0x27a), S(uint8_t, 0x27c),
        /* Bandwidth changes both the extrema and the crossing times.
           Pack it above probe and gain without moving the STOP fields. */
        S(uint16_t, 0x3e), S(uint16_t, 0x40) | (S(uint8_t, 0x46) << 16),
        S(uint16_t, 0x102), S(uint16_t, 0x104) | (S(uint8_t, 0x10a) << 16),
        samples, S(unsigned, 0x50), S(unsigned, 0x110), S(unsigned, 0x60), S(unsigned, 0x120),
        S(uint16_t, 0x27e), S(uint8_t, 0x70d), tri, (unsigned)pan, (unsigned)(pan >> 32),
        S(unsigned, 0x538), S(unsigned, 0x53c)
    };
    _Static_assert(sizeof layout == sizeof EVENTS->layout, "measurement settings");
    if (update == LAYOUT_DISPLAY && S(uint8_t, 0x3c)) {
        /* A STOP drag only translates an already measured physical bank.
           T follows its source. A short centre tap also recentres time
           and may clamp T to the edge of the grid. A separately adjusted
           threshold must still invalidate the annotation. */
        unsigned k = layout[3];
        if (k < 2) {
            int t = (int16_t)previous[13] + (int16_t)layout[11+k] - (int16_t)previous[11+k];
            int now = (int16_t)layout[13];
            if (movedTrigger(now, t))
                return 1;
            layout[13] = previous[13];
        }
        layout[11] = previous[11];
        layout[12] = previous[12];
        layout[16] = previous[16];
        layout[17] = previous[17];
    }
    unsigned changed = 0;
    for (unsigned i = 0; i < sizeof layout / sizeof *layout; i++) {
        changed |= layout[i] != previous[i];
        if (update == 1) previous[i] = layout[i];
    }
    return changed;
}

static EVENT EventPage *beginEvents(void)
{
    EventState *s = EVENTS;
    EventPage *a = s->published, *b = s->held, *next = s->pages;
    while (next == a || next == b)
        ++next;
    EventReport *r = &next->report;
    *r = (EventReport){0};
    r->magic = 0x31455344u;           /* DSE1 */
    r->samples = S(unsigned, 0x2b0);
    if (changedLayout(s->layout, r->samples, 1) || s->changed) {
        ++s->epoch;
        s->changed = 0;
    }
    r->epoch = s->epoch;
    r->threshold = s->limit;
    r->rate = S(uint64_t, 0x538);
    r->division = S(uint64_t, 0x590);
    r->unit = S(unsigned, 0x1c0);
    r->ydiv = S(uint16_t, 0x20);
    r->ringSize = S(unsigned, 0x520);
    r->mode = s->mode;
    r->channel = s->mode == 3 ? S(uint8_t, 0x27c) : s->mode - 1;
    if (r->channel > 1)
        r->channel = 0;
    /* Compute the threshold in the same fixed-point units as widths
       without narrowing the physical clock in mHz to 32 bits. */
    double rate = (unsigned)(r->rate >> 32) * .004294967296 + (unsigned)r->rate * 1e-12;
    double limit = r->threshold * rate * 65536;
    s->limitQ = limit >= 4294967295.0 ? ~0u : (unsigned)(limit + .5);
    for (unsigned k = 0; k < 2; k++) {
        r->scale[k] = S(unsigned, 0x50 + 192*k);
        r->zero[k] = S(int32_t, 0x60 + 192*k);
        r->enabled |= !!S(uint8_t, 0x3e + 196*k) << k;
    }
    r->requested = requestedDpo;
    r->best = r->savedIndex = 255;
    /* A standard full frame uses at most 190016 words across all active
       inputs. For unknown larger geometries still provide bounded DTR1
       previews. Exclude both the published and the USB-pinned page. */
    next->stream = (uint16_t *)(EVENT_DATA + (next-s->pages)*PAGE_STRIDE);
    next->sticky = 0;
    next->stride = r->samples <= 51000 && r->samples*r->requested*(1+(r->enabled == 3)) <= PAGE_WORDS
                 ? r->samples : TRACE_POINTS;
    s->work = next;
    return next;
}

/* Return the 50% crossing preceding the hysteresis confirmation.
   Search back only within the current transition. The two endpoints
   bracket mid and differ by at least one Q6 unit. */
static inline unsigned crossingQ(const uint16_t *p, unsigned j, unsigned mid, int rising)
{
    if (rising)
        while (j && p[j-1] >= mid) --j;
    else
        while (j && p[j-1] <= mid) --j;
    if (!j)
        return 0;
    unsigned a = p[j-1], b = p[j];
    unsigned numerator = rising ? mid-a : a-mid;
    unsigned denominator = rising ? b-a : a-b;
    return ((j-1) << 16) + ((numerator << 16) + denominator/2) / denominator;
}

/* Calibrated, non-clipped Q6 codes are below 32768. Adding a bias in
   each 16-bit lane cannot carry into its neighbour. Each top bit then
   tests sample >= threshold. Skip eight samples only when *none* can
   confirm the edge, so single-sample glitches remain visible. */
typedef uint32_t SamplePair __attribute__((may_alias));
static inline __attribute__((always_inline)) unsigned nextEdge(
    const uint16_t *p, unsigned j, unsigned n, unsigned threshold, int rising)
{
    if (rising ? p[j] >= threshold : p[j] <= threshold)
        return j;
    if ((uintptr_t)(p+j) & 2) ++j;
    unsigned bias = (32768u - threshold - !rising) * 65537u;
    while (n - j >= 8) {
        const SamplePair *q = (const SamplePair *)(p+j);
        unsigned a = q[0]+bias, b = q[1]+bias, c = q[2]+bias, d = q[3]+bias;
        unsigned hit = rising ? (a | b | c | d) : ~(a & b & c & d);
        if (hit & 0x80008000u) break;
        j += 8;
    }
    while (j < n && (rising ? p[j] < threshold : p[j] > threshold)) ++j;
    return j;
}

static EVENT __attribute__((optimize("O2"))) void scanEdges(
    BankInfo *__restrict v, const uint16_t *__restrict p, unsigned n, unsigned k)
{
    unsigned lo = v->lo[k], hi = v->hi[k];
    if (hi < lo + 8*64) {
        v->flags |= QUIET;
        return;
    }
    unsigned mid = (hi + lo + 1) / 2;
    v->mid = mid;
    unsigned h = (hi - lo + 9) / 10;
    if (h < 2*64) h = 2*64;
    unsigned low = mid-h, high = mid+h;
    unsigned j = 0, prev = ~0u, best = ~0u, limit = EVENTS->limitQ;
    unsigned pos = ~0u, neg = ~0u, count = 0, violations = 0;
    while (j < n && (unsigned)p[j] - low - 1 < high - low - 1) j++;
    if (j == n)
        return;
    unsigned rising = p[j] <= low;
    for (++j; j < n; ++j) {
        if (rising)
            j = nextEdge(p, j, n, high, 1);
        else
            j = nextEdge(p, j, n, low, 0);
        if (j == n)
            break;
        unsigned now = crossingQ(p, j, mid, rising);
        if (prev != ~0u) {
            unsigned width = now - prev;
            ++count;
            violations += width < limit;
            if (rising) {
                if (width < neg) neg = width;
            } else if (width < pos) pos = width;
            if (width < best) {
                best = width;
                v->crossing = prev;
                v->flags = (v->flags & ~HIGH_SPAN) | (!rising ? HIGH_SPAN : 0);
            }
        }
        prev = now;
        rising ^= 1;
    }
    v->pulses = count;
    v->violations = violations;
    if (pos != ~0u) v->high = pos;
    if (neg != ~0u) v->low = neg;
    if (best < 4u*65536)
        v->flags |= SHORT_SPAN;
}

static const uint16_t *physicalInput(unsigned k, unsigned n);
static EVENT void observeBank(void)
{
    unsigned i = capturedDpo;
    EventPage *page = i ? EVENTS->work : beginEvents();
    if (!page || i >= BANKS)
        return;
    EventReport *r = &page->report;
    if (r->captured != i)
        return;
    BankInfo *v = r->bank + i;
    ++r->captured;
    v->ring = S(unsigned, 0x290);
    if (S(uint8_t, 0x279)) {
        r->latched |= 1u << i;
        v->flags |= EDGE_LATCH;
    }
    const uint16_t *p[2];
    unsigned n = r->samples, ch = r->channel;
    /* 0x40032a58 finds exact word extrema in the central n real ADC
       samples on *each* input. That width precedes the 1..40x expansion
       and can exceed the LCD span. No guard margins are included. */
    if (!r->enabled || !r->rate || r->rate > 1000000000000ull ||
        r->unit != 64 || !r->ydiv || !r->ringSize || r->ringSize > 8192 ||
        S(unsigned, 0x290) >= r->ringSize)
        goto invalid;
    for (unsigned k = 0; k < 2; k++) {
        p[k] = 0;
        if (!(r->enabled & (1u << k)))
            continue;
        p[k] = physicalInput(k, n);
        if (!p[k])
            goto invalid;
        unsigned hi = S(unsigned, 0xb60 + k*40), lo = S(unsigned, 0xb64 + k*40);
        if (hi > 65535 || lo > hi)
            goto invalid;
        v->lo[k] = lo;
        v->hi[k] = hi;
        if (!lo || hi >= 503*64)
            v->flags |= SAT1 << k;
    }
    if (!p[ch])
        v->flags |= NO_INPUT;
    else if (v->flags & (SAT1 << ch))
        r->clipped |= 1u << i;
    else
        scanEdges(v, p[ch], n, ch);
    r->pulses += v->pulses;
    r->violations += v->violations;
    unsigned width = shortest(v->high, v->low);
    unsigned best = shortest(r->high, r->low);
    if (width && (!best || width < best))
        r->best = i;
    r->high = shortest(r->high, v->high);
    r->low = shortest(r->low, v->low);
    /* Keep an unmodified, paired ADC interval around the shortest pulse.
       If it cannot fit, keep the leading edge and its preceding baseline. */
    unsigned center = width ? (v->crossing >> 16) + (width >> 17) : n/2;
    if (width >= (TRACE_POINTS - 8u)*65536)
        center = (v->crossing >> 16) + TRACE_POINTS/4;
    if (center < TRACE_POINTS/2)
        center = TRACE_POINTS/2;
    if (center > n - TRACE_POINTS/2)
        center = n - TRACE_POINTS/2;
    v->start = center - TRACE_POINTS/2;
    unsigned start = page->stride == n ? 0 : v->start;
    uint16_t *dst = page->stream + i*bankWords(page);
    for (unsigned k = 0; k < 2; ++k)
        if (p[k]) {
            eventCopy(dst, p[k]+start, page->stride*2);
            dst += page->stride;
        }
    return;
invalid:
    v->flags |= INVALID_BANK;
    r->invalid |= 1u << i;
}

/* Materialize only the requested 256-point window. The two samples of
   a pair always have the same physical index even with a disabled input. */
static EVENT void eventPreview(Preview *t, const EventPage *page, unsigned i)
{
    const EventReport *r = &page->report;
    t->magic = 0x31525444u;  /* DTR1 */
    t->sequence = r->sequence;
    t->frame = r->frame;
    t->index = i;
    t->size = TRACE_POINTS;
    t->info = r->bank[i];
    unsigned start = page->stride == r->samples ? t->info.start : 0;
    const uint16_t *src = page->stream + i*bankWords(page) + start;
    for (unsigned k = 0; k < 2; ++k) {
        if (r->enabled & (1u << k)) {
            eventCopy(t->trace[k], src, sizeof t->trace[k]);
            src += page->stride;
        } else
            __builtin_memset(t->trace[k], 0, sizeof t->trace[k]);
    }
}

/* Preserve the entire shortest bank. Copy it once on a new minimum, then
   retain its address until it is no longer visible to either reader. */
static EVENT void retainBank(EventPage *page, const EventPage *old, unsigned i)
{
    eventPreview(&page->saved, page, i);
    if (page->stride != page->report.samples)
        return;
    EventPage *held = EVENTS->held;
    uintptr_t dst = EVENT_STICKY;
    while ((old && dst == (uintptr_t)old->sticky) || (held && dst == (uintptr_t)held->sticky))
        dst += SAVE_STRIDE;
    page->sticky = (uint16_t *)dst;
    unsigned words = bankWords(page);
    eventCopy(page->sticky, page->stream + i*words, words*2);
}

static EVENT void acceptBank(unsigned index)
{
    EventPage *page = EVENTS->work;
    if (page && index < page->report.captured) {
        page->report.kept |= 1u << index;
        page->report.bank[index].flags |= EDGE_KEPT;
    }
}

static EVENT const EventReport *publishEvents(const DpoRecord *d)
{
    EventState *s = EVENTS;
    EventPage *page = s->work;
    s->work = 0;
    if (!page || !d->sequence || !d->captured || page->report.captured != d->captured)
        return 0;
    EventReport *r = &page->report;
    /* A cancelled acquisition can include a narrow pulse in the valid
       prefix. Do not retain it in place of a later complete sweep. */
    if (s->once && (r->invalid || d->captured != d->requested))
        return 0;
    r->sequence = d->sequence;
    r->frame = FRAME;
    r->tick = d->tick;
    r->accepted = d->triggered;
    EventPage *old = s->published;
    const EventReport *prior = old && old->report.epoch == r->epoch ? &old->report : 0;
    r->frames = saturatedAdd(prior ? prior->frames : 0, 1);
    r->total = saturatedAdd(prior ? prior->total : 0, r->violations);
    unsigned width = shortest(r->high, r->low);
    /* Keep the first occurrence of the shortest pulse, even in a bank
       dropped by the DPO display. A set threshold gates the sticky slot. */
    int saved = prior && prior->savedSequence;
    if (width && (!r->threshold || r->violations) && (!saved || width < prior->savedWidth)) {
        retainBank(page, old, r->best);
        saved = 1;
    } else if (saved) {
        page->sticky = old->sticky;
        eventCopy(&page->saved, &old->saved, sizeof page->saved);
    }
    if (saved) {
        const Preview *save = &page->saved;
        r->savedSequence = save->sequence;
        r->savedFrame = save->frame;
        r->savedIndex = save->index;
        r->savedFlags = save->info.flags;
        r->savedWidth = shortest(save->info.high, save->info.low);
    }
    if (s->once && r->violations && r->threshold && r->savedSequence == r->sequence &&
        S(uint8_t, 0x38) && !S(uint8_t, 0x3c) && !S(uint8_t, 0x27a)) {
        r->state = 16;              /* provenance remains with this page */
        s->once = 0;
    }
    __asm__ volatile ("dmb sy" ::: "memory");
    s->published = page;
    s->showSaved = !!r->state;
    if (r->state) {
        S(uint8_t, 0x3c) = 1;      /* normal Auto STOP after a complete frame */
        dirty();                   /* include pause icon and ACQ status */
    }
    return r;
}

static inline double eventNs(const EventReport *r, unsigned q)
{
    double rate = (unsigned)(r->rate >> 32) * 4294967296.0 + (unsigned)r->rate;
    return q * (1e12 / 65536.0) / rate;
}

static EVENT unsigned eventInputs(double *in, const EventReport *r)
{
    if (!r)
        return 0;
    unsigned latched = 0, clipped = 0;
    for (unsigned i = 0; i < r->captured; ++i) {
        latched += (r->latched >> i) & 1;
        clipped += (r->clipped >> i) & 1;
    }
    in[32] = latched;
    in[33] = r->captured - latched;
    in[34] = latched - r->accepted;
    if (!(r->enabled & (1u << r->channel)) || r->invalid)
        return 32;
    in[39] = clipped;
    if (clipped == r->captured)
        return 32;
    in[35] = r->pulses;
    if (r->high)
        in[36] = eventNs(r, r->high);
    if (r->low)
        in[37] = eventNs(r, r->low);
    if (r->threshold)
        in[38] = r->violations;
    return 32;
}

static EVENT int eventAvailable(void)
{
    unsigned tb = S(uint8_t, 0x588);
    return EVENTS->mode && gridAvailable() && !PC->frequency() && tb >= 12 && tb <= 28 &&
           !S(uint8_t, 0x27a) && !S(uint8_t, 0x28) && !S(uint8_t, 0x652) &&
           !S(uint8_t, 0x54f) && S(uint8_t, 0x274) && S(uint8_t, 0x275) && !S(unsigned, 0x34);
}

static EVENT int eventCurrent(const EventReport *r)
{
    return r && r->epoch == EVENTS->epoch && r->division == S(uint64_t, 0x590) &&
           r->samples == S(unsigned, 0x2b0) && r->channel < 2 &&
           !changedLayout(EVENTS->layout, r->samples, 0);
}

static EVENT void eventRequest(unsigned value, unsigned size)
{
    EventState *s = EVENTS;
    if (value == 3 && size == sizeof(EventReport)) {
        EventPage *page = s->published;
        __asm__ volatile ("dmb sy" ::: "memory");
        s->held = page;
        EventReport *r = &s->transmit;
        if (page)
            eventCopy(r, &page->report, sizeof *r);
        else
            *r = (EventReport){.magic = 0x31455344u, .mode = s->mode, .threshold = s->limit,
                               .best = 255, .savedIndex = 255};
        r->state |= (eventAvailable() && (!page || eventCurrent(r))) |
                    (!!S(uint8_t, 0x3c) << 1) | (!!page << 2) | (!!s->once << 3);
        SEND_MONITOR(r, size, size);
        return;
    }
    EventPage *page = s->held;
    if (page && size == sizeof(Preview)) {
        unsigned index = value - 0x100;
        if (index < page->report.captured && !(page->report.invalid & (1u << index)))
            eventPreview(&s->preview, page, index);
        else if (value == 4 && page->report.savedSequence)
            eventCopy(&s->preview, &page->saved, size);
        else
            goto invalid;
        SEND_MONITOR(&s->preview, size, size);
        return;
    }
    if (page && size == sizeof(BankBlock) && (value >> 9) == 1) {
        const EventReport *r = &page->report;
        int saved = value & 0x100;
        const uint16_t *src = saved ? page->sticky : page->stream;
        unsigned offset = (value & 255)*BLOCK_WORDS;
        unsigned words = bankWords(page) * (saved ? 1 : r->captured);
        if (!r->enabled || page->stride != r->samples || offset >= words ||
            (saved ? !src || !r->savedSequence : r->invalid))
            goto invalid;
        unsigned count = words-offset;
        if (count > BLOCK_WORDS) count = BLOCK_WORDS;
        BankBlock *b = &s->block;
        b->magic = 0x31434244u;
        b->sequence = saved ? r->savedSequence : r->sequence;
        b->frame = saved ? r->savedFrame : r->frame;
        b->value = value;
        b->count = count;
        eventCopy(b->data, src+offset, count*2);
        if (count < BLOCK_WORDS)
            __builtin_memset(b->data+count, 0, (BLOCK_WORDS-count)*2);
        SEND_MONITOR(b, size, size);
        return;
    }
invalid:
    STALL_MONITOR();
}
