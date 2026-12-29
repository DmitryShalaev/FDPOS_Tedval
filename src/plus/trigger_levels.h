/* Round Q6 to the nearest pixel, then smooth across direct neighbours.
   Take the outer shoulder of each mode so that a broad, flat distribution
   (triangle, ramp) stays close to both endpoints. */
static __attribute__((always_inline)) inline U triggerWeight(const uint16_t *h, U i)
{
    return h[i] + h[i+1] + h[i+2];
}

LEVEL_SECTION __attribute__((noinline))
static U triggerShoulder(const uint16_t *h, U edge, int step, U radius)
{
    U peak = 0, i = edge;
    for (U j = 0; j <= radius; j++, i += step) {
        U v = triggerWeight(h, i);
        if (v > peak)
            peak = v;
    }
    while (3 * triggerWeight(h, edge) < 2 * peak)
        edge += step;
    return edge;
}

/* The caller selects the Q6 interval, including its endpoint rules.
   Do not include trigger crossings between separate DPO records. */
static __attribute__((always_inline)) inline void triggerHistogram(
    const uint16_t *p, U n, uint16_t *h)
{
    for (U i = 0; i < 506; ++i)
        h[i] = 0;
    for (U i = 0; i < n; ++i) {
        U x = (p[i] + 32u) >> 6;
        if (x <= 503 && h[x+1] != 65535)
            h[x+1]++;
    }
}

static __attribute__((always_inline)) inline void triggerLevels(
    const uint16_t *h, U *lo, U *hi)
{
    U radius = (*hi - *lo) * 3 / 10;
    *lo = triggerShoulder(h, *lo, 1, radius);
    *hi = triggerShoulder(h, *hi, -1, radius);
}
