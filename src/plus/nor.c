/* V3s SPI0 peripheral and application-side serial NOR writes.
   Keep the installed clock, pins, select/deselect and address mode.
   An absent peripheral or stalled timer cannot hold the main loop. */
#include <stdint.h>

typedef unsigned U;
typedef uint8_t B;
#define CODE(name) __attribute__((section("." #name),noinline))
#define REG(n) (*(volatile U *)(0x01c68000u + (n)))
#define GCR REG(4)
#define TCR REG(8)
#define ISR REG(0x14)
#define FSR REG(0x1c)
#define TX REG(0x200)
#define RX REG(0x300)
#define TICK (*(volatile U *)0x42e68cd8u)
#define SELECT ((void (*)(U))0x4004302cu)
#define DROP ((void (*)(U))0x40043088u)
#define SET_COUNTS ((void (*)(U,U,U))0x400430e8u)
#define XCH ((void (*)(U))0x40043138u)
#define READ ((int (*)(U,U,void *,U))0x40043620u)
#define WRITE ((int (*)(U,U,const void *,U))0x40043874u)
#define TRANSFER ((int (*)(U,const void *,void *,U))0x40043330u)
#define OLD ((B *)0x42e5e010u)
#define ADR4 (*(volatile U *)0x42e68cd4u)
#define SLAVE (*(volatile U *)0x42e68cd0u)
enum { START = 1u<<31, FIFO_ERROR = 0xf00, SECTOR = 4096, PAGE = 256, FLASH = 0x200000 };

CODE(nor_reset) int spiReset(volatile U *control)
{
    for (U j=0; j<65536; j++)
        if (!(*control & START))
            return 0;
    return -1;
}

/* FIFO counts are bytes even for 32-bit port accesses. The controller
   receives dummy bytes on writes too (DHB=0). Drain before returning.
   After an aborted exchange only a fresh SPI initialization may write. */
CODE(nor_exchange) int spiTransfer(U dev, const B *tx, B *rx, U n)
{
    U slave = SLAVE;
    if (dev || !n || n >= (1u<<24) || !(GCR & 1) || (GCR & START))
        return -1;
    U left = n, budget = 65536;
    ISR = FIFO_ERROR;
    if (!slave) {
        if ((TCR & START) || !(GCR & 2))
            goto failed;
        SET_COUNTS(0,tx ? n : 0,n);
        XCH(0);
    }
    while (left) {
        U block = left < 32 ? left : 32;
        if (tx) {
            while (((FSR >> 16)&255) > 64-block)
                if (!--budget)
                    goto failed;
            if (block == 32) {
                for (U j=0; j<32; j+=16) {
                    U v;
                    __builtin_memcpy(&v,tx+j,4); TX = v;
                    __builtin_memcpy(&v,tx+j+4,4); TX = v;
                    __builtin_memcpy(&v,tx+j+8,4); TX = v;
                    __builtin_memcpy(&v,tx+j+12,4); TX = v;
                }
            } else {
                for (U j=0; j<block; j++)
                    *(volatile B *)&TX = tx[j];
            }
            tx += block;
        }
        while ((FSR & 255) < block)
            if (!--budget)
                goto failed;
        if (block == 32) {
            for (U j=0; j<32; j+=16) {
                U a = RX, b = RX, c = RX, d = RX;
                if (rx) {
                    __builtin_memcpy(rx+j,&a,4);
                    __builtin_memcpy(rx+j+4,&b,4);
                    __builtin_memcpy(rx+j+8,&c,4);
                    __builtin_memcpy(rx+j+12,&d,4);
                }
            }
        } else {
            for (U j=0; j<block; j++) {
                B v = *(volatile B *)&RX;
                if (rx)
                    rx[j] = v;
            }
        }
        if (rx)
            rx += block;
        left -= block;
        budget = 65536;
    }
    if (!slave)
        while (TCR & START)
            if (!--budget)
                goto failed;
    if (!(ISR & FIFO_ERROR))
        return (int)n;
failed:
    GCR = START;
    spiReset(&GCR);
    return -1;
}

