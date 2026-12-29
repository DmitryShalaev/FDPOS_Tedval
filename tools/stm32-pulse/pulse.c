/* SRAM-only two-channel stimulus for a spare STM32F103C8, 8 MHz HSE.
   SWD controls the profile. TIM2 generates the reference waveforms.
   Mixed-frequency tests use a second counter and a polled 10/50 Hz GPIO.
   PA0=CH1 and PA1=CH2 are for high-impedance probes only. */
#include <stdint.h>

#define REG(a)       (*(volatile uint32_t *)(a))
#define RCC(o)       REG(0x40021000u + (o))
#define TIM(o)       REG(0x40000000u + (o))
#define SLOW(o)      REG(0x40000400u + (o))  /* TIM3, no pin remap */
#define CRL          REG(0x40010800u)
#define BRR          REG(0x40010814u)
#define BSRR         REG(0x40010810u)
#define MAGIC        0x35534c50u  /* PLS5, little endian */
#define LENGTH(t)    (sizeof(t) / sizeof((t)[0]))
#define REQ_TAG      0x51000000u

typedef struct {
    uint32_t magic, request, ack, clock_hz, error, divider, ticks, compare;
} Mailbox;
static volatile Mailbox box __attribute__((section(".mailbox")));

enum { OFF, PWM, QUAD, PULSE, DC1, DC2, SLOW_PA0, SLOW_PA1, SWEEP,
       PWM_INV1, PWM_INV2, SLOW10_PA0, SLOW10_PA1,
       UART_BUS, SPI_BUS, I2C_PATTERN, MARKER };
enum { PERIOD = 8000, MIN_WIDTH = PERIOD / 10, HALF_SWEEP = 3200 };
typedef struct {
    uint16_t mode, divider, ticks, a, b;
} Profile;

#include "bus.h"

/* PWM widths are high times in ticks. QUAD toggles at half a period.
   PULSE delays both rising edges so that the pins return low at update. */
static const Profile profiles[] = {
    { OFF,   0,     0,     0,     0 },  /* 0   idle */
    { PWM,   4, 40000, 20000, 20000 },  /* 1   50 Hz */
    { PWM,   2, 40000,  4000, 36000 },  /* 2   100 Hz */
    { PWM,   1,  8000,  4000,  4000 },  /* 3   1 kHz */
    { PWM,   1,  8000,  2000,  6000 },  /* 4   1 kHz 25/75 % */
    { PWM,   1,   800,     8,   792 },  /* 5   10 kHz 1/99 % */
    { PWM,   1,    80,    20,    60 },  /* 6   100 kHz 25/75 % */
    { PWM,   1,     8,     4,     2 },  /* 7   1 MHz 50/25 % */
    { QUAD,  1,  4000,     1,  2001 },  /* 8   1 kHz -90 degrees */
    { QUAD,  1,   400,     1,   201 },  /* 9   10 kHz -90 degrees */
    { QUAD,  1,    40,    21,     1 },  /* 10  100 kHz +90 degrees */
    { PULSE, 1,  8000,  7200,  7840 },  /* 11  single 100/20 us */
    { DC1,   0,     0,     0,     0 },  /* 12  PA0 high, PA1 low */
    { DC2,   0,     0,     0,     0 },  /* 13  PA0 low, PA1 high */
    { PWM,   1,  8394,  4197,  4197 },  /* 14  953.0617... Hz */
    { PWM,   1,   800,   400,   400 },  /* 15  10 kHz */
    { PWM,   1,    80,    40,    40 },  /* 16  100 kHz */
    { PWM,   1,     8,     4,     4 },  /* 17  1 MHz */
    { PWM,   1,  8000,  4000,     0 },  /* 18  1 kHz / low */
    { PWM,   1,  8000,     0,  4000 },  /* 19  low / 1 kHz */
    { PWM,   1,  8000,  4000,  8000 },  /* 20  1 kHz / high */
    { PWM,   1,  8000,  8000,  4000 },  /* 21  high / 1 kHz */
    { PWM,   1,     8,     4,     0 },  /* 22  1 MHz / low */
    { PWM,   1,     8,     0,     4 },  /* 23  low / 1 MHz */
    { SLOW_PA1, 1,  8,     4,     0 },  /* 24  1 MHz / 50 Hz */
    { SLOW_PA0, 1,  8,     0,     4 },  /* 25  50 Hz / 1 MHz */
    { SLOW_PA1, 1, 8000, 4000,    0 },  /* 26  1 kHz / 50 Hz */
    { SLOW_PA0, 1, 8000,    0, 4000 },  /* 27  50 Hz / 1 kHz */
    { SWEEP, 1, PERIOD, MIN_WIDTH, PERIOD - MIN_WIDTH }, /* 28 1 kHz, 10..90% */
    /* For profiles 29..32, a reports DMA words per cycle. */
    { UART_BUS,    1, 80, LENGTH(uart), 0 },        /* 29 UART 100000 8N1 */
    { SPI_BUS,     1, 40, LENGTH(spi), 0 },         /* 30 SPI mode 0 */
    { I2C_PATTERN, 1, 40, LENGTH(i2c_pattern), 0 }, /* 31 I2C-like levels */
    { MARKER,      1, 400, BUS_BUFFER_WORDS, 0 },   /* 32 width marker */
    { QUAD,       1,     4,     1,     1 }, /* 33 1 MHz toggle, in phase */
    { PWM_INV1,   1,     8,     4,     4 }, /* 34 1 MHz, invert PA0 */
    { PWM_INV2,   1,     8,     4,     4 }, /* 35 1 MHz, invert PA1 */
    { SLOW10_PA0, 1,     8,     0,     4 }, /* 36 10 Hz / 1 MHz */
    { SLOW10_PA1, 1,     8,     4,     0 }, /* 37 1 MHz / 10 Hz */
    { PWM,       20, 40000, 20000, 20000 }, /* 38 10 Hz */
    { PWM,        1,    16,     8,     8 }, /* 39 500 kHz */
    { PWM,        1,     8,     3,     5 }, /* 40 1 MHz, 375/625 ns */
    { PWM,        1,     8,     5,     3 }, /* 41 1 MHz, 625/375 ns */
};

