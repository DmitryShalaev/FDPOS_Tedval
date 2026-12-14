/* Kept inside T3's unused part of the unrolled string initializer.
   No optional code can be called until its entire RAM image passes CRC32. */
#include <stdint.h>
#include "api.h"
typedef unsigned U;
#define CALL(p) ((void (*)(void))(p))()
#define TOUCH ((volatile unsigned char *)0x42e68bb0u)
#define SYS ((volatile unsigned char *)0x40544e68u)
volatile U ready = 0;
volatile const U required_crc = 0xab2156efu;
void boot(void)
{
    ready = 0;
    CALL(0x40051cf0u);
    if (((U (*)(U, U, void *, U))0x40043620u)(0, 0x7a000, (void *)EXT, NEXT))
        return;
    U sum = ~0u;
    for (U j = 0; j < NEXT; j++) {
        sum ^= ((volatile uint8_t *)EXT)[j];
        for (U k = 0; k < 8; k++)
            sum = (sum >> 1) ^ (0xedb88320u & -(sum & 1u));
    }
    if (~sum != required_crc)
        return;
    CALL(0x4003e6f4u);
    U z = 0;
    __asm__ volatile("dsb sy\n mcr p15,0,%0,c7,c5,0\n isb sy" ::"r"(z) : "memory");
    ready = 1;
}
void poll(void)
{
    if (ready && !TOUCH[23] && API->touch()) {
        TOUCH[12] = 0;
        return;
    }
    CALL(0x40052098u);
}
void repaint(void)
{
    if (ready && !TOUCH[23])
        API->pre();
    CALL(0x4003ca88u);
}
void present(void)
{
    if (ready && !TOUCH[23])
        API->paint();
    CALL(0x4003442cu);
}
void sample_scope(void)
{
    if (!ready) {
        CALL(0x400419ccu);
        return;
    }
    CALL(0x430613c7u);
    CALL(0x4305ee49u);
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
void shutdown(void)
{
    if (ready)
        API->shutdown();
    CALL(0x4004a1b4u);
}
unsigned qualify(unsigned a, unsigned b, unsigned c)
{
    return !ready || API->verify(a, b, c);
}
