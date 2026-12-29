/* The converter provides real guard samples on both sides of each channel.
   The first trigger search shifts both channel pointers by SYS+29c. The
   second search adds a small correction (+29e) after filtering. Keep the
   complete support of every output sample, including that correction. */
#define ACQ __attribute__((target("thumb"), noinline))
#define WORD(off) (*(volatile U *)(SYS + (off)))
#define HALF(off) (*(volatile int16_t *)(SYS + (off)))
static unsigned acqPad;

static inline int boundedShift(int x, int limit)
{
    return x < -limit ? -limit : x > limit ? limit : x;
}

static inline void advancePair(int samples)
{
    WORD(0x7b4) += 2u * samples;
    WORD(0x7b8) += 2u * samples;
}

ACQ void acq_prepare(void)
{
    ((void (*)(U))0x4004006cu)(1); /* original CH2 resampler */
    acqPad = 0;
    unsigned w = (uint16_t)HALF(0x662);
    if (w < 2 || w > 256)
        return;
    unsigned n = WORD(0x2b0), span = WORD(0x7bc);
    /* A resampled bank is valid only inside the expanded work window.
       An ordinary bank still has its two original ADC margins. */
    unsigned expanded = span > n;
    unsigned available = expanded ? span : WORD(0x2b4);
    if (span < n || available > 51000 || available < n + w + 1)
        return;
    unsigned room = (available - n) / 2;
    unsigned pad = room - w / 2;
    unsigned divisor = WORD(0x554);
    unsigned radius = divisor ? 6 * (WORD(0x55c) / divisor) + 6 : 6;
    if (pad > radius)
        pad = radius;
    int start = room;
    if (!expanded) {
        int alignment = HALF(0x29c);
        int shift = boundedShift(alignment, room - w / 2 - pad);
        HALF(0x29c) = shift;
        start = shift - alignment;
    }
    /* Even windows are centred half a sample to the right, identically
       on both inputs. Never pad with synthetic or previous-bank values. */
    advancePair(start - (int)(pad + (w - 1) / 2));
    WORD(0x7bc) = n + 2 * pad + w - 1;
    acqPad = pad;
}

ACQ void acq_mean(void)
{
    ((void (*)(U))0x40040f18u)(1);
    if (acqPad)
        WORD(0x7bc) = WORD(0x2b0) + 2 * acqPad;
}

ACQ void acq_smooth(void)
{
    ((void (*)(U))0x40040fc4u)(1);
    if (acqPad) {
        advancePair(acqPad);
        WORD(0x7bc) = WORD(0x2b0);
    }
}

ACQ void acq_finish(void)
{
    if (!acqPad) {
        CALL(0x4004003cu);
        return;
    }
    int fine = boundedShift(HALF(0x29e), acqPad);
    HALF(0x29e) = fine;
    advancePair(fine);
}
#undef HALF
#undef WORD
#undef ACQ
