/* Factory calibration and selection. Only the original service commands
   initiate a calibration. Preserve the references, mux, delays, table
   layout and rounding. Missing captures cannot become coefficients. */
#include <stdint.h>
#include <limits.h>

typedef unsigned U;
typedef int64_t I64;
#define AT(t, a) (*(volatile t *)(uintptr_t)(a))
#define S(t, o) AT(t, 0x40544e68u + (o))
#define B(o) S(uint8_t, o)
#define H(o) S(uint16_t, o)
#define W(o) S(uint32_t, o)
#define PROC(a) ((void (*)(void))(uintptr_t)(a))
#define ARG(a) ((void (*)(U))(uintptr_t)(a))
#define TOUCH(o) AT(uint8_t, 0x42e68bb0u + (o))
#define TICK AT(U, 0x42e68cd8u)
#define COPY ((void (*)(void *, const void *, U))0x40035724u)
#define CLEAR ((void (*)(void *, U, U))0x400356e4u)
#define APPLY PROC(0x4003e708)
#define WAIT ARG(0x40042cf0)

typedef struct {
    int gain[8][50], offset[8][50];
} Lanes;
typedef struct {
    /* The first 80 bytes are the active selection, never serialized. */
    int gain[2], offset[2], q[8], bias[8];
    int scale[2][20], shift[2][20];
    Lanes lanes[2];
} Calibration;
_Static_assert(sizeof(Calibration) == 6800 && __builtin_offsetof(Calibration, lanes) == 400,
               "factory calibration ABI");
#define CAL ((volatile Calibration *)0x42e53a0cu)
#define OLD ((void *)0x43bdd000u)
#define SAMPLES ((uint8_t *)0x429d3ab4u)
enum { COUNT = 2000, FLASH = 0x1fb000, TRIM = 0x1eb000, SECTOR = 4096,
       SERIALIZED = sizeof(Calibration) - 80 };

__attribute__((section(".factory_pick")))
void factoryPick(void)
{
    for (U k = 0; k < 2; k++) {
        U slot = B(0x41 + 196*k);
        if (slot >= 20)
            slot = 0;
        CAL->gain[k] = CAL->scale[k][slot];
        CAL->offset[k] = CAL->shift[k][slot];
    }
    U t = B(0x588), first = B(0x6ec), last = B(0x6ed);
    if (t > last)
        t = last;
    U row = t < first ? 0 : t - first;
    if (row >= 50)
        row = 49;
    volatile Lanes *v = &CAL->lanes[B(0x100) == 0];
    for (U i = 0; i < 8; i++) {
        CAL->q[i] = v->gain[i][row];
        CAL->bias[i] = v->offset[i][row];
    }
}

_Static_assert(SERIALIZED == 6720 && SERIALIZED <= 2*SECTOR, "serialized length");

/* Spare DDR between the native Bode table and the meter history.
   Keep the serialized calibration's neighbours byte-for-byte, even if a
   previously used serializer scratch buffer contains unrelated data. */
static int equal(const uint32_t *p, const uint32_t *q, U words)
{
    for (U i = 0; i < words; ++i)
        if (p[i] != q[i])
            return 0;
    return 1;
}

int factoryStore(U trim)
{
    uint32_t *serialized = (void *)0x408a526cu, *verify = (void *)0x43bd8000u;
    int (*readFlash)(U, U, void *, U) = (void *)0x40043620u;
    int (*writeFlash)(U, U, const void *, U) = (void *)0x40043874u;
    U base = trim ? TRIM : FLASH, sectors = trim ? 1 : 2;
    if (W(trim ? 0x7f4 : 0x7e0) != base || readFlash(0, base, verify, SECTOR*sectors))
        return 0;
    COPY(serialized, verify, SECTOR*sectors);
    PROC(0x40067134)();
    PROC(trim ? 0x400439a0 : 0x40044450)();
    for (U i = 0; i < sectors; ++i) {
        uint32_t *p = serialized+i*(SECTOR/4), *q = verify+i*(SECTOR/4);
        U address = base+i*SECTOR;
        if (equal(p, q, SECTOR/4))
            continue;
        if (writeFlash(0, address, p, SECTOR) ||
            readFlash(0, address, q, SECTOR) || !equal(p, q, SECTOR/4))
            return 0;
    }
    return 1;
}

