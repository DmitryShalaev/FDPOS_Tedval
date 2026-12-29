/* Two channels share a clock. A real slow signal can hold the meter at
   1 to 20 ms/div. At 20 ms/div 951 kHz and 1 kHz have the same samples.
   Check only mixed-rate Auto readings. A diagnostic capture does not
   advance FRAME or enter the meter averages, limits or trend. */
static struct {
    double observed;
    unsigned stamp;
    uint8_t input, request, masked, checked;
} mixedRate __attribute__((section(".aux_data")));

static __attribute__((section(".aux_code"), noinline)) void checkMixedRate(unsigned before)
{
    unsigned tb = S(uint8_t, 0x588);
    if (VMODE != 2 || HOLD || !R(unsigned, 0x4305dc94) || tb-28 > 4 ||
        S(uint8_t, 0x27a) || S(uint8_t, 0x3c) || S(uint8_t, 0x28) || S(uint8_t, 0x54f) ||
        S(uint8_t, 0x652) || !S(uint8_t, 0x3e) || !S(uint8_t, 0x102)) {
        mixedRate.input = mixedRate.request = 0;
        return;
    }
    unsigned rate = S(unsigned, 0x530); /* mHz, below 2^32 for tb 28..32 */
    if (before) {
        if (mixedRate.input / 2 != tb || (!mixedRate.request && lastTick() - mixedRate.stamp < 2000) ||
            TW(21) || queued || PC->wake())
            return;
        unsigned k = mixedRate.input & 1;
        mixedRate.request = mixedRate.checked = 0;
        mixedRate.masked = 1;
        /* Select the standard 10 us/div layout. The next normal repaint
           restores the original range before taking the published record. */
        ((void (*)(unsigned))0x4003be50u)(22);
        if (S(uint8_t, 0x588) == 22) {
            PROC(0x4003e708)();
            PROC(0x400419cc)();
            if (S(uint8_t, 0x38) && !TW(21) && !TW(23)) {
                uint64_t f = S(uint64_t, 0x918 + 96 * k);
                mixedRate.masked = f > rate / 2 && S(unsigned, 0xb30 + 28 * k) >= 8;
                mixedRate.checked = 1;
                mixedRate.stamp = lastTick();
            }
        }
        ((void (*)(unsigned))0x4003be50u)(tb);
        return;
    }
    if (sampleId[0] != FRAME || sampleId[1] != FRAME)
        return;
    unsigned fast = FREQ(1) > FREQ(0);
    double high = FREQ(fast), low = FREQ(1 - fast);
    if (!(low > 0 && low < 80 && high >= 8 * low && high * 4000 <= rate) ||
        S(unsigned, 0xb30 + 28 * fast) < 8) {
        mixedRate.input = mixedRate.request = 0;
        return;
    }
    /* A check belongs to this input AND its particular sample rate. */
    unsigned tag = tb*2 + fast;
    if (mixedRate.input != tag ||
        __builtin_fabs(high - mixedRate.observed) > high * 0.02) {
        mixedRate.input = tag;
        mixedRate.observed = high;
        mixedRate.checked = 0;
        mixedRate.masked = 1;
    }
    /* Use the existing low-sample warning, never substitute a frequency
       from a different instant into a synchronous two-input reading. */
    lowSamples[fast] |= mixedRate.masked;
    if (!mixedRate.checked)
        mixedRate.request = 1;
}
