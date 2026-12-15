/* T8 Bode. USB IRQ only stages bounded commands or sends published data.
 * The main loop owns GEN, acquisition, snapshots and configuration restore. */
#include <stdint.h>
#include "api.h"
#include "pc_capture.h"

#define AT(t, a) (*(volatile t *)(uintptr_t)(a))
#define TOUCH(i) AT(uint8_t, 0x42e68bb0u + (i))
#define NOW AT(uint32_t, 0x42e68cd8)
#define BODE(t, o) AT(t, 0x42e180c8u + (o))
#define COPY ((void (*)(void *, const void *, unsigned))0x40035724u)
#define STALL ((void (*)(void))0x40013108u)
#define SEND ((void (*)(const void *, unsigned, unsigned))0x40013128u)
/* Private upper DDR, above Tedval's 0x43800000 LCD/RLE storage. */
#define SNAP(ch) ((uint8_t *)(0x43b00000u + (ch) * 0x64000u))
#define TABLE ((uint8_t *)0x43bd0000u)
enum { IDLE, POSTED, WAITING, AVAILABLE, STOPPING, FAILED };
enum { OPEN = 0x50, AMPLITUDE, SETTLE, HIGH, START, STATUS, NEXT_FRAME, STOP,
       READ1, READ2, TABLE_INFO, TABLE_DATA, LIMITS, OFFSET };
struct Config {
    uint32_t hz;
    uint16_t mv, wait;
};
struct Status {
    uint32_t magic;
    uint8_t phase, error, token, external;
    struct Config config;
    struct pc_frame frame;
};
_Static_assert(sizeof(struct Status) == 64, "PC wire layout");
_Static_assert(__builtin_offsetof(struct Status, frame) == 16, "DC echo offset");
static struct Status result = {.magic = 0x37425044}; /* DPB7 */
static struct Status offset_reply;
static struct {
    uint32_t magic;
    struct pc_limits limits;
} capabilities = {.magic = 0x38435044}; /* DPC8 */
_Static_assert(sizeof capabilities == 8, "DC capabilities");
static struct Config draft;
static int16_t draft_offset;
static volatile int16_t offset;
static volatile uint8_t state, error, token, cancel_reason, repeat, pending;
static volatile uint8_t compact;
static uint8_t draft_compact;
static volatile uint32_t lease;
static uint32_t staged;
static int suppress;
static volatile uint8_t table_id;
static uint8_t generation;
static uint32_t table_info[6];

static unsigned inc(uint8_t v)
{
    return v == 255 ? 1 : v + 1;
}
static void cancel(void)
{
    pending = 0;
    if (state == POSTED || state == WAITING || state == AVAILABLE)
        cancel_reason = 7;
}
static void finish_with_reason(unsigned why)
{
    state = STOPPING;
    pc_end();
    pending = 0;
    cancel_reason = 0;
    error = why == 9 ? 0 : why;
    state = error ? FAILED : IDLE;
}
static void finish(void)
{
    finish_with_reason(0);
}
static unsigned frequency(void)
{
    return pc_active() ? result.config.hz : 0;
}
int pc_cancelled(void)
{
    return cancel_reason != 0;
}

/* HIGH bit 15 requests paired box averages. Keep at least 64 samples per
 * cycle where possible. Identical windows give both phasors the same delay.
 * A clipped sample must still cause a rejection after averaging. */
static void snapshot(struct pc_frame *f)
{
    unsigned group = 1;
    if (compact) {
        group = (f->count + 2047) / 2048;
        if (group > 50)
            group = 50;
        while (group > 1 && f->rate_mhz < 64000ull * group * result.config.hz)
            group--;
        f->step = group;
        f->count /= group;
    }
    for (unsigned k = 0; k < 2; k++) {
        const uint16_t *src = (const uint16_t *)(k ? PC_CH2 : PC_CH1) + f->start;
        uint16_t *dst = (void *)SNAP(k);
        if (group == 1) {
            COPY(dst, src, f->count * 2);
            continue;
        }
        for (unsigned i = 0; i < f->count; i++) {
            unsigned sum = 0, clipped = 0;
            for (unsigned j = 0; j < group; j++) {
                unsigned x = *src++;
                clipped |= x - 1 >= 32191;
                sum += x;
            }
            dst[i] = clipped ? 0 : (sum + group / 2) / group;
        }
    }
}
static int service(void)
{
    if (suppress) {
        suppress = TOUCH(13) != 0;
        return 1;
    }
    if (state == IDLE || state == FAILED)
        return 0;
    unsigned why = cancel_reason;
    if (!why && (TOUCH(13) || TOUCH(12) == 1)) {
        suppress = 1;
        why = 8;
    }
    if (!why && (!API->scope_available() || AT(uint8_t, 0x42e68d1f) != 5 || !AT(uint8_t, 0x400141dc)))
        why = 2;
    /* A STATUS interrupt may renew the lease across a millisecond tick. */
    uint32_t renewed = lease;
    if (!why && NOW - renewed >= 5000 && renewed == lease)
        why = 6;
    if (why)
        goto done;

    int rc = 0;
    if (state == POSTED) {
        state = WAITING;
        struct Config c = result.config;
        if ((why = cancel_reason))
            goto done;
        rc = repeat ? pc_next() : pc_point(c.hz, c.mv, c.wait, offset);
    } else if (state == WAITING) {
        rc = pc_poll();
    }
    if ((why = cancel_reason))
        goto done;
    if (rc < 0) {
        why = -rc;
        goto done;
    }
    if (rc == 1) {
        struct pc_frame *f = &result.frame;
        if (!pc_frame(f) || !f->count || f->count > 201000 || f->start > 201000 - f->count) {
            why = 4;
            goto done;
        }
        /* Freeze the same committed segment on both channels. The regular
           renderer and USB mirror may continue while the PC reads chunks. */
        snapshot(f);
        __asm__ volatile("dmb sy" ::: "memory");
        if ((why = cancel_reason))
            goto done;
        state = AVAILABLE;
    }
    return 1;
done:
    finish_with_reason(why);
    return 1;
}

