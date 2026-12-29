/* Persistent user settings in the native 2 MiB SPI address space.
   Keep the manufacturer's big-endian fields and slot extensions intact.
   A transport fault is never a request to restore factory settings. */
#include <stdint.h>

typedef unsigned U;
typedef uint8_t B;
#define PART(name) __attribute__((section("." #name), noinline))
#define SYS ((B *)0x40544e68u)
#define W(off) (*(U *)(SYS+(off)))
#define SLOT SYS[0x7c0]
#define LANG SYS[0x7ac]
#define PAGE ((B *)0x408a526cu)
#define OLD ((B *)0x43bd8000u)
#define STAGES ((volatile U *)0x42e68ae0u)
#define CALL(addr) ((void (*)(void))(uintptr_t)(addr))()
#define SPI_READ ((int (*)(U, U, void *, U))0x40043620u)
#define SPI_WRITE ((int (*)(U, U, const void *, U))0x40043874u)
#define COPY ((void (*)(void *, const void *, U))0x40035724u)
#define DELAY ((void (*)(U))0x40042cf0u)
#define DIALOG ((void (*)(U, U, const char *, U))0x40034134u)
enum { PROFILE, LANGUAGE, SPURS, SWEEP, SERVICE, POWER, DAC };
enum { SECTOR = 4096, NATIVE = 317, EXTENSIONS = 4028, SEAL = 0x31504644 };
extern U crc(const void *, U);
typedef struct {
    B error, bootSlot, stop, protect;
    U failed;
} ConfigState;
extern volatile ConfigState configState;
#define STATE configState

/* Counts are serializer bytes, not sizes of the live C structures. */
typedef struct { uint16_t at, page, bytes, fn; } Record;
static const Record records[] = {
    {0x7c8, 0x1fa, NATIVE, 0},
    {0x7e4, 0x1f4, 9, 0x3a40},
    {0x7f0, 0x1ec, 14724, 0x3b0c},
    {0x7ec, 0x1f0, 6016, 0x3cd0},
    {0x7dc, 0x1f5, 16, 0x3dbc},
    {0x7c4, 0x1f3, 1, 0x3ec8},
    {0x7e8, 0x1f2, 12, 0x46e8}
};

static U address(U i)
{
    U k = i == PROFILE ? SLOT-1u : 0;
    if (k > 4)
        return 0;
    U a = (records[i].page-k)*SECTOR;
    return W(records[i].at+4*k) == a ? a : 0;
}

static U word(U off)
{
    U v;
    __builtin_memcpy(&v, PAGE+off, sizeof v);
    return __builtin_bswap32(v);
}

static U erased(const B *p, U n)
{
    while (n--)
        if (*p++ != 255)
            return 0;
    return 1;
}

static int error(U i)
{
    STATE.error = 1;
    STATE.failed |= 1u << i;
    return -1;
}

static int same(const B *p, const B *q)
{
    for (U j = 0; j < SECTOR; j += 4)
        if (*(const U *)(p+j) != *(const U *)(q+j))
            return 0;
    return 1;
}

static double real(U i)
{
    union { uint64_t bits; double d; } v;
    v.bits = ((uint64_t)word(i) << 32) | word(i+4);
    return v.d;
}

/* Early releases stored the result of a drag even outside the LCD.
   Accept such a profile. Repair only coordinates in the RAM copy after
   checking its original CRC. The grid and Bode also have native stops. */
static PART(config_markers) void markerLimits(void)
{
    for (U j=0; j<8; ++j) {
        U b = j/2, k = (b <= 1 ? 53+8*b : b == 2 ? 194 : 309) + (j&1)*4;
        int x = (int)word(k), lo = b <= 1 ? 12 : b == 2 ? 0 : 2;
        int hi = !b ? 950-12 : b == 1 ? 503-15 : b == 2 ? 966-1 : 867-2;
        U encoded = __builtin_bswap32((U)(x < lo ? lo : x > hi ? hi : x));
        __builtin_memcpy(PAGE+k, &encoded, 4);
    }
}

