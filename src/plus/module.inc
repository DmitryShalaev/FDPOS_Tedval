/* SCOPE.MOD format 1. This file is data, never a table of native
   pointers. Firmware owns all addresses, colors, registers and fonts.
   The compiler and a reference evaluator are in tools/plus/scope_module.py. */
#define AUX __attribute__((section(".aux_code"), noinline))
enum { MOD_ROWS = 4, MOD_LIMIT = 128, MOD_STACK = 16, MOD_REGS = 16, MOD_RAW = 40, MOD_INPUTS = MOD_RAW + 15 };
enum { MOD_OTHER_INPUT = 8 };
enum { MOD_ABSENT, MOD_READY, MOD_IO, MOD_SIZE, MOD_VERSION, MOD_CRC, MOD_TEXT, MOD_CODE };
enum {
    M_OUT, M_NUM, M_IN, M_ROW, M_NEG, M_ABS, M_SQRT, M_LOG, M_VALID,
    M_ADD, M_SUB, M_MUL, M_DIV, M_MIN, M_MAX, M_LT, M_LE, M_GT, M_GE, M_EQ, M_NE, M_IF,
    M_MEAN, M_LOW, M_HIGH, M_COUNT, M_DELTA, M_EMA, M_SIGMA
};
typedef struct {
    char label[10], unit[5];
    uint8_t digits;
} ModTitle;
typedef struct { uint8_t op, arg; } ModOp;
typedef struct {
    uint32_t magic;
    uint8_t version, rows, visible, watch;
    uint16_t ops, constants;
    uint32_t threshold_ns;
    char name[16];
    ModTitle row[MOD_ROWS];
    double number[32];
    ModOp code[MOD_LIMIT];
    uint32_t checksum;
} ModFile;
enum { MOD_BYTES = __builtin_offsetof(ModFile, checksum) + 4 };
_Static_assert(MOD_BYTES == 612 && sizeof(ModFile) > MOD_BYTES, "SCM1 wire size and EOF space");
typedef struct {
    uint32_t magic;
    uint8_t status, rows, flags, valid;
    uint32_t crc, updates, frame, tick;
    char name[16];
    ModTitle row[MOD_ROWS];
    double value[MOD_ROWS];
    uint32_t epoch, inputs;
} ModReport;
_Static_assert(sizeof(ModReport) == 144 && __builtin_offsetof(ModReport, value) == 104, "DME1");
typedef struct { double v, m2; uint32_t n; } ModReg;
typedef struct {
    /* Must agree with EXT_ACTIVE and EXT_SEEN in api.h. */
    volatile unsigned active, seen;
    unsigned status, visible, updates, epoch;
    volatile unsigned fresh;
    unsigned demand, layout[20];
    double samples[MOD_INPUTS - MOD_RAW];
    ModReg reg[MOD_REGS];
    ModFile file;
    ModReport results[2], transmit;
    volatile unsigned posted;
    /* System reports the boot outcome even after a manual selection.
       Only one validated program is active. No example is in the image. */
    unsigned bootStatus;
    char bootName[16], filename[32];
    ModReport prior;
    volatile unsigned switching;
} ModRuntime;
_Static_assert(__builtin_offsetof(ModRuntime, fresh) == 24, "gate freshness flag");
_Static_assert(sizeof(ModRuntime) <= 4096 && __builtin_offsetof(ModRuntime, seen) == 4, "module RAM");
#define MOD ((ModRuntime *)EXT_RUNTIME)
#define MISSING (__builtin_nan(""))
static inline int modNumber(double v)
{
    return v >= -1e30 && v <= 1e30;
}

/* ASCII terminated inside the field, zero padded. No control characters
   reach the stock UTF-8 renderer, even for an externally constructed file. */
static AUX int modText(const char *s, unsigned n, unsigned required)
{
    unsigned i = 0, nonspace = 0;
    for (; i < n && s[i]; i++) {
        unsigned c = (uint8_t)s[i];
        if (c < 32 || c > 126)
            return 0;
        nonspace |= c != 32;
    }
    if (i == n || (required && !nonspace))
        return 0;
    for (; i < n; i++)
        if (s[i])
            return 0;
    return 1;
}