/* Do not decode a stale serializer buffer on a failed SPI read. An
   entirely erased sector contains no usable calibration. */
int factoryLoad(U trim)
{
    uint32_t *p = (void *)0x408a526cu;
    int (*readFlash)(U, U, void *, U) = (void *)0x40043620u;
    U base = trim ? TRIM : FLASH, n = trim ? 64 : SERIALIZED;
    if (W(trim ? 0x7f4 : 0x7e0) != base || readFlash(0, base, p, n))
        return 0;
    U mask = 0xffffffffu;
    for (U i = 0; i < n/4; ++i)
        mask &= p[i];
    if (mask == 0xffffffffu)
        return 0;
    PROC(0x40067144)();
    PROC(trim ? 0x400439a0 : 0x40044450)();
    return 1;
}

/* The service routine has no interactive Normal trigger. This guard
   doesn't change the user-selectable trigger wait in the scope. */
int factoryWait(void)
{
    U tick = TICK;
    B(0x38) = 0;
    for (U n = 0; n < 1048576; ++n) {
        PROC(0x4003f9d0)();
        if (B(0x38))
            return 1;
        if ((n & 2047) == 2047 && TICK - tick >= 1000)
            break;
    }
    return 0;
}

__attribute__((noinline))
U factorySum(U start, U i, U k, U n, uint8_t *p)
{
    if (i > 7 || k > 1 || n != COUNT || p != SAMPLES)
        return UINT_MAX;
    U row = B(0x41+196*k);
    if (row >= 20)
        return UINT_MAX;
    U gain = W(0x1c4 + 80*k + 4*row), scale = W(0x26c);
    U black = B(0x1b8);
    if (!gain || gain > 65535 || scale != 100)
        return UINT_MAX;
    W(0x63c) = COUNT/10;
    if (start) {
        S(uint64_t, 0x30) = COUNT*12/10;
        ARG(0x4003f948)(COUNT*12/10);
        PROC(0x4003fa10)();
        if (!factoryWait())
            return UINT_MAX;
    }
    int (*capture)(U, U, void *) = (void *)0x400406a4;
    if (!capture(i, n, p))
        return UINT_MAX;
    /* q is fixed. Sum clipped distances once, then apply q once. */
    U sum = 0;
    for (U j = 0; j < COUNT; ++j)
        if (p[j] > black)
            sum += p[j] - black;
    return sum * (gain * scale / 1000);
}

static int setup(U row, U dual)
{
    PROC(0x4003eb40)();
    B(0x3c) = B(0x275) = B(0x660) = 0;
    for (U k = 0; k < 2; k++) {
        U off = k*196;
        B(0x3e + off) = !k || dual;
        B(0x41+off) = row;
        B(0x3f+off) = B(0x40+off) = B(0x46+off) = 0;
    }
    TOUCH(22) = 0;
    if (dual) {
        B(0x588) = 24;
        B(0x3a) = 1;
    } else {
        W(0x60) = W(0x120) = 450;
    }
    APPLY();
    PROC(0x400419cc)();
    return B(0x38) != 0;
}

static int mean(U k)
{
    B(0x100) = k+1;
    PROC(0x4004aa24)();
    I64 sum = 0;
    for (U i = 0; i < 8; ++i) {
        U v = factorySum(1, i, k, COUNT, SAMPLES);
        if (v == UINT_MAX)
            return -1;
        sum += v;
    }
    return (int)(sum / (8*COUNT));
}

typedef struct { int dac[2], level[2]; } Reference;

/* Independent bisection on both outputs, with the original 100 ms
   settling interval. Reject a search which ran out of DAC codes. */