static PART(config_valid) U validProfile(void)
{
    /* Validate before the first field can change a running control.
       The time-base array is not populated until later in cold startup. */
    const B *p = PAGE;
    if (p[0] > 1 || p[1] > 1 || p[2] < 12 || p[2] > 42 || p[3] < 11 ||
        p[3] > 42 || p[4] > 1 || p[41] > 1 || p[42] > 1 ||
        (p[43]*256u+p[44]) > 503 || p[45] > 3 || p[46] > 100 ||
        p[47] > 1 || p[48] > 1 || p[49] > 8 || p[50] > 1)
        return 0;
    for (U k=21; k<=31; k+=10) {
        if (p[k] > 1 || p[k+1] > 1 || p[k+2] > 2 || p[k+3] >= SYS[0x1ba] ||
            p[k+9] > 2 || word(k+5)+32768 > 65535)
            return 0;
    }
    for (U k = 5; k <= 13; k += 8)
        if (word(k)+6000000u > 12000000u)
            return 0;
    if (p[170] > 14 || word(171) > 50000000 || word(175) > 5000 ||
        word(179)+2500 > 5000 || word(183)-1 > 998 || word(202) > 3)
        return 0;
    for (U k=206; k<=230; k+=8)
        if (word(k) || word(k+4) > 1000000000)
            return 0;
    double div = real(238), top = real(246);
    if (!(div >= 1 && div <= 260 && top >= -60 && top <= 260))
        return 0;
    U lo = word(288), hi = word(292);
    return word(280) <= 5000 && word(284)+2500 <= 5000 && lo >= 10 &&
           hi >= lo && hi <= 50000000 && word(296)-1 < 500;
}

/* DFP1 covers the native part only. A damaged Math, label or order
   extension follows its own pre-existing recovery path. Either intact
   copy of the marker requires a full check, including the slot number. */
static PART(config_seal) U validRecord(U i, U a, U save)
{
    U n = records[i].bytes;
    if (i == PROFILE) {
        if (save)
            markerLimits();
        if (!validProfile())
            return 0;
        U *p = (U *)(PAGE+320);
        U sum = crc(PAGE, NATIVE) ^ a;
        if (save) {
            p[0] = SEAL;
            p[1] = ~SEAL;
            p[2] = sum;
            p[3] = ~sum;
        } else if (p[0] == SEAL || p[1] == (U)~SEAL)
            return p[0] == SEAL && p[1] == (U)~SEAL && p[2] == sum && p[3] == ~sum;
        return 1;
    }
    if (i == LANGUAGE)
        return PAGE[0]-1u < 4 && word(1) <= 60 && word(1)%15 == 0;
    if (i == POWER)
        return PAGE[0]-1u < 5;
    if (i == DAC) {
        for (U j=0; j<12; j+=4)
            if ((word(j)&0x7fffffffu) >= 0x7f800000u)
                return 0;
    }
    /* Spur and Bode lookups also validate each active entry at use. */
    return !erased(PAGE, n);
}

/* Both sector reads use private scratch space. Preserve data outside
   the record, skip unchanged sectors and read back every changed one. */
PART(config_write) int recordStore(U i)
{
    STATE.error = 0;
    U a = address(i), n = records[i].bytes;
    U end = (n+SECTOR-1)&~(SECTOR-1);
    if (!a || !validRecord(i, a, 1) || SPI_READ(0,a,OLD,end))
        return error(i);
    if (i == PROFILE) {
        COPY(PAGE+NATIVE, OLD+NATIVE, 320-NATIVE);
        COPY(PAGE+336, OLD+336, EXTENSIONS-336);
    } else
        COPY(PAGE+n, OLD+n, end-n);
    for (U j=0; j<end; j+=SECTOR) {
        if (same(PAGE+j,OLD+j))
            continue;
        if (SPI_WRITE(0,a+j,PAGE+j,SECTOR) || SPI_READ(0,a+j,OLD+j,SECTOR) ||
            !same(PAGE+j,OLD+j))
            return error(i);
    }
    if (i == POWER)
        STATE.bootSlot = SLOT;
    return 0;
}

PART(config_read) int recordLoad(U i)
{
    STATE.error = 0;
    U a = address(i), n = records[i].bytes;
    if (!a || SPI_READ(0,a,PAGE,(n+SECTOR-1)&~(SECTOR-1)) || !validRecord(i,a,0)) {
        if (i == POWER)
            STATE.bootSlot = SLOT = 1;
        if (i == LANGUAGE)
            LANG = 2;
        return error(i);
    }
    if (i == PROFILE) {
        markerLimits();
        return 0;  /* v0.2.7 decodes the native and optional fields. */
    }
    U version = W(0);
    CALL(0x40067144u);
    CALL(0x40040000u+records[i].fn);
    if (i == LANGUAGE)
        W(0) = version; /* A different saved version must never factory-reset the device. */
    if (i == POWER)
        STATE.bootSlot = SLOT;
    return 0;
}