static AUX unsigned checkModule(const ModFile *f)
{
    if (f->magic != 0x314d4353u || f->version != 1)
        return MOD_VERSION;
    if (crc(f, MOD_BYTES - 4) != f->checksum)
        return MOD_CRC;
    if (!f->rows || f->rows > MOD_ROWS || f->ops > MOD_LIMIT || f->constants > 32 ||
        f->visible > 1 || f->watch > 3 || (!f->watch && f->threshold_ns) ||
        f->threshold_ns > 1000000000u)
        return MOD_CODE;
    if (!modText(f->name, sizeof f->name, 1))
        return MOD_TEXT;
    for (unsigned i = 0; i < f->rows; i++) {
        const ModTitle *r = f->row + i;
        if (!modText(r->label, sizeof r->label, 1) || !modText(r->unit, sizeof r->unit, 0) ||
            r->digits > 6)
            return MOD_TEXT;
    }
    for (unsigned i = 0; i < f->constants; i++)
        if (!modNumber(f->number[i]))
            return MOD_CODE;
    unsigned depth = 0, rows = 0, regs = 0;
    for (unsigned i = 0; i < f->ops; i++) {
        unsigned op = f->code[i].op, arg = f->code[i].arg;
        if (rows >= f->rows || op > M_SIGMA)
            return MOD_CODE;
        if (op == M_OUT) {
            if (arg || depth != 1)
                return MOD_CODE;
            rows++;
            depth = 0;
        } else if (op <= M_ROW) {
            unsigned bound = op == M_NUM ? f->constants : op == M_IN ? MOD_INPUTS : rows;
            if (arg >= bound || ++depth > MOD_STACK)
                return MOD_CODE;
        } else {
            unsigned used = op == M_IF ? 3 : (op >= M_ADD && op <= M_NE) || op == M_EMA ? 2 : 1;
            if (depth < used || (op >= M_MEAN ? arg != regs++ || arg >= MOD_REGS : arg != 0))
                return MOD_CODE;
            depth -= used - 1;
        }
    }
    return rows == f->rows && !depth ? MOD_READY : MOD_CODE;
}

/* The nine counters are incremented only on the timeout path in
   acquisition.S. Each aligned word is independent of every other. */
#define CSI_COUNTS ((volatile uint32_t *)0x43be0fc0u)
_Static_assert(0x43be0000u + 2 * (128*8 + 128*4) <= 0x43be0fc0u &&
               0x43be0fc0u + 11*4 <= EXT_RUNTIME, "CSI counter RAM");
static AUX void configureModule(void)
{
    const ModFile *f = &MOD->file;
    MOD->demand = 0;
    MOD->fresh = 0;
    MOD->visible = MOD->status == MOD_READY && f->visible;
    /* Preserve manual ACQ (bit 1) and the separate CH2/CH1 tool (bit 2).
       Raw capture must stop when the last raw expression is removed. */
    unsigned active = EXT_ACTIVE & ~(1u | EXT_RAW);
    if (MOD->status == MOD_READY) {
        active |= 1;
        for (unsigned j = 0; j < f->ops; ++j) {
            if (f->code[j].op != M_IN) continue;
            unsigned i = f->code[j].arg - MOD_RAW;
            if (i < MOD_INPUTS - MOD_RAW) {
                active |= EXT_RAW;
                MOD->demand |= i < 5 ? 1 : i < 10 ? 2 : i < 13 ? 7 : 0;
            } else MOD->demand |= MOD_OTHER_INPUT;
        }
    }
    EXT_ACTIVE = active;
}

static AUX unsigned readModule(const char *path, ModFile *f)
{
    unsigned bytes;
    unsigned e = rootFile(path, f, MOD_BYTES + 1, 0, &bytes);
    return e == 4 || e == 5 ? MOD_ABSENT : e ? MOD_IO :
           bytes != MOD_BYTES ? MOD_SIZE : checkModule(f);
}

static AUX void extensionStartup(void)
{
    /* The main loop mounted FatFs at 0x4003474c. Missing media or a
       malformed module leaves the complete base scope usable. */
    __builtin_memset(MOD, 0, sizeof *MOD);
    for (unsigned j = 0; j < 11; ++j)
        CSI_COUNTS[j] = 0;
    ModFile *f = &MOD->file;
    MOD->status = readModule("/SCOPE.MOD", f);
    MOD->bootStatus = MOD->status;
    configureModule();
    if (MOD->status == MOD_READY) {
        __builtin_memcpy(MOD->bootName, f->name, sizeof MOD->bootName);
        __builtin_memcpy(MOD->filename, "SCOPE.MOD", 10);
        eventInit(f->watch, f->threshold_ns);
    } else {
        eventInit(0, 0);
    }
}

/* Stateful operations have their own slots. A missing input neither
   increments a counter nor contaminates the next valid measurement. */