__attribute__((section(".factory_dac"), noinline))
static int reference(Reference *v, int target)
{
    int lo[2], hi[2];
    lo[0] = lo[1] = H(0x1b6);
    hi[0] = hi[1] = H(0x1b4);
    U done = 0;
    for (int step = 0; step < 16 && done != 3; step++) {
        for (U k = 0; k < 2; ++k) {
            if (done & (1u << k))
                continue;
            if (hi[k] < lo[k])
                return 0;
            int x = (lo[k]+hi[k])/2;
            v->dac[k] = x;
            H(k ? 0x108 : 0x44) = x;
            if (k)
                PROC(0x4004abcc)();
            else
                PROC(0x4004aa94)();
        }
        WAIT(100);
        for (U k = 0; k < 2; ++k) {
            if (done & (1u << k))
                continue;
            int a = mean(k);
            if (a < 0)
                return 0;
            int x = a / 100;
            if (x >= target-30 && x <= target+30)
                done |= 1u << k;
            else if ((x < target) != !!B(0x1b2)) {
                /* Match the factory midpoint sequence. Only advance
                   by one if the next midpoint would repeat. */
                int mid = v->dac[k];
                lo[k] = mid + (mid == lo[k]);
            } else {
                int mid = v->dac[k];
                hi[k] = mid - (mid == hi[k]);
            }
        }
    }
    if (done != 3)
        return 0;
    for (U k = 0; k < 2; ++k) {
        int a = mean(k);
        if (a < 0 || a/100 < target-30 || a/100 > target+30)
            return 0;
        v->level[k] = a;
    }
    return 1;
}

static inline int fits(I64 value)
{
    return value >= INT_MIN && value <= INT_MAX;
}

__attribute__((section(".factory_dac")))
int factoryOffset(U row)
{
    Reference high, low;
    if (row >= 20 || !setup(row, 1) || !reference(&high, 450) || !reference(&low, 50))
        return 0;
    for (U k = 0; k < 2; ++k) {
        int step = high.dac[k] - low.dac[k];
        int delta = high.level[k] - low.level[k];
        if (!step || (step < 0) != !!B(0x1b2) || delta <= 0)
            return 0;
        I64 gain = (I64)step * W(0x270) * 100 / delta;
        I64 offset = (I64)W(0x270) * low.dac[k] - low.level[k] * gain / 100;
        if (!gain || !fits(gain) || !fits(offset))
            return 0;
        CAL->scale[k][row] = (int)gain;
        CAL->shift[k][row] = (int)offset;
    }
    return 1;
}

int factoryLanes(void)
{
    U first = B(0x6ec), last = B(0x6ed);
    if (first > last || last-first >= 50 || !setup(6, 0))
        return 0;
    int high[50][8];
    for (U dual = 0; dual < 2; ++dual) {
        B(0x3e) = 1;
        B(0x102) = dual;
        for (U low = 0; low < 2; ++low) {
            if (dual || low) {
                W(0x60) = W(0x120) = low ? 50 : 450;
                APPLY();
            }
            WAIT(100);
            for (U j = 0; j <= last-first; ++j) {
                B(0x588) = first+j;
                APPLY();
                WAIT(20);
                for (U i = 0; i < 8; ++i) {
                    U value = factorySum(!i, i, dual && i >= 4, COUNT, SAMPLES);
                    if (value == UINT_MAX)
                        return 0;
                    int level = (int)(value/COUNT);
                    if (!low) {
                        high[j][i] = level;
                        continue;
                    }
                    int h = high[j][i];
                    if (h <= level)
                        return 0;
                    I64 scale = (I64)W(0x1c0)*W(0x268);
                    I64 gain = 400 * scale * 100 / (h - level);
                    I64 bias = (450 * scale * 100 - gain*h) / 100;
                    if (gain <= 0 || !fits(gain) || !fits(bias))
                        return 0;
                    CAL->lanes[dual].gain[i][j] = (int)gain;
                    CAL->lanes[dual].offset[i][j] = (int)bias;
                }
            }
        }
    }
    return 1;
}