/* Cold boot has already run factory_defaults. Only a genuinely empty
   store is eligible for automatic creation of all five configurations.
   A service operation interrupted after a completed factory step can
   resume from the manufacturer's markers without erasing any profiles. */
PART(config_first) void recordFirst(void)
{
    U a = address(SERVICE);
    STATE.stop = STATE.protect = 0;
    STATE.failed = 0;
    if (!a || (SPI_READ(0,a,PAGE,SECTOR) && SPI_READ(0,a,PAGE,SECTOR)))
        goto failed;
    CALL(0x40067144u);
    CALL(0x40043dbcu);
    if (STAGES[0] == 0x5a5555a5u)
        return;
    if (!erased(PAGE,SECTOR)) {
        if (STAGES[0] == ~0u && STAGES[1] == 0xa5aa555au &&
            (STAGES[2] == ~0u || STAGES[2] == 0x5a5aa5aau) && STAGES[3] == ~0u) {
            STATE.protect = 1;
            return;
        }
        goto failed;
    }
    for (U j=0x1f3000; j<=0x1fa000; j+=SECTOR) {
        if (j != a && (SPI_READ(0,j,OLD,SECTOR) || !erased(OLD,SECTOR)))
            goto failed;
    }
    CALL(0x4003efacu);
    for (U j=1; j<=5; j++) {
        SLOT = j;
        CALL(0x4004435cu);
        if (STATE.error)
            goto failed;
    }
    SLOT = 1;
    CALL(0x40043eecu);
    if (STATE.error)
        goto failed;
    LANG = 2;
    CALL(0x40043a80u);
    if (!STATE.error)
        return;
failed:
    STATE.stop = 1;
    error(SERVICE);
}

PART(config_guard) U recordCheck(void)
{
    if (!STATE.stop)
        return STAGES[0];
    /* Do not invent a successful factory stage or rerun calibration
       on an unreadable service page. The SD updater runs before this.
       A tap explicitly retries from reset. */
    CALL(0x400342dcu);
    CALL(0x40034454u);
    DIALOG(510,300,"SPI error. Check flash. Tap to restart.",1);
    for (;;) {
        CALL(0x400498e4u);
        if (*(volatile B *)0x42e68bbcu == 2)
            CALL(0x40067574u);
        DELAY(20);
    }
}

PART(config_reset) void recordReset(U resume)
{
    if (!resume || !STATE.protect) {
        B language = LANG;
        CALL(0x4003efacu);
        LANG = language-1u < 4 ? language : 2;
        for (U j=5; j; --j) {
            SLOT = j;
            CALL(0x4004435cu);
            if (STATE.error)
                goto failed;
        }
        CALL(0x40043eecu);
        if (STATE.error)
            goto failed;
        CALL(0x40043a80u);
        if (STATE.error)
            goto failed;
    }
    CALL(0x40067574u);
    return;
failed:
    STATE.stop = 1;
    recordCheck();
}

/* Select a startup slot only after it can actually be loaded. Editing
   or reading a different slot must not move the startup highlight. */
PART(config_ui) U recordButtons(void)
{
    CALL(0x4002fd3cu);
    volatile B *buttons = (B *)0x42e61ff8u;
    U mode = *(volatile B *)0x42e64587u;
    for (U j=0; j<5; j++) {
        U key = 0x124+j*10;
        if (buttons[key] != 2)
            continue;
        buttons[key] = buttons[0] = 0;
        if (mode-1 > 2)
            break;
        SLOT = j+1;
        if (mode == 1)
            CALL(0x4004435cu);
        else {
            CALL(0x400443d4u);
            if (mode == 3 && !STATE.error)
                CALL(0x40043eecu);
        }
        SLOT = STATE.bootSlot ? STATE.bootSlot : 1;
        if (!STATE.error)
            return 1;
        DIALOG(510,300,LANG == 3 ? "Ошибка профиля SPI" : "SPI profile error",1);
        DELAY(900);
        return 2;
    }
    return 0;
}
