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
static inline __attribute__((always_inline)) U crcByte(U v)
{
    v = (v >> 4) ^ nibble[v & 15];
    return (v >> 4) ^ nibble[v & 15];
}
/* The 1 KiB table lives only on the supervisor stack during a large
   check. Never fetch the lookup table from the image under test. */
static __attribute__((noinline, optimize("O2"))) U largeCrc(const volatile uint8_t *p, U size)
{
    U table[256], sum = ~0u;
    for (U j = 0; j < 256; j++)
        table[j] = crcByte(j);
    /* ARMv7, little endian. Only perform aligned 32-bit reads. */
    while ((uintptr_t)p & 3) {
        sum = crcByte(sum ^ *p++);
        --size;
    }
    typedef U Word __attribute__((may_alias));
    while (size >= 4) {
        sum ^= *(const volatile Word *)p;
        p += 4;
        size -= 4;
        /* Explicitly expand the four byte steps even with -Os. */
        sum = (sum >> 8) ^ table[sum & 255];
        sum = (sum >> 8) ^ table[sum & 255];
        sum = (sum >> 8) ^ table[sum & 255];
        sum = (sum >> 8) ^ table[sum & 255];
    }
    while (size--)
        sum = crcByte(sum ^ *p++);
    return ~sum;
}
U crc(const void *data, U size)
{
    if (size >= 1024)
        return largeCrc(data, size);
    U sum = ~0u;
    const volatile uint8_t *p = data;
    for (U j = 0; j < size; j++)
        sum = crcByte(sum ^ *p++);
    return ~sum;
}
void boot(void)
{
    ready = 0;
    CALL(0x40051cf0u);
    /* Both SPI reads fit the stock transfer counter. Check the combined
       bytes before executing either part, including a failed tail read. */
    U (*readFlash)(U, U, void *, U) = (void *)0x40043620u;
    if (readFlash(0, 0x7a000, (void *)EXT, FIRST_READ) ||
        readFlash(0, 0x7a000 + FIRST_READ, (void *)(EXT + FIRST_READ), NEXT - FIRST_READ))
        return;
    if (crc((const void *)EXT, NEXT) != required_crc)
        return;
    CALL(0x4003e6f4u);
    U z = 0;
    __asm__ volatile("dsb sy\n mcr p15,0,%0,c7,c5,0\n isb sy" ::"r"(z) : "memory");
    API->startup();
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
void sample_scope(void);
void dpo_arm(U count)
{
    if (ready)
        count = API->segments(DPO_ARM, count);
    ((void (*)(U))0x4003f948u)(count);
}
void dpo_bank(void)
{
    /* Physical Q6 samples, before the stock trigger alignment, expansion
       and smoothing stages. Never touch the extension on a CRC fallback. */
    if (ready && (EXT_ACTIVE & (2 | 4 | EXT_RAW)))
        API->segments(DPO_BANK, 0);
    CALL(0x40040114u);
}
void dpo_done(void)
{
    if (ready)
        API->segments(DPO_DONE, 0);
    /* A touch or a missing CSI frame may end a sweep with an incomplete
       bank table. Never blend that table into the previous display. */
    if (!SYS[0x38])
        return;
    CALL(0x40041324u);
}
/* One deadline per arm or Roll strip. The FPGA's normal Auto timeout
   *produces a valid record*. Only a missing ready flag is a fault. */
static U waitStart, waitLimit, stationary;
#define TICKS (*(volatile U *)0x42e68cd8u)
void wait_begin(void)
{
    waitStart = TICKS;
    stationary = 0;
    waitLimit = SYS[0x28] || !SYS[0x27a] ? 5000 : 0;
}

extern void idle_power(void);
/* Preserve the touchscreen and screenshot polling cadence. Do the
   64-bit division only on an Auto wait lasting at least five seconds. */
unsigned trigger_service(void)
{
    static unsigned checked, powerChecked;
    CALL(0x4001302cu);
    if (TOUCH[21])
        return 1;
    U now = TICKS;
    if (waitLimit) {
        U dt = now - waitStart;
        if (now != checked)
            stationary = 0;
        if (waitLimit == 5000 && dt >= 5000 && !SYS[0x28]) {
            /* SYS+30 is the count before subtraction of two by the
               FPGA writer. SYS+528 is one bank clock in millihertz. */
            int64_t rate = *(volatile int64_t *)(SYS + 0x528);
            U count = *(volatile U *)(SYS + 0x30);
            int64_t ms = rate > 0 ? (int64_t)count * 4000000 / rate : 0;
            waitLimit += ms < 0x40000000 ? (U)ms : 0x40000000;
        }
        if (dt >= waitLimit || ++stationary >= 0x100000) {
            ++((volatile U *)0x43be0fc0u)[9 + !!SYS[0x28]];
            SYS[0x279] = 0;
            return 1;
        }
    }
    if (now == checked)
        return 0;
    checked = now;
    /* No foreground repaint while waiting indefinitely in Normal/Single.
       Keep the LRADC and inactivity checks running after calibration.
       Do not change the FPGA selector in the middle of a ready poll. */
    if (now - powerChecked >= 250 && *(volatile U *)0x42e68c94u) {
        powerChecked = now;
        idle_power();
    }
    if (!ready)
        return 0;
    return API->segments(DPO_WAIT, now);
}
void repaint(void)
{
    if (ready && !TOUCH[23] && API->pre()) {
        /* In full-screen Normal, use stock Auto for just the capture
           and its buffer layout. A DC input never crosses the trigger.
           Keep Single armed and the user's STOP untouched. */
        U normal = VMODE == 2 && SYS[0x27a] == 2 && !SYS[0x3c];
        if (normal)
            SYS[0x27a] = 0;
        CALL(0x4003e708u);
        sample_scope();
        if (normal) {
            SYS[0x27a] = 2;
            CALL(0x4006366cu); /* restore FPGA register 26 even on abort */
        }
        CALL(0x4003b7b8u);
        return;
    }
    CALL(0x4003ca88u);
}
extern void stock_present(void);
void present(void)
{
    if (ready && !TOUCH[23])
        API->paint((U)(uintptr_t)__builtin_return_address(0));
    stock_present();
}
/* The FNIRSI painter has finished its off-screen layer. The normal
   present() hook is too late here, as the slide writes straight to LCD. */
void menu_open(const uint16_t *descriptor)
{
    U id = ((U)descriptor - 0x42e64520u) / 14;
    if (ready && !TOUCH[23])
        API->menu(descriptor, id);
    else
        ((void (*)(const uint16_t *))(id <= 12 ? 0x4003d594u : 0x4003d46cu))(descriptor);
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
    if (EXT_ACTIVE) {
        EXT_SEEN = 0;
        EXT_FRESH = 0;
    }
    CALL(0x400419ccu);
    /* Single sets STOP while committing the last record. Check the entry
       state so the meter and GEN can still consume that record once. */
    if (stopped || TOUCH[23] || !SYS[0x38])
        return;
    if (SYS[0x28]) {
        U width = *(volatile uint16_t *)(SYS + 8);
        if (!rolling || !width || *(volatile U *)(SYS + 0x700) < width)
            return;
        if (SYS[0x27a] == 1) {
            SYS[0x3c] = 1;
            CALL(0x4003cdc0u);  /* refresh ACQ and Run/Stop as in Single Y-T */
        }
    }
    ++*(volatile U *)0x430606d0u;
    if (EXT_ACTIVE)
        API->frame();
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
    /* Refresh the menu preview in RAM only. Its temporary clock and
       pulse quantisation must not change the stored duty while muted. */
    U duty = GEN(U, 12);
    CALL(0x4004d880u);
    GEN(U, 12) = duty;
}
void shutdown(void)
{
    if (ready)
        PC->finish();
    if (ready)
        API->shutdown();
    CALL(0x4004a1b4u);
}
static U saved_output;
void bode_enter(void)
{
    CALL(0x4003f034u);  /* stock GEN settings backup */
    saved_output = gen_enabled;
    if (saved_output) {
        gen_enabled = 0;
        CALL(0x4004d18cu);
    }
}
void bode_restore(void)
{
    gen_enabled = saved_output;
    saved_output = 0;
    CALL(0x4004d18cu);  /* stock settings have already been restored */
}
/* The IRQ can see many screen changes while a host reads one frame.
   Publish the grid state with the same frozen copy, before completed_id.
   A stored BMP of the grid is visually indistinguishable from a live grid. */
static volatile uint8_t frozenScreen;
U freeze_screen(void)
{
    frozenScreen = !ready ? 0 : API->scope_available() && !PC->frequency() ? 12 : 4;
    return ((U (*)(void))0x400130dcu)();
}
void screen_reply(uint8_t *reply, U bytes, U size)
{
    /* Bits 0 and 1 retain the timing and next-update capabilities.
       Only a completed FDSS status carries bit 2 (known) and 3 (grid). */
    if (reply[1] == 2 && reply[3] == 3)
        reply[3] |= frozenScreen;
    ((void (*)(const uint8_t *, U, U))0x40013128u)(reply, bytes, size);
}

/* Keep the existing FDSS descriptors, mass storage, touch and frame
   requests. The extra interface requests use only WinUSB interface 0. */
void pc_setup(const uint8_t *q, U size)
{
    if (ready && *(volatile uint8_t *)0x42e68d1f == 5 && size == 8) {
        if ((q[0] == 0 && q[1] == 9) || (q[0] == 1 && q[1] == 11)) {
            PC->cancel();
            API->usb_lost();
        }
        if (q[0] == 0xc1 && q[1] >= 0x50 && q[1] <= 0x60 &&
            !q[4] && !q[5] && *(volatile uint8_t *)0x400141dc) {
            if (q[1] >= 0x5e)
                API->monitor_request(q);
            else
                PC->request(q);
            return;
        }
    }
    ((void (*)(const uint8_t *, U))0x4001394c)(q, size);
}
U pc_misc(U flags)
{
    if (ready && (flags & 37)) {
        PC->cancel();
        API->usb_lost();
    }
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

#include "acquisition.inc"
