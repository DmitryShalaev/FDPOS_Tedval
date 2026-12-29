/* SD storage for the stock SMHC driver. The existing card state and
   FatFs ABI are shared with USB mass storage. All block counts are
   numbers of 512-byte sectors, never the address of the last sector. */
#include <stdint.h>

typedef unsigned U;
typedef uint8_t Byte;
typedef struct {
    U op, flags, argument, response[4];
} Command;
typedef struct {
    void *buffer;
    U direction, count, bytes;
} Data;
typedef struct {
    U reserved, sectors, kib, bytes;
    Byte mid, pad[31], product[32];
    U serial;
} Geometry;
_Static_assert(__builtin_offsetof(Geometry, serial) == 80, "SD info ABI");

#define SITE(name) __attribute__((section(".card_" name), noinline))
#define REG(a) (*(volatile U *)(a))
#define KIND REG(0x42e68cb8u)
#define RCA REG(0x42e68cbcu)
#define SECTORS REG(0x42e68cc0u)
#define INFO ((volatile Geometry *)0x42e68a18u)
#define ENABLED (REG(0x40095490u) == 1 && REG(0x4009548cu) == 512)
#define SCRATCH ((Byte *)0x427eb680u)
#define COPY ((void (*)(void *, const void *, U))0x40035724u)
#define SLEEP_MS ((void (*)(U))0x400675acu)
#define CMD ((int (*)(U, Command *, Data *, U, U, U))0x4006810cu)
#define INIT ((int (*)(U))0x40068918u)
#define SETUP ((int (*)(U, Command *, U))0x4006840cu)

enum { OK, ERROR, PROTECTED, NOT_READY, BAD_PARAM };
enum { SDHC = 1, SDSC = 2, MMC = 3, BLOCK = 512, CHUNK = 128 };

/* R1 flags in operating states, excluding the state, READY and APP_CMD. */
static inline int r1(Command *cmd)
{
    return (cmd->response[0] & 0xfff9a008u) ? -1 : 0;
}

SITE("bounds") int cardRange(U start, U count)
{
    U n = SECTORS;
    if (KIND != SDHC && n > (1u << 23))
        n = 1u << 23;      /* byte-addressed, 32-bit command argument */
    return !count || start >= n || count > n - start ? -1 : 0;
}

/* Data-over is a host event. A successful write also needs a card
   in TRAN with no programming or write-protect error (CMD13). */
SITE("poll") static int written(U port, Command *cmd)
{
    for (U i = 0; i < 1000; i++) {
        if (CMD(port, cmd, 0, 13, RCA, 5) || r1(cmd))
            return -1;
        if ((cmd->response[0] & 0x1f00) == 0x0900)
            return 0;
        SLEEP_MS(1);
    }
    return -1;
}

SITE("transfer") int cardTransfer(U port, U start, U count, void *buf, U write)
{
    if (port || !buf || ((uintptr_t)buf & 3) || count > 2048 || cardRange(start, count))
        return -1;         /* at most 256 descriptors of 4096 bytes */
    Command cmd;
    int error = CMD(port, &cmd, 0, 7, RCA, 13);
    if (error)
        return error;
    if (KIND != SDHC)
        start *= BLOCK;
    Data data = { buf, write + 1, count, BLOCK };
    U op = (write ? 24 : 17) + (count > 1);
    if (!(error = r1(&cmd)))
        error = CMD(port, &cmd, &data, op, start, 13);
    if (!error)
        error = r1(&cmd);
    if (!error && write)
        error = written(port, &cmd);
    int end = CMD(port, &cmd, 0, 7, 0, 0);
    return error ? error : end;
}

SITE("disk_access") U cardDisk(U drive, Byte *buf, U start, U count, U write)
{
    if (drive || !buf || !count || count > (UINT32_MAX - (uintptr_t)buf) / BLOCK)
        return BAD_PARAM;
    if (!ENABLED || !SECTORS)
        return NOT_READY;
    if (cardRange(start, count))
        return BAD_PARAM;
    while (count) {
        U n = count > CHUNK ? CHUNK : count;
        if (write)
            COPY(SCRATCH, buf, n * BLOCK);
        if (cardTransfer(0, start, n, SCRATCH, write))
            return ERROR;
        if (!write)
            COPY(buf, SCRATCH, n * BLOCK);
        buf += n * BLOCK;
        count -= n;
        start += n;
    }
    return OK;
}

SITE("control") U cardControl(U drive, U op, void *out)
{
    if (drive || op > 3 || (!out && op))
        return BAD_PARAM;
    if (!ENABLED || !SECTORS)
        return NOT_READY;
    if (op == 2)
        *(uint16_t *)out = BLOCK;
    else if (op)
        *(U *)out = op == 1 ? SECTORS : 1;
    return OK;     /* synchronous writes */
}

SITE("initialize") U cardInitialize(U drive)
{
    if (drive)
        return 1;
    INFO->sectors = SECTORS = 0;
    if (!ENABLED || INIT(drive) || !SECTORS)
        return 1;    /* STA_NOINIT */
    return OK;
}

