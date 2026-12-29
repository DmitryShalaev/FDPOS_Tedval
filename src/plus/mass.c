/* USB Mass Storage Bulk-Only Transport. Keep the existing high-speed
   descriptor, LUN 0, inquiry identity, EP0 path and SD medium. EP1 has
   one outstanding command. No host length is used as a DRAM offset. */
#include <stdint.h>

typedef unsigned U;
typedef uint8_t Byte;
typedef struct {
    U signature, tag, size;
    Byte flags, lun, length, command[16];
} Cbw;
typedef struct {
    U signature, tag, residue;
    Byte status;
} Csw;
typedef struct {
    U lba, left, meaningful, offset, loaded;
} Stream;
_Static_assert(__builtin_offsetof(Cbw, command) == 15 &&
               __builtin_offsetof(Csw, status) == 12 && sizeof(Stream) <= 24, "BOT ABI");
#define SITE(name) __attribute__((section(".mass_" name), noinline))
#define REG(a) (*(volatile U *)(a))
#define BYTE(a) (*(volatile Byte *)(a))
#define CB ((Cbw *)0x42e68b90u)
#define CS ((Csw *)0x42e68c10u)
#define IO ((Stream *)0x42e68c7cu)
#define BUFFER ((Byte *)0x42e08080u)     /* aligned, first half of original 64 KiB */
#define SENSE ((Byte *)0x40095400u)
#define STAGE BYTE(0x42e68d1du)
#define FLAGS BYTE(0x42e68d1cu)
#define MODE BYTE(0x42e68d1fu)
#define LUN BYTE(0x42e68d23u)
#define COUNT REG(0x42e68d10u)
#define SECTORS REG(0x42e68cc0u)
#define ENABLED (REG(0x40095490u) == 1 && REG(0x4009548cu) == 512)
#define MPS REG(0x40095474u)
#define COPY ((void (*)(void *, const void *, U))0x40035724u)
#define CLEAR ((void (*)(void *, U, U))0x400356e4u)
#define TX ((int (*)(U, const void *, U))0x4006ab30u)
#define EP0 ((void (*)(U, const void *, U))0x4006aa28u)
#define GET_EP ((U (*)(void))0x4006c5c0u)
#define SET_EP ((void (*)(U))0x4006c5ccu)
#define STALL ((void (*)(U))0x4006c8b4u)

enum { COMMAND, DATA_OUT, DATA_IN, LAST_IN, STATUS, RESET = 6 };
enum { PASS, FAILED, PHASE };
enum { BLOCK = 512, CHUNK = 64 * BLOCK };
extern int cardTransfer(U, U, U, void *, U);

static inline U min(U x, U y) { return x < y ? x : y; }
static inline U big16(const Byte *p) { return ((U)p[0] << 8) | p[1]; }
static inline U packet(void) { return MPS == 64 ? 64 : BLOCK; }

SITE("state") U massBusReset(void)
{
    if (MODE == 4) {
        STAGE = COMMAND;
        IO->left = IO->meaningful = IO->offset = IO->loaded = 0;
        SENSE[2] = SENSE[12] = CS->status = PASS;
    }
    return 0;
}

SITE("capacity") void massGeometry(void)
{
    U n = ENABLED ? SECTORS : 0;
    REG(0x42e68d0cu) = BLOCK;
    COUNT = n;
    REG(0x42e68c60u) = n << 9;
    REG(0x42e68c64u) = n >> 23;
    LUN = 0;
    STAGE = COMMAND;
}

SITE("setup") void massRequest(const Byte *p)
{
    if (MODE != 4)
        return;
    if (!(p[2] | p[3] | p[4] | p[5] | p[7])) {
        if (p[0] == 0xa1 && p[1] == 0xfe && p[6] == 1) {
            LUN = 0;
            EP0(0, (const void *)&LUN, 1);
            return;
        }
        if (p[0] == 0x21 && p[1] == 0xff && !p[6]) {
            massBusReset();
            ((void (*)(U))0x4006ab24u)(1);  /* service RX + DATAEND */
            ((void (*)(U))0x4006ac5cu)(0);
            return;
        }
    }
    STALL(1);
}

/* Invalid CBW: halt IN and ignore OUT until Reset Recovery (BOT 6.6.1).
   No token or transfer length is taken from a short packet. */
SITE("recover") static void recover(void)
{
    STAGE = RESET;
    U old = GET_EP();
    SET_EP(1);
    STALL(2);
    SET_EP(old);
}

SITE("error") static void failed(U key, U code)
{
    CS->status = FAILED;
    IO->meaningful = 0;
    SENSE[2] = key;
    SENSE[12] = code;
}

SITE("send") static void finish(void)
{
    STAGE = STATUS;
    if (TX(1, CS, 13))
        recover();
}

/* BOT 6.7.2. Any missing bytes are fill, never bytes left over from
   a previous command. Residue counts the bytes that were not useful. */
SITE("in_data") static void nextIn(void)
{
    U size = min(packet(), IO->left);
    if (IO->meaningful && IO->offset == IO->loaded) {
        U n = min(IO->meaningful, CHUNK);
        IO->offset = 0;
        if (cardTransfer(0, IO->lba, n / BLOCK, BUFFER, 0)) {
            FLAGS |= 8;
            failed(3, 0x11);     /* UNRECOVERED READ ERROR */
        } else {
            IO->loaded = n;
            IO->lba += n / BLOCK;
        }
    }
    U actual = min(size, IO->meaningful);
    Byte *p = BUFFER + (actual ? IO->offset : 0);
    if (actual < size)
        CLEAR(p + actual, 0, size - actual);
    IO->offset += actual;
    IO->meaningful -= actual;
    IO->left -= size;
    CS->residue -= actual;
    FLAGS |= 2;
    STAGE = IO->left ? DATA_IN : LAST_IN;
    if (TX(1, p, size))
        recover();
}

