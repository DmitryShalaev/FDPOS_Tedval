/* CH2/CH1 uses the first simultaneous pre-filter pair of one acquisition.
   Never combine edges from distinct FPGA captures or from interpolated data. */
static OPTIONS const uint16_t *physicalInput(unsigned k, unsigned n)
{
    unsigned raw = S(unsigned, 0x7bc);
    if (k > 1 || !S(uint8_t, 0x3e + k*196) || n < TRACE_POINTS || n != S(unsigned, 0x2b0) ||
        raw < n || raw > 51000 || raw != S(unsigned, 0x2b4) || ((raw-n) & 1) ||
        S(unsigned, 0x1bc + 168*k) != 6 || S(unsigned, 0x1c0 + 168*k) != 64 ||
        S(unsigned, 0x54 + 192*k) || !S(unsigned, 0x50 + 192*k))
        return 0;
    unsigned addr = S(unsigned, 0x7b4 + k*4), start = 0x42c62af4u + k*102000;
    if ((addr & 1) || addr - start > 102000 - 2*raw)
        return 0;
    return (const uint16_t *)(uintptr_t)addr + (raw-n)/2;
}

enum { CMP_WAIT, CMP_CLIP, CMP_LOW, CMP_SHORT, CMP_SPARSE, CMP_DRIFT, CMP_PAIR, CMP_MODE, CMP_OK };
static struct {
    unsigned layout[20], frame, status;
    double gain, ns, phase;
} compare;

typedef struct {
    double period, cycles, power;
} CompareTrain;

/* Keep the published T10d image reproducible. The optional pair kernel is
   exercised separately by tools/firmware-audit-pair.py. */
#ifdef PLUS_FAST_PAIR
#define PAIR_OPT __attribute__((optimize("O2")))
#else
#define PAIR_OPT
#endif
static AUX PAIR_OPT unsigned compareTrain(CompareTrain *train, unsigned k, unsigned n)
{
    const uint16_t *p = physicalInput(k, n);
    if (!p) return CMP_WAIT;
    /* A single spike must not move the midpoint of the entire trace.
       Use the level span common to both halves. Check clipping on both. */
    unsigned a = meterExtrema(p, n/2), b = meterExtrema(p + n/2, n - n/2);
    if (!(uint16_t)a || !(uint16_t)b || (a >> 16) >= 503*64 || (b >> 16) >= 503*64)
        return CMP_CLIP;
    unsigned hi = (a < b ? a : b) >> 16;
    unsigned lo = (uint16_t)a > (uint16_t)b ? (uint16_t)a : (uint16_t)b;
    if (hi < lo + 12*64) return CMP_LOW;

    unsigned mid2 = hi+lo, h = (hi-lo+7)/8;
    unsigned low = mid2/2-h, high = (mid2+1)/2+h, i = 0;
    MeterPeriods edges = {.shortest = ~0u};
    double sum = 0, weighted = 0;
    while (i < n) {
#ifdef PLUS_FAST_PAIR
        /* nextEdge requires i < n and unsigned samples below 32768,
           already checked on both halves. Its packed search pays off
           on long plateaux. Keep short periods on the scalar path. */
        if (edges.shortest >= (48u << 16)) {
            i = meterDown(p, i, n, low);
            if (i == n) break;
            i = meterUp(p, i, n, high);
        } else
#endif
        {
            while (i < n && p[i] > low) ++i;
            while (i < n && p[i] < high) ++i;
        }
        if (i == n) break;
        if ((i >= 2 && p[i-2] >= high) || (i+1 < n && p[i+1] <= low))
            return CMP_SPARSE;
        unsigned t = meterCross(p, i++, mid2, 1);
        sum += t;
        weighted += (double)t * edges.count;
        addPeriod(&edges, t);
        if (edges.shortest < (12u<<16)) return CMP_SPARSE;
    }
    /* Avoid extrapolating across partial bursts or a missing tail. */
    unsigned pad = edges.longest + edges.longest/4;
    if (edges.count < 3 || edges.first > pad || ((n-1)<<16) - edges.last > pad)
        return CMP_SHORT;
    if (edges.longest - edges.shortest > 65536 + edges.longest/20) return CMP_DRIFT;
    /* Least-squares fit of rising midpoint times (Q16 samples) against
       edge index. Compare both fitted cycle numbers at the same instant. */
    double count = edges.count;
    train->period = 6*(2*weighted - (count-1)*sum) / (count*(count*count-1));
    train->cycles = ((n-1)*32768.0 - sum/count)/train->period + (count-1)/2;

    unsigned begin = edges.first + 32768, end = edges.last + 32768;
    MeterInterval record = {
        .begin = begin>>16, .end = end>>16,
        .left = (begin & 65535)/-65536.0, .right = (end & 65535)/65536.0,
    };
    double mean, variance;
    meterMoments(p, &record, &mean, &variance);
    double scale = S(unsigned, 0x50 + k*192);
    train->power = variance*scale*scale;
    return train->power > 0 ? CMP_OK : CMP_LOW;
}