SITE("parse") int cardGeometry(U port, Command *cmd, volatile Geometry *info)
{
    SECTORS = info->sectors = info->kib = info->bytes = 0;
    if (CMD(port, cmd, 0, 9, RCA, 7))
        return -1;
    /* R2: RESP3 contains bits 127..96, RESP0 bits 31..0. */
    U high = cmd->response[3] >> 30, a = cmd->response[2], b = cmd->response[1];
    U sectors;
    if (KIND == SDHC && high == 1) {
        U size = ((a & 63) << 16) | (b >> 16);
        sectors = (size + 1) << 10;
    } else if ((KIND == SDSC && !high) || KIND == MMC) {
        U size = ((a & 1023) << 2) | (b >> 30);
        U bits = (a >> 16) & 15, mul = (b >> 15) & 7;
        if (bits < 9 || bits > 11)
            return -1;
        sectors = (size + 1) << (bits + mul + 2 - 9);
    } else {
        return -1;
    }
    if (!sectors || CMD(port, cmd, 0, 10, RCA, 7))
        return -1;  /* includes 2^32 sectors, outside this FatFs ABI */
    U mid = cmd->response[3], name = cmd->response[2];
    U lo = cmd->response[0], hi = cmd->response[1];
    info->mid = mid >> 24;
    info->product[0] = mid;
    for (U i = 0; i < 4; i++)
        info->product[i + 1] = name >> (24 - 8*i);
    info->product[5] = KIND == MMC ? hi >> 24 : 0;
    info->product[6] = 0;
    info->serial = KIND == MMC ? (hi << 16 | lo >> 16) : (hi << 8 | lo >> 24);
    info->bytes = BLOCK;
    info->kib = sectors >> 1;
    info->sectors = SECTORS = sectors;
    return 0;
}

SITE("aux") int cardSetBlock(U port, Command *cmd)
{
    int error = CMD(port, cmd, 0, 16, BLOCK, 13);
    if (!error)
        error = r1(cmd);
    int end = CMD(port, cmd, 0, 7, 0, 0);
    return error ? error : end;
}

/* The board already has four wired lines. The default SD timing is
   sufficient at 25 MHz. Only widen when the SCR advertises 4-bit mode
   and the card acknowledges both the application prefix and ACMD6. */
SITE("bus") int cardSetup(U port, Command *cmd, U wide)
{
    if (CMD(port, cmd, 0, 7, RCA, 13))
        return -1;
    if (r1(cmd))
        goto fail;
    if (KIND != MMC) {
        U scr[2];
        Data data = { scr, 1, 1, sizeof(scr) };
        if (CMD(port, cmd, 0, 55, RCA, 5) || r1(cmd) || !(cmd->response[0] & 32) ||
            CMD(port, cmd, &data, 51, 0, 5) || r1(cmd))
            goto fail;
        if (wide && (((Byte *)scr)[1] & 4)) {
            if (CMD(port, cmd, 0, 55, RCA, 5) || r1(cmd) || !(cmd->response[0] & 32) ||
                CMD(port, cmd, 0, 6, 2, 5) || r1(cmd))
                goto fail;
            ((void (*)(U, U))0x40067cfcu)(port, 1);
        }
        if (((int (*)(U, U))0x4006797cu)(port, 25000000))
            goto fail;
        SLEEP_MS(10);
    }
    return cardSetBlock(port, cmd);
fail:
    CMD(port, cmd, 0, 7, 0, 0);
    return -1;
}

/* Original initial clock and voltage mask. Only R2 contains 136 bits.
   R3 (OCR) has no CRC. R6 and R7 are 48-bit replies with a CRC. */
SITE("start") int cardIdentify(U port)
{
    Command cmd;
    KIND = RCA = SECTORS = INFO->sectors = 0;
    if (CMD(port, &cmd, 0, 0, 0, 0))
        return -1;
    SLEEP_MS(20);
    int modern = !CMD(port, &cmd, 0, 8, 0x155, 5);
    SLEEP_MS(30);
    if (modern && (cmd.response[0] & 0xfff) != 0x155)
        return -1;
    if (!modern) {
        if (CMD(port, &cmd, 0, 0, 0, 0))
            return -1;
        SLEEP_MS(20);
    }
    U kind = SDSC;
    for (U poll = 0; ; poll++) {
        if (poll == 1200)
            return -1;
        if (kind != MMC && CMD(port, &cmd, 0, 55, 0, 5)) {
            if (modern || poll || CMD(port, &cmd, 0, 0, 0, 0))
                return -1;
            kind = MMC;
            SLEEP_MS(2);
        }
        U arg = kind == MMC ? 0x80ff8000u : modern ? 0x40ff8000u : 0xff8000u;
        if (CMD(port, &cmd, 0, kind == MMC ? 1 : 41, arg, 1))
            return -1;
        U ocr = cmd.response[0];
        if (ocr >> 31) {
            if (!(ocr & 0xff8000) || (!modern && (ocr & (1u << 30))))
                return -1;
            if (modern && (ocr & (1u << 30)))
                kind = SDHC;
            break;
        }
        SLEEP_MS(1);
    }
    if (CMD(port, &cmd, 0, 2, 0, 7))
        return -1;
    for (U i = 0; i < 4; i++)
        REG(0x42e68c00u + i * 4) = cmd.response[3 - i];
    U rca = kind == MMC ? 0x10000u : 0;
    if (CMD(port, &cmd, 0, 3, rca, 5))
        return -1;
    if (kind != MMC) {
        rca = cmd.response[0] & 0xffff0000u;
        if (!rca || (cmd.response[0] & 0xe000))
            return -1;
    }
    RCA = rca;
    KIND = kind;
    if (cardGeometry(port, &cmd, INFO) || SETUP(port, &cmd, 1)) {
        KIND = RCA = SECTORS = INFO->sectors = 0;
        return -1;
    }
    return 0;
}
