/* FatFs, one bounded transfer per open. A read at EOF succeeds with a
   short count. Return FRESULT so optional files can distinguish absence
   from I/O failure. No handle survives the call, including on error. */
static __attribute__((noinline, section(".aux_code")))
unsigned rootFile(const char *name, void *data, unsigned capacity, int write, unsigned *done)
{
    uint64_t file[128];
    int (*open)(void *, const char *, int) = (void *)0x40059b8c;
    int (*io)(void *, void *, unsigned, unsigned *) = (void *)(write ? 0x4005a1d4 : 0x40059f7c);
    int (*close)(void *) = (void *)0x4005a694;
    *done = 0;
    int e = open(file, name, write ? 10 : 1);
    if (e)
        return e;
    e = io(file, data, capacity, done);
    int closed = close(file);
    return e ? e : closed;
}

enum { SETUP_BYTES = 72 };