int factorySystem(void)
{
    U rows = B(0x1b9), total = B(0x1ba);
    int result = 0;
    PROC(0x4003f0c0)();
    COPY(OLD, (const void *)CAL, sizeof *CAL);
    if (!rows || rows > total || total > 20 || H(0x1b4) <= H(0x1b6) ||
        B(0x6ec) > B(0x6ed) || B(0x6ed)-B(0x6ec) >= 50 ||
        W(0x26c) != 100 || W(0x268) != 64 || W(0x1c0) != 64 || W(0x270) != 1000)
        goto done;
    CLEAR((void *)CAL, 0, sizeof *CAL);
    for (U row = 0; row < rows; ++row)
        if (!factoryOffset(row))
            goto done;
    for (U row = rows; row < total; ++row)
        for (U k = 0; k < 2; ++k) {
            CAL->scale[k][row] = CAL->scale[k][rows-1];
            CAL->shift[k][row] = CAL->shift[k][rows-1];
        }
    if (!factoryLanes())
        goto done;
    for (U i = 0; i < 11; ++i) {
        result = ((int (*)(U))0x4004af0c)(i);
        if (result != 1)
            goto done;
    }
    result = factoryStore(0);
done:
    if (result != 1)
        COPY((void *)CAL, OLD, sizeof *CAL);
    PROC(0x4003f0e0)();
    TOUCH(22) = 1;
    return result;
}

/* Relative step widths used by the pinned factory trim search. Count
   strict crossings of the original reference in each interleave phase.
   n <= 5*5000, sum <= 25000*32192. No zero-count or NaN participates. */
typedef struct {
    U count[8], sum[8];
} Steps;

__attribute__((section(".factory_phase_math"), noinline))
static int errors(const Steps *s, U lanes, int *out)
{
    double mean[8], total = 0, prefix = 0;
    for (U j = 0; j < lanes; ++j) {
        if (s->count[j] < 2 || !s->sum[j])
            return 0;
        mean[j] = (double)s->sum[j] / s->count[j];
        total += mean[j];
    }
    for (U j = 0; j < lanes; ++j) {
        /* Same sign and deci-degree convention as the trim comparator.
           Avoid floor(899.9999999999999) on a uniform grid. */
        out[j] = (int)(3600*j/lanes) - (int)(3600*prefix/total + 1e-9);
        prefix += mean[j];
    }
    return 1;
}

__attribute__((section(".factory_phase_core")))
int factoryPhase(int *a, int *b)
{
    Steps s[2];
    CLEAR(s, 0, sizeof s);
    U lanes = b ? 4 : 8;
    APPLY();
    ARG(0x4003f948)(5100);
    for (U rec = 0; rec < (b ? 5u : 3u); rec++) {
        ARG(0x40049094)(0);
        PROC(0x4003fa10)();
        if (!factoryWait())
            return 0;
        for (U k = 0; k < (b ? 2u : 1u); k++) {
            W(0x63c) = 20;
            H(0x640) = 5000;
            PROC(0x4003fab8)();
            PROC(0x400405e0)();
            int (*banks)(void) = (void *)(!b ? 0x400406dc : k ? 0x4004071c : 0x400406fc);
            if (!banks())
                return 0;
            void (*convert)(uint16_t *, U, U) =
                (void *)(!b ? 0x400408fc : k ? 0x40040b20 : 0x40040a5c);
            uint16_t *p = (void *)(k ? 0x42c7b964 : 0x42c62af4);
            convert(p, k, 5000);
            U left = p[50];
            for (U i = 50; i < 5000*lanes - 50; i++) {
                U right = p[i+1];
                if ((left < 16000 && right > 16000) || (left > 16000 && right < 16000)) {
                    U j = i & (lanes-1);
                    s[k].count[j]++;
                    s[k].sum[j] += right > left ? right-left : left-right;
                }
                left = right;
            }
        }
    }
    return errors(s, lanes, a) && (!b || errors(s+1, 4, b));
}

__attribute__((section(".factory_trim_code")))
void factoryTrim(void)
{
    /* Active delay taps and all eight profiles. Restore both the DDR
       values and hardware counter differences on a failed search. */
    uint8_t previous[72];
    COPY(previous, (const void *)&B(0x67c), sizeof previous);
    PROC(0x40063a50)();
    int ok = ((int (*)(void))0x40064c28)() && ((int (*)(void))0x40064cf0)();
    /* The factory error screen can remain up until power-off. End
       the temporary generator stimulus via the existing boot gate. */
    PROC(0x4004d18c)();
    if (ok)
        ok = factoryStore(1);
    if (!ok) {
        COPY((void *)&B(0x67c), previous, sizeof previous);
        PROC(0x40063cb0)();
    }
    PROC(0x4003eb40)();
    AT(uint8_t, 0x42e68ae0u+0x45) = ok;
}
