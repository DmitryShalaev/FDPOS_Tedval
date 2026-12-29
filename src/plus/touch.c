/* GT911, dedicated PG6/PG7 software I2C. Keep the existing reset,
   address selection and 16 ms scheduler. Never drive either wire high.
   Input releases the pin, output drives the preloaded low latch. */
#include <stdint.h>
typedef unsigned U;
typedef uint8_t B;
#define PG ((volatile U *)0x01c208d8u)
#define DOWN (*(volatile U *)0x42e68bb4u)
#define PREV (*(volatile U *)0x42e68bc0u)
#define PLACE(name) __attribute__((section("." #name), noinline))
enum { SDA = 1u<<24, SCL = 1u<<28, BOTH = SDA|SCL,
       DATA = 64, CLOCK = 128, STATUS = 0x814e, HELD = 1u<<31,
       EXPIRED = 250 };
static void (*const delay)(U) = (void *)0x40042d0c;
static U (*const read16)(U, B *, U) = (void *)0x400498d4;
static U (*const write16)(U, const B *, U) = (void *)0x400498c4;
extern U touchHeld, touchTick, touchBlocked;

#define PIN_MUX PG[0]
#define PIN_PORT PG[4]
#define PIN_HIGH_US 2
#include "i2c_pins.inc"

static U exchange(U addr, U len, B *buf, U n, U read)
{
    U error = 1;
    if (len>2 || !n || n>256) return 1;
    if (beginBus() || send(0xba) || (len==2 && send(addr>>8)) ||
        (len && send(addr))) goto done;
    if (read) {
        if (start(1) || send(0xbb)) goto done;
        for (U i=0; i<n; i++) {
            U value = 0;
            for (U j=0; j<8; j++) {
                U v = bit(0);
                if (v>1) goto done;
                value = 2*value + v;
            }
            U last = i+1 == n;
            if (bit(last ? 0 : SDA) != last) goto done;
            buf[i] = value;
        }
    } else {
        for (U i=0; i<n; i++)
            if (send(buf[i])) goto done;
    }
    error = 0;
done:
    return endBus() || error;
}

PLACE(touch_writer) U touchWrite(U addr, U width, B *buf, U n)
{
    return exchange(addr, width, buf, n, 0);
}

PLACE(touch_reader) U touchRead(U addr, U width, B *buf, U n)
{
    return exchange(addr, width, buf, n, 1);
}

static PLACE(touch_cancel) U cancelLocal(void)
{
    /* The original dispatcher tests both endpoints on release.
       Cancelling a contact must not activate its original button. */
    if (touchHeld) {
        DOWN = PREV = 0;
        touchHeld = 0;
    }
    touchBlocked = 1;
    return 0;
}

U touchSample(U now)
{
    B status, p[4], clear = 0;
    if (!read16(STATUS,&status,1) && (status & 0x80)) {
        U n = status & 15;
        if (n==1 && !(status&0x40) && read16(STATUS+2,p,4)) goto stale;
        if (write16(STATUS,&clear,1)) goto stale;
        if (n>1 || (status&0x40)) return cancelLocal();
        if (!n) {
            touchBlocked = touchHeld = 0;
            return 0;
        }
        if (touchBlocked) return 0;
        U x = p[0] + 256*p[1], y = p[2] + 256*p[3];
        if (x>1024 || y>600) return cancelLocal();
        touchTick = now;
        return touchHeld = HELD | (x>1021?1021:x) | ((y>599?599:y)<<16);
    }
stale:
    /* Bit 7 clear is not a finger-up report. Do not clear the
       controller. The UI can still service the independent USB latch. */
    if (touchHeld && now-touchTick >= EXPIRED) return cancelLocal();
    return touchHeld;
}