static AUX double modState(unsigned op, ModReg *r, double a, double b)
{
    if (op == M_EMA && !(b > 0 && b <= 1))
        return MISSING;
    unsigned n = r->n;
    if (op == M_COUNT) {
        if (a != 0 && n != ~0u)
            ++r->n;
        return r->n;
    }
    if (n != ~0u)
        ++r->n;
    double old = r->v;
    if (op == M_DELTA) {
        r->v = a;
        return n ? a - old : MISSING;
    }
    if (!n)
        r->v = a;
    else if (op == M_LOW)
        r->v = a < old ? a : old;
    else if (op == M_HIGH)
        r->v = a > old ? a : old;
    else if (op == M_EMA)
        r->v = old + b * (a - old);
    else if (n != ~0u) {
        r->v = old + (a - old) / r->n;
        if (op == M_SIGMA)
            r->m2 += (a - old) * (a - r->v);
    }
    return op == M_SIGMA ? __builtin_sqrt(r->m2 / r->n) : r->v;
}

static AUX double modOperation(unsigned op, unsigned arg, double a, double b, double c)
{
    if (op == M_VALID)
        return modNumber(a);
    if (!modNumber(a))
        return MISSING;
    if (op == M_IF)
        return a != 0 ? b : c;
    if (((op >= M_ADD && op <= M_NE) || op == M_EMA) && !modNumber(b))
        return MISSING;
    switch (op) {
    case M_NEG: return -a;
    case M_ABS: return __builtin_fabs(a);
    case M_SQRT: return a >= 0 ? __builtin_sqrt(a) : MISSING;
    case M_LOG: return a > 0 ? ((double (*)(double))0x4005dad1u)(a) : MISSING;
    case M_ADD: return a + b;
    case M_SUB: return a - b;
    case M_MUL: return a * b;
    case M_DIV: return b != 0 ? a / b : MISSING;
    case M_MIN: return a < b ? a : b;
    case M_MAX: return a > b ? a : b;
    case M_LT: return a < b;
    case M_LE: return a <= b;
    case M_GT: return a > b;
    case M_GE: return a >= b;
    case M_EQ: return a == b;
    case M_NE: return a != b;
    default: return modState(op, MOD->reg + arg, a, b);
    }
}

/* One verified, straight-line pass. No branch targets, calls supplied by
   the card, memory opcodes, nested evaluation or time-driven loops. */
static AUX void runModule(ModReport *r, const double *input)
{
    const ModFile *f = &MOD->file;
    double stack[MOD_STACK];
    unsigned sp = 0, row = 0;
    r->valid = 0;
    for (unsigned i = 0; i < f->ops; i++) {
        unsigned op = f->code[i].op, arg = f->code[i].arg;
        if (op == M_OUT) {
            r->value[row] = stack[0];
            if (modNumber(stack[0]))
                r->valid |= 1u << row;
            row++;
            sp = 0;
        } else if (op <= M_ROW) {
            stack[sp++] = op == M_NUM ? f->number[arg] : op == M_IN ? input[arg] : r->value[arg];
        } else {
            double b = 0, c = 0;
            if (op == M_IF)
                c = stack[--sp];
            if ((op >= M_ADD && op <= M_IF) || op == M_EMA)
                b = stack[--sp];
            double v = modOperation(op, arg, stack[sp - 1], b, c);
            stack[sp - 1] = modNumber(v) ? v : MISSING;
        }
    }
    for (unsigned k = 0; k < row; k++)
        if (!(r->valid & (1u << k)))
            r->value[k] = 0;
}

static AUX void modReset(void)
{
    __builtin_memset(MOD->reg, 0, sizeof MOD->reg);
    MOD->updates = 0;
    ++MOD->epoch;
}

static inline double modLong(int64_t v)
{
    return (int32_t)(v >> 32) * 4294967296.0 + (uint32_t)v;
}

static AUX unsigned moduleInputs(double *in)
{
    for (unsigned j = 0; j < MOD_INPUTS; j++)
        in[j] = MISSING;
    if (MOD->fresh)
        __builtin_memcpy(in + MOD_RAW, MOD->samples, sizeof MOD->samples);
    unsigned mask = 0;
    int64_t adc = S(int64_t, 0x538);
    /* Use the last actually measured segment before frame blending.
       An incomplete period remains missing, including on a DC input. */
    for (unsigned k = 0; k < 2; k++) {
        if (!S(uint8_t, 0x3e + 196 * k))
            continue;
        unsigned addr = 0x8e8 + 96 * k;
        /* 0x32e0c collected the extrema over the complete last measured
           bank. Conservatively reject either end pixel of the Q6 range. */
        unsigned hi = S(unsigned, 0xb28 + 28 * k), lo = S(unsigned, 0xb2c + 28 * k);
        if (!lo || hi >= 503 || lo > hi || !S(unsigned, 0x50 + 192 * k)) {
            mask |= 8u << k;
            continue;
        }
        mask |= 1u << k;
        int64_t hz = S(int64_t, addr + 48);
        for (unsigned j = 0; j < 12; j++) {
            int64_t raw = S(int64_t, addr + j * 8);
            if (j >= 6 && (hz <= 0 || hz > adc / 2 || raw < 0 ||
                           (j < 10 && !raw) || (j >= 10 && raw > 10000)))
                continue;
            double unit = j < 6 ? 1e-6 : j == 6 ? .001 : j < 10 ? 1e-12 : .01;
            in[12*k + j] = modLong(raw) * unit;
        }
    }
    if (adc > 0)
        in[24] = modLong(adc) * .001;
    in[25] = modLong(S(int64_t, 0x590)) * 1e-12;
    in[26] = MOD->seen;
    in[27] = S(uint16_t, 0x550);
    const DpoRecord *d = reportDpo + postedDpo;
    if (d->sequence) {
        mask |= 4;
        in[28] = d->requested;
        in[29] = d->captured;
        in[30] = d->triggered;
        in[31] = d->window_us;
    }
    return mask;
}