#include "raw_module.inc"
#undef PAIR_OPT

static AUX void firstBank(void)
{
    if (!extensionScope()) return;
    /* The gate advances FRAME only on commit, including a Single that
       sets STOP. An interrupted group must not publish its first pair. */
    unsigned n = S(unsigned, 0x2b0);
    if (EXT_ACTIVE & EXT_RAW) {
        captureInputs(n);
        if (!(EXT_ACTIVE & 4)) return;
    }
    compare.frame = FRAME+1;
    changedLayout(compare.layout, n, 1);
    double rate = modLong(S(int64_t, 0x538));
    compare.status = CMP_WAIT;
    if (!S(uint8_t, 0x102) || rate < 1000 || rate > 1e12) return;
    CompareTrain a, b;
    compare.status = compareTrain(&a, 0, n);
    if (compare.status != CMP_OK) return;
    compare.status = compareTrain(&b, 1, n);
    if (compare.status != CMP_OK) return;
    /* Require both a small frequency error and little accumulated drift. */
    double error = __builtin_fabs(a.period - b.period) / a.period;
    if (error > .01 || error*n*65536 > .05*b.period) {
        compare.status = CMP_DRIFT;
        return;
    }
    double lag = a.cycles - b.cycles;
    lag -= (int)lag;
    if (lag > .5) lag -= 1;
    if (lag <= -.5) lag += 1;
    /* Positive dt means CH2 arrives later. For a transfer CH2/CH1 this
       is a negative phase. Use the nearest period, including +T/2. */
    compare.phase = -360*lag;
    compare.ns = lag*a.period*(1e12/65536)/rate;
    compare.gain = 10*((double (*)(double))0x4005dad1u)(b.power/a.power);
}

static OPTIONS void compareCell(int x, const char *label, double value, const char *unit)
{
    char text[24];
    int v = (int)(value*100 + (value < 0 ? -.5 : .5));
    append(text, numstr(text, v, 2, !!v), unit);
    int w = cardBox(COMPARE_CARD)->w/3;
    int y = cardBox(COMPARE_CARD)->y;
    mid(x, y+2, w, 22, CH2, label, 0);
    mid(x, y+24, w, 24, FG, text, 0);
}

static OPTIONS void compareDelay(int x, double ns)
{
    static const char units[][4] = {" ns", " us", " ms", " s"};
    unsigned j = 0;
    while (j < 3 && __builtin_fabs(ns) >= 1000) {
        ns *= .001;
        ++j;
    }
    compareCell(x, "dt (50%)", ns, units[j]);
}

static AUX void comparePaint(void)
{
    static const char *const reason[][2] = {
        {"Waiting", "Ожидание"},
        {"Clipping", "Перегрузка"},
        {"Low amplitude", "Малый размах"},
        {"Need 3 rises", "Нужны 3 фронта"},
        {"Too few samples", "Мало отсчётов"},
        {"Check frequencies", "Проверьте частоты"},
        {"Enable CH1 and CH2", "Включите оба канала"},
        {"Use Y-T", "Выберите Y-T"},
    };
    unsigned status = compare.status;
    if (!extensionScope()) status = CMP_MODE;
    else if (!S(uint8_t, 0x3e) || !S(uint8_t, 0x102)) status = CMP_PAIR;
    else if (FRAME != compare.frame || changedLayout(compare.layout, S(unsigned, 0x2b0), LAYOUT_DISPLAY))
        status = CMP_WAIT;
    int w = 118;
    const Readout *box = readout(3*w, 50, COMPARE_CARD);
    int x = box->x, y = box->y;
    if (status < CMP_OK) {
        mid(x, y, w, 50, CH2, "CH2/CH1 S1", 0);
        mid(x+w, y, 2*w, 50, WARN, reason[status][S(uint8_t, 0x7ac) == 3], 0);
    } else {
        compareCell(x, "CH2/CH1 S1", compare.gain, " dB AC");
        compareDelay(x+w, compare.ns);
        compareCell(x+2*w, T("Phase", "Фаза"), compare.phase, T(" deg", " гр."));
    }
}