static int ready(volatile uint32_t *reg, unsigned mask, unsigned want)
{
    for (unsigned i = 0; i < 1000000; ++i)
        if ((*reg & mask) == want)
            return 1;
    return 0;
}

static unsigned clock_init(void)
{
    /* Leave CPU on HSI if the crystal does not start. Do not silently
       substitute RC timing for the intended independent reference. */
    RCC(0) |= 1;
    if (!ready(&RCC(0), 2, 2)) return 1;
    RCC(4) &= ~3u;
    if (!ready(&RCC(4), 12, 0)) return 2;
    RCC(0) &= ~(1u << 24);
    if (!ready(&RCC(0), 1u << 25, 0)) return 3;
    RCC(4) = 0;                 /* no AHB or APB clock division */
    RCC(0) &= ~((1u << 19) | (1u << 16));
    if (!ready(&RCC(0), 1u << 17, 0)) return 4;
    RCC(0) &= ~(1u << 18);      /* crystal, not a bypass input */
    RCC(0) |= 1u << 16;
    if (!ready(&RCC(0), 1u << 17, 1u << 17)) return 5;
    RCC(4) = 1;
    if (!ready(&RCC(4), 12, 4)) return 6;
    return 0;
}

static unsigned set_profile(unsigned id)
{
    const Profile *p = profiles + id;
    bus_stop();
    BRR = 3;
    CRL = (CRL & ~0xffu) | 0x22u;  /* low, GPIO push-pull */
    RCC(0x10) |= 3;
    RCC(0x10) &= ~3u;              /* reset TIM2 and TIM3 on every change */
    box.divider = p->divider;
    box.ticks = p->ticks;
    box.compare = p->a | ((uint32_t)p->b << 16);
    if (p->mode >= UART_BUS)
        return bus_start(p) ? 0 : 3;
    if (!p->divider) {
        if (p->mode == DC1) BSRR = 1;
        if (p->mode == DC2) BSRR = 2;
        return 0;
    }
    TIM(0x28) = p->divider - 1;
    TIM(0x2c) = p->ticks - 1;
    /* RM0008 Rev 21 p.414: continuous PWM needs OC1PE and OC2PE.
       Select preload before writing the widths, then latch both with UG
       before connecting the pins. OPM uses PWM2 without preload. */
    TIM(0x18) = p->mode == QUAD ? 0x3030 : p->mode == PULSE ? 0x7070 : 0x6868;
    TIM(0x34) = p->a;
    TIM(0x38) = p->b;
    TIM(0x14) = 1;
    TIM(0x10) = 0;
    unsigned slow = (p->mode == SLOW_PA0 || p->mode == SLOW10_PA0) ? 1 :
                    (p->mode == SLOW_PA1 || p->mode == SLOW10_PA1) ? 2 : 0;
    if (p->mode != QUAD && p->mode != PULSE)
        TIM(0x24) = p->ticks - 1; /* first PWM cycle starts on wrap */
    /* CC1E, CC2E and at most one polarity bit, CC1P or CC2P. */
    TIM(0x20) = p->mode == PWM_INV1 ? 0x13 : p->mode == PWM_INV2 ? 0x31 : 0x11;
    /* TIM2 AF push-pull on the fast pin. The slow pin, if present,
       stays GPIO, so TIM3 cannot drive any additional pin. */
    CRL = (CRL & ~0xffu) | (slow == 1 ? 0x92u : slow == 2 ? 0x29u : 0x99u);
    TIM(0x00) = p->mode == PULSE ? 9 : 1;
    if (slow) {
        SLOW(0x28) = (p->mode == SLOW10_PA0 || p->mode == SLOW10_PA1) ? 19 : 3;
        SLOW(0x2c) = 39999;
        SLOW(0x14) = 1;
        SLOW(0x00) = 1;
    }
    return slow;
}