/* Snapshot completed native sweeps, including rejected rows, before
   the next sweep or a change to the scope's frequency controls. */
static void native_table(void)
{
    unsigned n = BODE(unsigned, 0x5c);
    if (!BODE(uint8_t, 0x47) || !n || n > 500)
        return;
    table_id = 0;
    __asm__ volatile("dmb sy" ::: "memory");
    for (unsigned i = 0; i <= n; i++) {
        unsigned *row = (unsigned *)(TABLE + 12 * i);
        if (BODE(uint8_t, 0xad19) && BODE(uint8_t, 0xad1a)) {
            row[0] = BODE(unsigned, 0x3ee8 + 8*i);
            row[1] = BODE(unsigned, 0x3eec + 8*i);
            row[2] = (int)BODE(int16_t, 0x7d68 + 2*i);
        } else {
            row[0] = row[1] = 0;
            row[2] = (unsigned)-32768;
        }
    }
    table_info[2] = n + 1;
    table_info[3] = BODE(unsigned, 0x54);
    table_info[4] = BODE(unsigned, 0x58);
    table_info[5] = BODE(unsigned, 0x4c);
    generation = inc(generation);
    __asm__ volatile("dmb sy" ::: "memory");
    table_id = generation;
}

static void chunk(uint8_t *base, unsigned total, unsigned value, unsigned length, unsigned id)
{
    unsigned off = (value & 255) * 4096, left = total - off;
    if (id && (value >> 8) == id && off < total && length == (left > 4096 ? 4096 : left)) {
        if (base != TABLE)
            lease = NOW;
        SEND(base + off, length, length);
    } else
        STALL();
}
static void request(const uint8_t *q)
{
    unsigned req = q[1], value = q[2] | q[3] << 8, length = q[6] | q[7] << 8;
    if (req == LIMITS && !value && length == sizeof capabilities) {
        capabilities.limits = pc_gen_limits(0);
        SEND(&capabilities, length, length);
        return;
    }
    if (req == TABLE_INFO && !value && length == sizeof table_info) {
        table_info[0] = 0x37544244; /* DBT7 */
        table_info[1] = table_id;
        SEND(table_info, length, length);
        return;
    }
    if (req == TABLE_DATA) {
        chunk(TABLE, 12 * table_info[2], value, length, table_id);
        return;
    }
    if ((req == READ1 || req == READ2) && state == AVAILABLE && !cancel_reason) {
        chunk(SNAP(req - READ1), result.frame.count * 2, value, length, token);
        return;
    }
    if (length != sizeof result)
        goto bad;
    if (req == STOP && !value) {
        pending = 0;
        if (state == FAILED) {
            error = 0;
            state = IDLE;
        } else if (state == POSTED || state == WAITING || state == AVAILABLE)
            cancel_reason = 9;
    } else if (req == OPEN && !value) {
        /* Probing the device does not keep a lost session alive. */
    } else if (req == STATUS && token && value == token) {
        lease = NOW;
    } else if (req == NEXT_FRAME && token && value == token && state == AVAILABLE && !cancel_reason) {
        repeat = 1;
        pending = 0;
        lease = NOW;
        token = inc(token);
        state = POSTED;
    } else if (((req >= AMPLITUDE && req <= START) || req == OFFSET) && !cancel_reason &&
               (state == IDLE || state == AVAILABLE || state == FAILED)) {
        if (req == AMPLITUDE) {
            if (!pc_gen_valid(value, 0))
                goto bad;
            draft.mv = value;
            draft_offset = 0; /* Legacy T7 clients omit OFFSET on every point. */
            staged = NOW;
        } else if ((req != pending && !(pending == OFFSET && req == SETTLE)) || NOW - staged >= 2000)
            goto bad;
        else if (req == OFFSET) {
            if (!pc_gen_valid(draft.mv, (int16_t)value))
                goto bad;
            draft_offset = (int16_t)value;
        } else if (req == SETTLE && value <= 60000)
            draft.wait = value;
        else if (req == HIGH && (value & 0x7fff) <= (30000000 >> 16)) {
            draft_compact = value >> 15;
            draft.hz = (value & 0x7fff) << 16;
        } else if (req == START) {
            draft.hz |= value;
            if (draft.hz < 10 || draft.hz > 30000000 ||
                (state == AVAILABLE && !draft.mv != !result.config.mv))
                goto bad;
            result.config = draft;
            offset = draft_offset;
            compact = draft_compact;
            repeat = error = 0;
            token = inc(token);
            state = POSTED;
        } else
            goto bad;
        pending = req == AMPLITUDE ? OFFSET : req == OFFSET ? SETTLE : req == START ? 0 : req + 1;
        lease = NOW;
    } else
        goto bad;
    result.phase = cancel_reason ? STOPPING : state;
    result.error = error;
    result.token = token;
    result.external = !result.config.mv;
    if (req == OFFSET) {
        /* Keep the token and sequence of an available record intact. */
        COPY(&offset_reply, &result, sizeof result);
        offset_reply.frame.sequence = (result.frame.sequence & 0xffff0000u) | value;
        SEND(&offset_reply, sizeof offset_reply, length);
    } else
        SEND(&result, sizeof result, length);
    return;
bad:
    pending = 0;
    STALL();
}
__attribute__((used, section(".pc_api")))
const PcInterface pc_api = {request, service, cancel, finish, native_table, frequency, gen_channel};
