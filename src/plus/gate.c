/* Kept inside T3's unused part of the unrolled string initializer.
   No optional code can be called until its entire RAM image passes CRC32. */
#include <stdint.h>
#include "api.h"
#include "meter.h"
typedef unsigned U;
#define CALL(p) ((void (*)(void))(p))()
#define TOUCH ((volatile unsigned char *)0x42e68bb0u)
#define SYS ((volatile unsigned char *)0x40544e68u)
volatile U ready = 0;
volatile U gen_enabled = 0;
static U mute_pending;
volatile const U required_crc = 0xab2156efu;
/* Reflected CRC32, four bits per lookup. Only 64 bytes of the gate are
   needed and the payload is never executed or modified during the check. */
static const U nibble[16] = {
    0, 0x1db71064, 0x3b6e20c8, 0x26d930ac, 0x76dc4190, 0x6b6b51f4, 0x4db26158, 0x5005713c,
    0xedb88320, 0xf00f9344, 0xd6d6a3e8, 0xcb61b38c, 0x9b64c2b0, 0x86d3d2d4, 0xa00ae278, 0xbdbdf21c
};
U crc(const void *data, U size)
{
    U sum = ~0u;
    for (U j = 0; j < size; j++) {
        sum ^= ((const volatile uint8_t *)data)[j];
        sum = (sum >> 4) ^ nibble[sum & 15];
        sum = (sum >> 4) ^ nibble[sum & 15];
    }
    return ~sum;
}
void boot(void)
{
    ready = 0;
    CALL(0x40051cf0u);
    if (((U (*)(U, U, void *, U))0x40043620u)(0, 0x7a000, (void *)EXT, NEXT))
        return;
    if (crc((const void *)EXT, NEXT) != required_crc)
        return;
    CALL(0x4003e6f4u);
    U z = 0;
    __asm__ volatile("dsb sy\n mcr p15,0,%0,c7,c5,0\n isb sy" ::"r"(z) : "memory");
    ready = 1;
}
void poll(void)
{
    /* A disconnect may request STOP while stock GEN writes are inhibited.
       Retry before accepting the next command, never bypass the busy flag. */
    if (mute_pending && !TOUCH[23] && !gen_enabled)
        CALL(0x4004d18cu);
    if (ready && (PC->service() || (!TOUCH[23] && API->touch()))) {
        TOUCH[12] = 0;
        return;
    }
    CALL(0x40052098u);
}
void repaint(void)
{
    if (ready && !TOUCH[23] && !PC->frequency())
        API->pre();
    CALL(0x4003ca88u);
}
void present(void)
{
    if (ready && !TOUCH[23])
        API->paint();
    CALL(0x4003442cu);
}
/* The Roll dispatcher can return on a touch without starting a sweep.
   The previous column count then still describes the preceding screen. */
static volatile U rolling;
void roll_start(void)
{
    rolling = 1;
    CALL(0x4003c520u);
}
void sample_scope(void)
{
    if (!ready) {
        CALL(0x400419ccu);
        return;
    }
    U stopped = SYS[0x3c];
    rolling = 0;
    CALL(0x400419ccu);
    /* Single sets STOP while committing the last record. Check the entry
       state so the meter and GEN can still consume that record once. */
    if (stopped || TOUCH[23] || !SYS[0x38])
        return;
    if (SYS[0x28]) {
        U width = *(volatile uint16_t *)(SYS + 8);
        if (!rolling || !width || *(volatile U *)(SYS + 0x700) < width)
            return;
        if (SYS[0x27a] == 1)
            SYS[0x3c] = 1;
    }
    ++*(volatile U *)0x430606d0u;
}
void channel0(void)
{
    if (ready)
        ((void (*)(U))0x43062cb1u)(0);
    else
        SYS[0x27c] = 0;
}
void channel1(void)
{
    if (ready)
        ((void (*)(U))0x43062cb1u)(1);
    else
        SYS[0x27c] = 1;
}
void gen_calc(void)
{
    if (ready)
        API->corrected();
    else
        CALL(0x4004d1b4u);
}
/* Gen_Init falls through into gen_update BEFORE boot() reads the optional
   modules. Never rely on the saved configuration, SD card or panel for
   muting. Keep the requested settings for editing, including arbitrary
   waveforms, but send the stock DC waveform with zero bias to the FPGA.
   No user calibration bias is applied to this idle command. */