/* Status from 05h. Wait at most 1.2 s, with a second, finite limit if
   the 1 ms interrupt is absent. Never use a stale response byte. */
static CODE(nor_status) int status(void)
{
    U start = TICK;
    for (U j=0; j<524288; j++) {
        B cmd = 5, s = 0xff;
        SELECT(0);
        int bad = TRANSFER(0,&cmd,0,1) != 1 || TRANSFER(0,0,&s,1) != 1;
        DROP(0);
        if (bad)
            break;
        if (!(s & 1))
            return s;
        if (TICK-start >= 1200)
            break;
    }
    return -1;
}

/* WREN, status (require WEL), erase or one aligned Page Program.
   Wait for BUSY=0 and WEL=0 before another instruction. */
static CODE(nor_issue) int issue(U a, const B *p)
{
    B wren = 6, cmd[5];
    SELECT(0);
    int bad = TRANSFER(0,&wren,0,1) != 1;
    DROP(0);
    if (bad || (status()&3) != 2)
        return -1;
    int n = ADR4 ? 5 : 4;
    cmd[0] = (p ? 2 : 32) + (n == 5 ? (p ? 16 : 1) : 0);
    for (int j=n-1; j>0; j--) {
        cmd[j] = a;
        a >>= 8;
    }
    SELECT(0);
    bad = TRANSFER(0,cmd,0,n) != n || (p && TRANSFER(0,p,0,PAGE) != PAGE);
    DROP(0);
    return bad || (status()&3) ? -1 : 0;
}

/* Keep the original read/modify/write ABI, including writes that cross
   a sector. Carry the old neighbours into a separate aligned page before
   any erase. OLD is the stock NOR scratch buffer, MERGED is the spare
   4 KiB between the settings readback and the calibration snapshot. */
#define MERGED ((B *)0x43bdc000u)
#define COPY ((void (*)(void *,const void *,U))0x40035724u)

static U load(const B *src)
{
    U v;
    __builtin_memcpy(&v,src,sizeof v);
    return v;
}

CODE(nor_write) int spiWrite(U dev, U a, const B *src, U size)
{
    uintptr_t p = (uintptr_t)src;
    if (dev || !size || size > FLASH || a > FLASH-size ||
        p < 0x40000000u || p > 0x44000000u-size ||
        (p < (uintptr_t)OLD+SECTOR && p+size > (uintptr_t)OLD) ||
        (p < (uintptr_t)MERGED+SECTOR && p+size > (uintptr_t)MERGED) ||
        status() < 0)
        return -1;
    while (size) {
        U here = a & ~(SECTOR-1), start = a-here;
        U count = size < SECTOR-start ? size : SECTOR-start;
        if (READ(0,here,OLD,SECTOR))
            return -1;
        const B *next = src;
        if (count != SECTOR) {
            COPY(MERGED,OLD,SECTOR);
            COPY(MERGED+start,src,count);
            next = MERGED;
        }
        U changes = 0, used = 0;
        for (U j=0; j<SECTOR; j+=4) {
            U old = load(OLD+j);
            changes |= old ^ load(next+j);
            used |= ~old;
        }
        if (changes) {
            if (used && issue(here,0))
                return -1;
            for (U j=0; j<SECTOR; j+=PAGE) {
                U k=0;
                while (k<PAGE && load(next+j+k) == ~0u)
                    k += 4;
                if (k<PAGE && issue(here+j,next+j))
                    return -1;
            }
        }
        /* The two calibration writers and the settings code read back
           their sectors independently. Verify the update flag here. */
        if (changes && here == 0xa8000) {
            if (READ(0,here,OLD,SECTOR))
                return -1;
            for (U j=0; j<SECTOR; j+=4)
                if (load(OLD+j) != load(next+j))
                    return -1;
        }
        a += count;
        src += count;
        size -= count;
    }
    return 0;
}
