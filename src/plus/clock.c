/* MS5351M, two PLLs with an integer output divider. Keep the factory
   reference, clock domains, drive strengths and per-PLL reset masks. */
#include <stdint.h>
#include "clock.h"
#include "api.h"

typedef unsigned U;
typedef uint8_t B;
#define LOC(name) __attribute__((section("." #name), noinline))
#define REG(a) (*(volatile U *)(a))
#define PE ((volatile U *)0x01c20890u)
#define PIN_MUX PE[2]
#define PIN_PORT PE[4]
#define PIN_HIGH_US 1
#define TICKS REG(0x42e68cd8u)
enum { SDA = 1u<<20, SCL = 1u<<16, BOTH = SDA|SCL,
       DATA = 1u<<21, CLOCK = 1u<<20, REFERENCE = 25000000, MAX_DEN = 1048575 };
static void (*const delay)(U) = (void *)0x40042d0c;
#include "i2c_pins.inc"

/* Register address auto-increments within a block (MS5351M v1.1, 2.5).
   Release SDA on the ninth clock, including after the final byte. */
LOC(clock_block) U clockBlock(U reg, const B *data, U n)
{
    U error = beginBus() || send(0xc0) || send(reg);
    for (U i=0; !error && i<n; i++)
        error = send(data[i]);
    return endBus() || error;
}

/* Return the closest fraction to remainder / REFERENCE. Convergents have
   denominators <= REFERENCE, so only the final comparison needs 64 bits.
   At the 20-bit bound compare the last convergent with the intermediate
   one whose denominator is largest while still representable. */
static LOC(clock_ratio) void ratio(B *out, U vco)
{
    U p0 = 0, q0 = 1, p1 = 1, q1 = 0;
    U n = vco % REFERENCE, d = REFERENCE;
    while (d) {
        U a = n/d, q = q0 + a*q1;
        if (q > MAX_DEN) {
            U k = (MAX_DEN-q0)/q1;
            q = q0+k*q1;
            if ((uint64_t)(n-k*d)*q1 < (uint64_t)d*q) {
                p1 = p0+k*p1;
                q1 = q;
            }
            break;
        }
        U p = p0 + a*p1;
        p0 = p1;
        q0 = q1;
        p1 = p;
        q1 = q;
        U r = n-a*d;
        n = d;
        d = r;
    }
    /* A request only a few hertz above the divide-by-four boundary
       could round to 24 exactly. MS5351M 3.2 specifies 24+1/1048575. */
    if (vco/REFERENCE == 24 && !p1) {
        p1 = 1;
        q1 = MAX_DEN;
    }
    U b = p1*128;
    U x = (vco/REFERENCE - 4)*128 + b/q1, y = b%q1;
    out[0] = q1>>8;
    out[1] = q1;
    out[2] = x>>16;
    out[3] = x>>8;
    out[4] = x;
    out[5] = ((q1>>12)&0xf0) | (y>>16);
    out[6] = y>>8;
    out[7] = y;
}

static LOC(clock_regs) U registers(U ch, U vco, U div, U bits)
{
    B pll[8];
    ratio(pll,vco);
    U x = (div-4)*128;
    B ms[8] = {0, 1, bits | (x>>16), x>>8, x, 0, 0, 0};
    B reset = ch ? 0x80 : 0x20, control = ch ? 0x6f : 0x4f;
    return clockBlock(26+ch*8,pll,8) || clockBlock(42+ch*8,ms,8) ||
           clockBlock(177,&reset,1) || clockBlock(16+ch,&control,1);
}

LOC(clock_program) U clockProgram(U hz, U ch)
{
    /* DIV <= 1800 and OUT <= 128 require at least 2605 Hz for VCO
       above 600 MHz. The stock 2500 Hz fallback clocks a constant DAC
       table. The slowest live cycles use 4000 Hz or the x10 flag. */
    if (hz < 2605) hz = 2605;
    if (hz > 200000000) hz = 200000000;
    U f = hz, shift = 0;
    while (f < 1024000 && shift < 7) {
        f *= 2;
        ++shift;
    }
    U div = (900000000/f)&~1u;
    if (div > 1800) div = 1800;
    U bits = div == 4 ? 12 : shift<<4;
    U vco = f * div;
    U bad = 1;
    for (U i=0; i<2; ++i) {
        bad = registers(ch,vco,div,bits);
        if (!bad) break;
        OSC->failures[ch]++;
    }
    OSC->tick[ch] = TICKS;
    OSC->target[ch] = hz;
    OSC->hz[ch] = bad ? 0 : hz;
    OSC->failed[ch] = bad;
    if (ch)
        REG(0x42e68c68u) = bad ? 0 : vco;
    else
        REG(0x40544e68u+0x5f0) = OSC->hz[0];
    return bad;
}

/* Called only on an unacknowledged ADC-clock change. Don't arm the
   FPGA or advance a frame until the original setting is re-established. */
LOC(clock_recover) U clockRecover(void)
{
    if (TICKS-OSC->tick[0] < 500 || clockProgram(OSC->target[0],0))
        return 1;
    ((void (*)(U))0x40042cf0)(5);
    return 0;
}

/* The caller is about to send GEN to the FPGA. On a clock error always
   request a flat midscale table and remove the analog offset. */
LOC(clock_mute) void clockMute(void)
{
    gen_enabled = 0;
    ((void (*)(U,U,U))0x40049ec4)(0x14,4,0);
    ((void (*)(U))0x40049f1c)(0xb7);
    volatile uint16_t *dac = (volatile uint16_t *)0x42e4093au;
    for (U i=0; i<2000; ++i) dac[i] = 8192;
    *(volatile uint16_t *)0x42e4287au = 2000;
}
