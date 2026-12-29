/* Bounded transport for the existing FPGA parameter jobs. Only complete
   scope / GEN parameter groups are retried. The board's identification
   and check sequence, response data and authorization stay in factory code. */
#include <stdint.h>
#include "jobs.h"
typedef unsigned U;
typedef uint8_t B;
#define TICKS (*(volatile U *)0x42e68cd8u)
#define VALID ((volatile B *)(0x42e62c2cu + 0x7f8))
#define VALUE ((volatile U *)(0x42e62c2cu + 0x3fc))
static void (*const selectReg)(U) = (void *)0x4004927c;
static void (*const put)(U) = (void *)0x40049214;
static U (*const get)(void) = (void *)0x400491b8;
static U (*const run)(U,U) = (void *)0x4004a0b0;

static U ready(U selector)
{
    U start = TICKS;
    /* Timer 0 can be stopped. Keep a second bound independent of IRQs.
       For a ready device keep the original one select / one read path. */
    for (U i=0; i<32768; ++i) {
        selectReg(selector);
        if (get() & 1) return 1;
        if ((i & 63) == 63 && TICKS-start >= 50) break;
    }
    return 0;
}

U jobStart(void)
{
    selectReg(0x68);
    put(1);
    U accepted = ready(0x64);
    selectReg(0x68);
    put(0);
    if (!accepted) {
        JOBS->startTimeouts++;
        return 0;
    }
    if (!ready(0x65)) {
        JOBS->readyTimeouts++;
        return 0;
    }
    return 1;
}

/* The four-byte result can legitimately be zero. Mark only the explicit
   retry-exhaustion branch in the installed routine. */
U jobFailed(void)
{
    JOBS->failures++;
    JOBS->pending = 1;
    return 0;
}

/* Direct job IDs recovered from the five hardware setters. A rejected
   group remains in the desired-value table but cannot hit the cache.
   B5/6 are the interleaved triples for the two analog inputs. */
static void group(U mark, U retry)
{
    U first = mark < 0xb7 ? 8+mark-0xb5 :
              mark == 0xb7 ? 20 : mark == 0xb8 ? 14 : 25+mark-0xb9;
    U count = mark < 0xb7 ? 3 : mark == 0xb7 ? 5 : mark == 0xb8 ? 6 : 1;
    for (U i=0; i<count; i++) {
        U index = first + i*(mark < 0xb7 ? 2 : 1);
        if (retry && !JOBS->pending)
            run(index, VALUE[index]);
        VALID[index] = (B)(retry && !JOBS->pending);
    }
}

void jobFinish(U mark)
{
    if (mark < 0xb5 || mark > 0xc3) {
        run(mark, 0);
    } else {
        U bit = 1u << (mark-0xb5);
        if (!JOBS->pending)
            run(mark, 0);
        if (JOBS->pending) {
            group(mark, 0);
            JOBS->invalid |= bit;
            JOBS->tick = TICKS;
        } else {
            JOBS->invalid &= ~bit;
        }
    }
    JOBS->pending = 0;
}

/* Never replay generator requests automatically. The live caller will
   request a flat waveform on a failed GEN commit. Reissue at most one
   scope group per foreground pass and discard the recovery frame. */
void jobRecover(void)
{
    U missing = JOBS->invalid & ~4u;
    if (missing && TICKS-JOBS->tick >= 250) {
        U mark = 0xb5 + __builtin_ctz(missing);
        group(mark, 1);
        jobFinish(mark);
        if (mark < 0xb7 && !(JOBS->invalid & 3))
            ((void (*)(U))0x40042cf0)(60);
    }
}
