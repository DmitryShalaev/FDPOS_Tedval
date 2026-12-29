/* Included in the CRC-checked panel. No call before the panel is ready. */
#define SYS ((volatile uint8_t *)0x40544e68u)
typedef unsigned U;
/* The full-record DSP rejects Roll. Its separate Roll converter reads
   the factory statistics and writes just DC, RMS, AC, Vpp and frequency.
   Accumulate only completed screens, with the same four-record interval. */
__attribute__((section(".aux_code"), noinline)) void rollValues(void)
{
    double previous[2][4];
    double previousFreq[2];
    uint8_t state[2];
    for (int k = 0; k < 2; k++) {
        /* R41 starts a new group when the scale, zero, coupling/probe
           or timebase changes. Keep the two channels independent. */
        U settings[] = {
            *(volatile U *)(SYS + 0x50 + 192 * k),
            *(volatile U *)(SYS + 0x60 + 192 * k),
            SYS[0x3f + 196 * k] | (SYS[0x40 + 196 * k] << 8),
            *(volatile U *)(SYS + 0x590)
        };
        volatile U *saved = (volatile U *)&VU(k, 104);
        for (int j = 0; j < 4; j++) {
            if (saved[j] != settings[j]) {
                saved[j] = settings[j];
                VU(k, AVG_COUNT) = VU(k, LIMITS_VALID) = VU(k, READING_STATE) = 0;
            }
        }
        state[k] = VU(k, READING_STATE);
        previousFreq[k] = FREQ(k);
        for (int j = 0; j < 4; j++)
            previous[k][j] = VD(k, 32 + j * 8);
        VU(k, READING_STATE) = SYS[k ? 0x102 : 0x3e] ? 0 : 2;
    }
    ((void (*)(int))0x4305d538)(1);
    for (int k = 0; k < 2; k++) {
        if (VU(k, READING_STATE) != 1) {
            VU(k, AVG_COUNT) = VU(k, LIMITS_VALID) = 0;
            continue;
        }
        if (AVG) {
            /* Accumulate mean square, not the per-screen AC amplitude.
               A changing DC offset contributes to the AC of the group. */
            unsigned n = VU(k, AVG_COUNT) + 1;
            double rms = VD(k, 40), dc = VD(k, 32);
            /* Combine the per-screen variance and the variance of the
               screen means. Subtracting squares of the final rounded
               RMS and mean would erase small excursions at large DC. */
            double within = (rms - dc) * (rms + dc);
            double previousMean = n == 1 ? dc : VD(k, 0);
            double delta = dc - previousMean;
            double mean = previousMean + delta / n;
            VD(k, 0) = mean;
            VD(k, 8) = (n == 1 ? 0 : VD(k, 8)) + rms * rms;
            VD(k, 16) = (n == 1 ? 0 : VD(k, 16)) +
                        (within > 0 ? within : 0) + delta * (dc - mean);
            VD(k, 24) = (n == 1 ? 0 : VD(k, 24)) + VD(k, 56);
            if (n < 4 && !SYS[0x3c]) {
                VU(k, AVG_COUNT) = n;
                /* HOLD and REL operate on the last completed group. */
                for (int j = 0; j < 4; j++)
                    VD(k, 32 + j * 8) = previous[k][j];
                FREQ(k) = previousFreq[k];
                VU(k, READING_STATE) = state[k] == 1;
                continue;
            }
            VU(k, AVG_COUNT) = 0;
            double ms = VD(k, 8) / n, var = VD(k, 16) / n;
            VD(k, 32) = mean;
            VD(k, 40) = __builtin_sqrt(ms);
            VD(k, 48) = var > 0 ? __builtin_sqrt(var) : 0;
            VD(k, 56) = VD(k, 24) / n;
        }
        double dc = VD(k, 32);
        if (!VU(k, LIMITS_VALID) || dc < VD(k, 64))
            VD(k, 64) = dc;
        if (!VU(k, LIMITS_VALID) || dc > VD(k, 72))
            VD(k, 72) = dc;
        VU(k, LIMITS_VALID) = 1;
    }
}
#undef SYS