#define GEN(t, off) (*(volatile t *)(0x42e42880u + (off)))
void gen_program(U caller)
{
    /* Native Bode and factory generator self-tests use gen_update too.
       Their temporary stimulus must not latch the manual output on. */
    if (gen_enabled || caller == 0x4003a088u ||
        (caller >= 0x4004fcdcu && caller <= 0x40050ec8u) ||
        (caller >= 0x40064c60u && caller <= 0x40064da0u)) {
        mute_pending = 0;
        gen_calc();
        CALL(0x4004d880u);
        CALL(0x4004ed18u);
        return;
    }
    mute_pending = TOUCH[23];
    if (mute_pending)
        return;
    U wave = GEN(uint8_t, -2), hz = GEN(U, 0), amp = GEN(U, 4), dc = GEN(U, 8);
    GEN(U, 4) = 0;
    GEN(U, 8) = 0;
    GEN(U, 0) = 0;
    GEN(uint8_t, -2) = 13;
    CALL(0x4004d1b4u);
    CALL(0x4004d880u);
    CALL(0x4004ed18u);
    GEN(uint8_t, -2) = wave;
    GEN(U, 0) = hz;
    GEN(U, 4) = amp;
    GEN(U, 8) = dc;
    /* Refresh the menu preview in RAM only. No second hardware write. */
    CALL(0x4004d880u);
}
void shutdown(void)
{
    if (ready)
        PC->finish();
    if (ready)
        API->shutdown();
    CALL(0x4004a1b4u);
}
/* Keep the existing FDSS descriptors, mass storage, touch and frame
   requests. The extra interface requests use only WinUSB interface 0. */
void pc_setup(const uint8_t *q, U size)
{
    if (ready && *(volatile uint8_t *)0x42e68d1f == 5 && size == 8) {
        if ((q[0] == 0 && q[1] == 9) || (q[0] == 1 && q[1] == 11))
            PC->cancel();
        if (q[0] == 0xc1 && q[1] >= 0x50 && q[1] <= 0x5d &&
            !q[4] && !q[5] && *(volatile uint8_t *)0x400141dc) {
            PC->request(q);
            return;
        }
    }
    ((void (*)(const uint8_t *, U))0x4001394c)(q, size);
}
U pc_misc(U flags)
{
    if (ready && (flags & 37))
        PC->cancel();
    return ((U (*)(U))0x400133e8)(flags);
}
void pc_remember(void)
{
    if (ready)
        PC->native_table();
    /* Don't leave the final sweep frequency on a previously idle output. */
    if (!gen_enabled)
        CALL(0x4004d18cu);
}
unsigned qualify(unsigned a, unsigned b, unsigned c)
{
    return !ready || API->verify(a, b, c);
}

/* The full-record DSP rejects Roll. Its separate Roll converter reads
   the factory statistics and writes just DC, RMS, AC, Vpp and frequency.
   Accumulate only completed screens, with the same four-record interval. */
void rollValues(void)
{
    double previous[2][4];
    uint8_t state[2];
    for (int k = 0; k < 2; k++) {
        /* R41 starts a new group when the scale, zero, coupling/probe
           or timebase changes. Keep the two channels independent. */
        U settings[] = {
            *(volatile U *)(SYS + 0x50 + 192 * k),
            *(volatile U *)(SYS + 0x60 + 192 * k),
            SYS[0x3f + 196 * k] | (SYS[0x40 + 196 * k] << 8),
            *(volatile U *)(SYS + 0x590)
        };
        volatile U *saved = (volatile U *)&VU(k, 104);
        for (int j = 0; j < 4; j++) {
            if (saved[j] != settings[j]) {
                saved[j] = settings[j];
                VU(k, AVG_COUNT) = VU(k, LIMITS_VALID) = VU(k, READING_STATE) = 0;
            }
        }
        state[k] = VU(k, READING_STATE);
        for (int j = 0; j < 4; j++)
            previous[k][j] = VD(k, 32 + j * 8);
        VU(k, READING_STATE) = SYS[k ? 0x102 : 0x3e] ? 0 : 2;
    }
    ((void (*)(int))0x4305d538)(1);
    for (int k = 0; k < 2; k++) {
        if (VU(k, READING_STATE) != 1) {
            VU(k, AVG_COUNT) = VU(k, LIMITS_VALID) = 0;
            continue;
        }
        if (AVG) {
            /* Accumulate mean square, not the per-screen AC amplitude.
               A changing DC offset contributes to the AC of the group. */
            unsigned n = VU(k, AVG_COUNT) + 1;
            double rms = VD(k, 40);
            VD(k, 0) = (n == 1 ? 0 : VD(k, 0)) + VD(k, 32);
            VD(k, 8) = (n == 1 ? 0 : VD(k, 8)) + rms * rms;
            VD(k, 24) = (n == 1 ? 0 : VD(k, 24)) + VD(k, 56);
            if (n < 4 && !SYS[0x3c]) {
                VU(k, AVG_COUNT) = n;
                /* HOLD and REL operate on the last completed group. */
                for (int j = 0; j < 4; j++)
                    VD(k, 32 + j * 8) = previous[k][j];
                VU(k, READING_STATE) = state[k] == 1;
                continue;
            }
            VU(k, AVG_COUNT) = 0;
            double mean = VD(k, 0) / n, ms = VD(k, 8) / n;
            double var = ms - mean * mean;
            VD(k, 32) = mean;
            VD(k, 40) = __builtin_sqrt(ms);
            VD(k, 48) = var > 0 ? __builtin_sqrt(var) : 0;
            VD(k, 56) = VD(k, 24) / n;
        }
        double dc = VD(k, 32);
        if (!VU(k, LIMITS_VALID) || dc < VD(k, 64))
            VD(k, 64) = dc;
        if (!VU(k, LIMITS_VALID) || dc > VD(k, 72))
            VD(k, 72) = dc;
        VU(k, LIMITS_VALID) = 1;
    }
}
