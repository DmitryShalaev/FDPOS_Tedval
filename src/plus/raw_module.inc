/* Evaluate raw_* on the same pair of unexpanded Q6 banks as CH2/CH1.
   The gate invalidates this snapshot on entry to every sample_scope.
   Only extensionFrame copies it to the VM after the acquisition commits. */
#ifdef PLUS_FAST_PAIR
/* The unrolled loop fits in .aux, leaving room for the original controls
   in .options. Preserve 64-bit integer accumulation for all alignments. */
static AUX PAIR_OPT
#else
static OPTIONS
#endif
int64_t rawProduct(const uint16_t *a, const uint16_t *b, unsigned n)
{
    int64_t dot = 0;
    if (!(((uintptr_t)a ^ (uintptr_t)b) & 2)) {
        if ((uintptr_t)a & 2) {
            dot = *a++ * *b++;
            --n;
        }
#ifdef PLUS_FAST_PAIR
        for (; n >= 16; a += 16, b += 16, n -= 16) {
            const SamplePair *p = (const SamplePair *)a, *q = (const SamplePair *)b;
#pragma GCC unroll 8
            for (unsigned j = 0; j < 8; ++j)
                __asm__("smlald %Q0,%R0,%1,%2" : "+&r"(dot) : "r"(p[j]), "r"(q[j]));
        }
#else
        while (n >= 2) {
            unsigned x = *(const SamplePair *)a, y = *(const SamplePair *)b;
            __asm__("smlald %Q0,%R0,%1,%2" : "+&r"(dot) : "r"(x), "r"(y));
            a += 2;
            b += 2;
            n -= 2;
        }
#endif
    }
#ifdef PLUS_FAST_PAIR
    /* With opposite alignments both inputs must stay on halfword loads. */
#pragma GCC unroll 4
    for (unsigned j = 0; j < n; ++j) dot += (int64_t)a[j] * b[j];
#else
    while (n--) dot += *a++ * *b++;
#endif
    return dot;
}

static __attribute__((section(".rf_code"),noinline)) void captureInputs(unsigned n)
{
    /* The stock 32a58 pass recorded exact extrema of the same central
       window. A valid Q6 code is in 1..32191, n <= 51000. Thus even
       n*dot and both sums multiplied together fit in signed 64 bits. */
    unsigned demand = MOD->demand, sum[2];
    double *out = MOD->samples, unit[2];
    const uint16_t *p[2] = {0, 0};
    for (unsigned j = 0; j < MOD_INPUTS - MOD_RAW; ++j)
        out[j] = MISSING;
    if (S(uint16_t, 0x20) != 63)
        return;
    MeterInterval record = {.end = n};
    for (unsigned k = 0; k < 2; ++k) {
        const uint16_t *q = physicalInput(k, n);
        if (!q) continue;
        out[13] = n;
        out[14] = !!S(uint8_t, 0x279);
        if (!(demand & (1u << k))) continue;
        unsigned hi = S(unsigned, 0xb60 + 40*k), lo = S(unsigned, 0xb64 + 40*k);
        /* Q6 clips at the rails. The electrical zero is a signed setup
           coordinate and can legitimately lie beyond either display rim. */
        int z = S(int, 0x60 + 192*k);
        if (!lo || hi >= 503*64 || lo > hi || z != (int16_t)z || S(unsigned, 0xe0 + 192*k) != 32)
            continue;
        p[k] = q;
        double mean, variance;
        meterMoments(q, &record, &mean, &variance);
        double *v = out + 5*k;
        double scale = S(unsigned, 0x50 + 192*k) / 4032000000.0;
        unit[k] = scale;
        sum[k] = (unsigned)(mean*n + .5);
        v[0] = (mean - z*64)*scale;
        v[2] = __builtin_sqrt(variance)*scale;
        v[1] = __builtin_sqrt(v[0]*v[0] + v[2]*v[2]);
        v[3] = ((int)lo - z*64)*scale;
        v[4] = ((int)hi - z*64)*scale;
    }
    if ((demand & 4) && p[0] && p[1]) {
        int64_t cross = n*rawProduct(p[0], p[1], n) - (int64_t)sum[0]*sum[1];
        double cov = modLong(cross)*unit[0]*unit[1]/(n*n);
        out[10] = cov + out[0]*out[5];
        out[11] = cov;
        if (out[2] && out[7]) {
            double r = cov / (out[2]*out[7]);
            out[12] = r > 1 ? 1 : r < -1 ? -1 : r;
        }
    }
    MOD->fresh = 1;
}
