/* Adapted from the supplied PS R41 Sources/resume.c. Opt-in, own namespace. */
/* Included by panel.c so temporary calibration states can be excluded. */
typedef struct {
    unsigned magic, seq;
    unsigned enabled;
    unsigned char ch[2][5], tb, bits, mode, slope, source, wave, display;
    unsigned short level, zero[2], zoom[2];
    int hz, amp, off, duty;
    uint64_t pan;
    unsigned check;
} Resume;
static Resume lastSetup;
static int resumeReady, haveSetup, resumeOn;
static unsigned failedAt, lastWrite;
static int wroteThisBoot;
static int retryLater;
static unsigned setupCRC(const Resume *v)
{
    return crc(v, __builtin_offsetof(Resume, check));
}
__attribute__((noinline)) static int setupDisk(int slot, Resume *r, int wr)
{
    unsigned file[256], done = 0;
    int (*open)(void *, const char *, int) = (void *)0x40059b8c;
    int (*io)(void *, void *, unsigned, unsigned *) = (void *)(wr ? 0x4005a1d4 : 0x40059f7c);
    int (*close)(void *) = (void *)0x4005a694;
    if (open(file, slot ? "/T4RUN1.CFG" : "/T4RUN0.CFG", wr ? 10 : 1))
        return 0;
    int e = io(file, r, sizeof *r, &done);
    return close(file) == 0 && !e && done == sizeof *r;
}
static void captureSetup(Resume *v)
{
    for (unsigned k = 0; k < 2; k++) {
        unsigned b = k ? 0x102 : 0x3e;
        for (unsigned j = 0; j < 5; j++)
            v->ch[k][j] = S(uint8_t, b + (j == 4 ? 8 : j));
        v->zero[k] = S(unsigned, k ? 0x120 : 0x60);
        v->zoom[k] = S(unsigned, k ? 0x1a0 : 0xe0);
    }
    v->tb = S(uint8_t, 0x588);
    v->bits = S(uint8_t, 0x660);
    v->level = S(uint16_t, 0x27e);
    v->pan = S(uint64_t, 0x570);
    v->mode = S(uint8_t, 0x27a);
    v->slope = S(uint8_t, 0x27b);
    v->source = S(uint8_t, 0x27c);
    v->display = rfOff;
    v->wave = G(uint8_t, -2);
    v->hz = G(int, 0);
    v->amp = G(int, 4);
    v->off = G(int, 8);
    v->duty = G(int, 12);
}
static void applySetup(const Resume *v)
{
    for (unsigned k = 0; k < 2; k++) {
        unsigned b = k ? 0x102 : 0x3e;
        for (unsigned j = 0; j < 5; j++)
            S(uint8_t, b + (j == 4 ? 8 : j)) = v->ch[k][j];
        S(unsigned, k ? 0x120 : 0x60) = v->zero[k];
        S(unsigned, k ? 0x1a0 : 0xe0) = v->zoom[k];
    }
    S(uint8_t, 0x660) = v->bits;
    S(uint8_t, 0x27a) = v->mode;
    S(uint8_t, 0x27b) = v->slope;
    S(uint8_t, 0x27c) = v->source;
    ((void (*)(unsigned))0x4003be50)(v->tb);
    S(uint64_t, 0x570) = v->pan;
    S(uint16_t, 0x27e) = v->level;
    rfOff = v->display & 1;
    G(uint8_t, 100) = 0; /* Do not energize a load on power up. */
    G(uint8_t, -2) = v->wave;
    G(int, 0) = v->hz;
    G(int, 4) = v->amp;
    G(int, 8) = v->off;
    G(int, 12) = v->duty;
    PROC(0x4004a510)();
    PROC(0x4003e708)();
    apply();
    PROC(0x4003d6e4)();
    S(uint64_t, 0x570) = v->pan;
}
static int validSetup(Resume *v)
{
    return v->display <= 3 && v->enabled <= 1 && v->wave <= 14 && v->source <= 1 && v->mode <= 2 &&
           v->magic == 0x34525350 && v->check == setupCRC(v);
}
static void resumePoll(int shutdown)
{
    /* Only the main scope and its ordinary control panels. Bode, USB, SysCal and the wizard
       may temporarily program different physical inputs or stimulus settings. */
    if (page || armed || VMODE == 2 || R(unsigned, 0x4305dc94) || R(uint8_t, 0x42e68bca) != 1 ||
        R(uint8_t, 0x42e68bce) != 5)
        return;
    unsigned menu = R(uint8_t, 0x42e68bcf);
    if (menu && (menu < 13 || menu > 18))
        return;
    unsigned now = R(unsigned, 0x42e68cd8);
    Resume v = {0}, other = {0};
    if (!resumeReady) {
        if (shutdown)
            return;
        int a = setupDisk(0, &v, 0) && validSetup(&v),
            b = setupDisk(1, &other, 0) && validSetup(&other);
        if (a || b) {
            lastSetup = b && (!a || (int)(other.seq - v.seq) > 0) ? other : v;
            /* T4 used bit 1 for a retired display option. Ignore it after
               checking the original CRC, without rewriting either slot. */
            lastSetup.display &= 1;
            lastSetup.check = setupCRC(&lastSetup);
            resumeOn = lastSetup.enabled;
            if (resumeOn)
                applySetup(&lastSetup);
            haveSetup = 1;
        }
        resumeReady = 1;
        return;
    }
    if (!resumeOn)
        return;
    /* Sample only after the operator releases the control. Do not write during a drag. */
    if ((TW(12) == 1 || TW(13)) && !shutdown)
        return;
    if (!shutdown && retryLater && now - failedAt < 5000)
        return;
    if (!shutdown && wroteThisBoot && now - lastWrite < 1000)
        return;
    v.magic = 0x34525350;
    v.enabled = resumeOn;
    v.seq = lastSetup.seq;
    captureSetup(&v);
    if (haveSetup && setupCRC(&v) == lastSetup.check)
        return;
    v.seq++;
    v.check = setupCRC(&v);
    if (setupDisk(v.seq & 1, &v, 1) && setupDisk(v.seq & 1, &other, 0) && validSetup(&other) &&
        other.check == v.check) {
        lastSetup = v;
        haveSetup = 1;
        retryLater = 0;
        lastWrite = now;
        wroteThisBoot = 1;
    } else {
        retryLater = 1;
        failedAt = now;
    }
}