SITE("complete") void massIn(void)
{
    FLAGS |= 16;
    if (STAGE == DATA_IN)
        nextIn();
    else if (STAGE == LAST_IN)
        finish();
    else if (STAGE == STATUS)
        STAGE = COMMAND;
}

/* BOT 6.7.3. Never commit a partial block or decrement the residue
   until the card has confirmed programming. Consume the remainder of
   a failed transfer without issuing any more writes. */
SITE("out_data") static void nextOut(const Byte *p, U size)
{
    if (!size || size != min(IO->left, packet())) {
        CS->status = PHASE;
        finish();
        return;
    }
    FLAGS |= 1;
    U n = min(size, IO->meaningful);
    IO->left -= size;
    if (n) {
        COPY(BUFFER + IO->offset, p, n);
        IO->offset += n;
        IO->meaningful -= n;
        if (IO->offset == CHUNK || !IO->meaningful) {
            U blocks = IO->offset / BLOCK;
            if (cardTransfer(0, IO->lba, blocks, BUFFER, 1)) {
                FLAGS |= 4;
                failed(3, 0x0c);     /* WRITE ERROR */
            } else {
                CS->residue -= IO->offset;
                IO->lba += blocks;
            }
            IO->offset = 0;
        }
    }
    if (!IO->left)
        finish();
}

static void reply(U size, U allocation)
{
    IO->loaded = IO->meaningful = min(size, allocation);
}

static void big32(U offset, U value)
{
    *(U *)(BUFFER + offset) = __builtin_bswap32(value);
}

SITE("scsi") static void scsi(void)
{
    const Byte *c = CB->command;
    U op = c[0], n = big16(c + 7);
    if (CB->length < (op < 0x20 ? 6u : 10u)) {
        failed(5, 0x24);
        return;
    }
    if (op == 0x03) {           /* REQUEST SENSE */
        COPY(BUFFER, SENSE, 18);
        SENSE[2] = SENSE[12] = 0;
        reply(18, c[4]);
        return;
    }
    if (op == 0x12) {           /* INQUIRY, optional supported VPD page list */
        U alloc = big16(c + 3);
        if (c[2] || (c[1] & 0xfe)) {
            failed(5, 0x24);
        } else if (c[1]) {
            big32(0, 1);
            BUFFER[4] = 0;
            reply(5, alloc);
        } else {
            COPY(BUFFER, (const void *)0x400952f8u, 36);
            BUFFER[4] = 31;
            reply(36, alloc);
        }
        return;
    }
    if (!ENABLED || !COUNT || COUNT != SECTORS) {
        failed(2, 0x3a);
        return;
    }
    switch (op) {
    case 0x00:                  /* TEST UNIT READY */
    case 0x1b:                  /* START STOP UNIT */
    case 0x1e:                  /* PREVENT ALLOW MEDIUM REMOVAL */
    case 0x35:                  /* SYNCHRONIZE CACHE: no deferred writes */
        break;
    case 0x1a:
        big32(0, 3u << 24);
        reply(4, c[4]);
        break;
    case 0x5a:
        big32(0, 6u << 16);
        big32(4, 0);
        reply(8, n);
        break;
    case 0x23:                  /* READ FORMAT CAPACITIES */
        big32(0, 8);
        big32(4, COUNT);
        big32(8, (2u << 24) | BLOCK);
        reply(12, n);
        break;
    case 0x25:                  /* READ CAPACITY(10) */
        big32(0, COUNT - 1);
        big32(4, BLOCK);
        reply(8, 8);
        break;
    case 0x28: case 0x2a: case 0x2f: {
        U start = big16(c + 2) << 16 | big16(c + 4);
        if (!n)
            break;
        if (start >= COUNT || n > COUNT - start) {
            failed(5, 0x21);
        } else if (op == 0x2f) {
            /* VERIFY without BYTCHK. Limit work per interrupt. */
            if ((c[1] & 6) || n > CHUNK / BLOCK)
                failed(5, 0x24);
            else if (cardTransfer(0, start, n, BUFFER, 0))
                failed(3, 0x11);
        } else {
            IO->lba = start;
            IO->meaningful = n * BLOCK;
        }
        break;
    }
    default:
        failed(5, 0x20);
    }
}

SITE("host") void massOut(const Byte *p, U size)
{
    FLAGS |= 16;
    if (STAGE == RESET)
        return;
    if (STAGE == DATA_OUT) {
        nextOut(p, size);
        return;
    }
    if (STAGE != COMMAND || size != 31) {
        recover();
        return;
    }
    COPY(CB, p, 31);
    if (CB->signature != 0x43425355 || CB->lun || (CB->flags & 127) ||
        !CB->length || CB->length > 16) {
        recover();
        return;
    }
    CS->signature = 0x53425355;
    CS->tag = CB->tag;
    CS->residue = IO->left = CB->size;
    CS->status = PASS;
    IO->offset = IO->loaded = IO->meaningful = 0;
    scsi();
    U incoming = CB->flags >> 7;
    if (IO->meaningful && (IO->meaningful > IO->left ||
                           incoming == (CB->command[0] == 0x2a))) {
        IO->meaningful = 0;
        CS->status = PHASE;
    }
    if (!IO->left)
        finish();
    else if (incoming)
        nextIn();
    else
        STAGE = DATA_OUT;
}