static void fault(void)
{
    bus_stop();
    BRR = 3;
    CRL = (CRL & ~0xffu) | 0x22u;
    box.error = 0xff;
    for (;;) __asm__ volatile ("nop");
}

void Reset_Handler(void)
{
    __asm__ volatile ("cpsid i");
    REG(0xe000e010) = 0;           /* SysTick */
    REG(0xe000ed08) = 0x20000000;  /* VTOR */
    box.magic = box.request = box.ack = box.clock_hz = 0;
    RCC(0x18) |= 5;                /* GPIOA and AFIO */
    RCC(0x1c) |= 3;                /* TIM2 and TIM3 */
    (void)RCC(0x1c);
    set_profile(0);
    /* SWJ_CFG=000 keeps SWD enabled, TIM2_REMAP=00 selects PA0/PA1. */
    REG(0x40010004) &= ~((7u << 24) | (3u << 8));
    unsigned error = clock_init();
    box.error = error;
    if (!error) box.clock_hz = 8000000;
    __asm__ volatile ("dmb");
    box.magic = MAGIC;
    unsigned slow = 0, high = 0, sweep = 0, phase = 0, streaming = 0;
    for (;;) {
        if (streaming && (DMA(0) & DMA_TE2)) {
            streaming = set_profile(0);
            box.error = 8;          /* keep both outputs low until next command */
        }
        /* One step per TIM2 update, with both channels edge-aligned.
           The timer runs independently of the SWD connection. */
        if (sweep && (TIM(0x10) & 1u)) {
            TIM(0x10) = 0;
            if (++phase == 2 * HALF_SWEEP) phase = 0;
            unsigned x = phase <= HALF_SWEEP ? phase : 2 * HALF_SWEEP - phase;
            unsigned a = MIN_WIDTH + x * 2;
            unsigned b = PERIOD - a;
            TIM(0x34) = a;
            TIM(0x38) = b;
            box.compare = a | (b << 16);
        }
        /* Use timer phase, not a counted software delay. GPIO edges can
           lag by one loop, so these modes are for range and alias tests. */
        if (slow) {
            unsigned next = SLOW(0x24) >= 20000;
            if (next != high) {
                BSRR = next ? slow : slow << 16;
                high = next;
            }
        }
        unsigned cmd = box.request;
        if (cmd == box.ack || error)
            continue;
        sweep = phase = high = streaming = 0;
        unsigned id = cmd & 255;
        if ((cmd & 0xff000000u) != REQ_TAG || id >= LENGTH(profiles)) {
            slow = set_profile(0);
            box.error = 7;
        } else {
            slow = set_profile(id);
            if (slow == 3) {
                slow = set_profile(0);
                box.error = 8;
            } else {
                sweep = profiles[id].mode == SWEEP;
                streaming = profiles[id].mode >= UART_BUS;
                box.error = 0;
            }
        }
        __asm__ volatile ("dmb");
        box.ack = cmd;
    }
}

__attribute__((section(".vectors"), used))
const uintptr_t vectors[16] = {
    0x20005000u, (uintptr_t)Reset_Handler,
    [2 ... 15] = (uintptr_t)fault
};