static AUX int extensionScope(void)
{
    return gridAvailable() && !PC->frequency() && !S(uint8_t, 0x28) &&
           !S(uint8_t, 0x652) && !S(uint8_t, 0x54f);
}

static AUX void extensionFrame(void)
{
    if (!extensionScope() || MOD->seen < 2 || MOD->seen > 65535)
        return;
    const EventReport *events = (EXT_ACTIVE & 2) ? publishEvents(reportDpo + postedDpo) : 0;
    if (MOD->status != MOD_READY)
        return;
    if (changedLayout(MOD->layout, MOD->seen, 1))
        modReset();
    unsigned slot = MOD->posted ^ 1;
    ModReport *r = MOD->results + slot;
    double input[MOD_INPUTS];
    r->inputs = moduleInputs(input);
    r->inputs |= eventInputs(input, events);
    runModule(r, input);
    r->epoch = MOD->epoch;
    r->updates = ++MOD->updates;
    r->frame = FRAME;
    r->tick = lastTick();
    __asm__ volatile ("dmb sy" ::: "memory");
    MOD->posted = slot;
}

static AUX int modCurrent(unsigned frame)
{
    /* A mixed program can depend on a display window, event or history.
       Only a program using solely raw inputs or constants can translate. */
    int mode = (MOD->demand & MOD_OTHER_INPUT) ? 0 : LAYOUT_DISPLAY;
    return frame == FRAME && !changedLayout(MOD->layout, S(unsigned, 0x2b0), mode);
}

static AUX void modSnapshot(ModReport *r)
{
    /* IRQ takes a private transmit copy. With a corrupt image export only
       its status, never unverified strings, samples or executable data. */
    unsigned slot = MOD->posted;
    __asm__ volatile ("dmb sy" ::: "memory");
    *r = MOD->results[slot];
    r->magic = 0x31454d44u; /* DME1 */
    r->status = MOD->status;
    if (r->status == MOD_READY) {
        const ModFile *f = &MOD->file;
        r->crc = f->checksum;
        r->rows = f->rows;
        r->flags = MOD->visible | ((extensionScope() && (!r->updates || modCurrent(r->frame))) << 1) |
                   (!!S(uint8_t, 0x3c) << 2);
        __builtin_memcpy(r->name, f->name, sizeof r->name);
        for (unsigned j = 0; j < f->rows; j++)
            r->row[j] = f->row[j];
    }
}

static AUX void modReport(void)
{
    ModReport *r = &MOD->transmit;
    if (MOD->switching) {
        __asm__ volatile ("dmb sy" ::: "memory");
        *r = MOD->prior;
    } else
        modSnapshot(r);
    SEND_MONITOR(r, sizeof *r, sizeof *r);
}

static AUX void extensionRequest(unsigned value, unsigned size)
{
    if (value == 2 && size == sizeof(ModReport))
        modReport();
    else if (value == 5 && (size == 40 || size == 48 || size == 80)) {
        static uint32_t snapshot[20];
        snapshot[0] = size == 40 ? 0x31434844 : size == 48 ? 0x32434844 : 0x33434844;
        for (unsigned j = 0; j < 11; ++j)
            snapshot[j+1] = CSI_COUNTS[j];
        for (unsigned j = 0; j < 2; ++j) {
            snapshot[12+j] = OSC->failures[j];
            snapshot[14+j] = OSC->hz[j];
        }
        snapshot[16] = JOBS->failures;
        snapshot[17] = JOBS->startTimeouts;
        snapshot[18] = JOBS->readyTimeouts;
        snapshot[19] = JOBS->invalid;
        SEND_MONITOR(snapshot, size, size);
    }
    else
        eventRequest(value, size);
}
