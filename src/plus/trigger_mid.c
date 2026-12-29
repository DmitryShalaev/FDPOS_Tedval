/* Replace the factory 0x4006382c entry used by both the 50% button
   and AutoSet after it has selected a source and timebase. Input and
   output levels count vertical pixels upwards from the bottom. */
#include <stdint.h>

#define SYS(t, o) (*(volatile t *)(0x40544e68u + (o)))
typedef unsigned U;

#define LEVEL_SECTION __attribute__((section(".trigger_50")))
#include "trigger_levels.h"
#undef LEVEL_SECTION

__attribute__((section(".trigger_50")))
void trigger50(void)
{
    U channel = SYS(uint8_t, 0x27c);
    if (channel > 1)
        return;
    U block = 0xb28 + 28 * channel;
    U lo = SYS(U, block + 4), hi = SYS(U, block), span = hi - lo;
    if (hi < lo || hi > 503)
        return;
    U mid = lo + span / 2;
    U n = SYS(U, 0x7bc), shift = SYS(U, 0x1bc);
    const uint16_t *p = (const uint16_t *)SYS(U, 0x7b4 + 4 * channel);
    if (span >= 8 && p && n > 20 && n <= 201000 && shift == 6) {
        /* Same margins as the peak detector. Count the two histograms
           independently of duty cycle, including one-sample pulses. */
        uint16_t h[506];
        triggerHistogram(p + 10, n - 20, h);
        triggerLevels(h, &lo, &hi);
        span = hi - lo;
        mid = lo + span / 2;
        /* Only the AutoSet BL at 0x4004ce3c may score other levels.
           The ARM-to-Thumb veneer preserves its link to 0x4004ce40.
           An explicit 50% tap always requests the centre. */
        if ((uintptr_t)__builtin_return_address(0) == 0x4004ce40u) {
            U a = lo + span * 3 / 10, b = lo + span * 7 / 10;
            U left = 0, centre = 0, right = 0;
            U prev = p[10] >> 6;
            for (U i = 10; i < n - 10; ++i) {
                U x = p[i] >> 6;
                left += ((x - a) ^ (prev - a)) >> 31;
                centre += ((x - mid) ^ (prev - mid)) >> 31;
                right += ((x - b) ^ (prev - b)) >> 31;
                prev = x;
            }
            /* Only leave 50% for substantial ringing. An isolated glitch must
               not move the trigger to the 10% or 90% bins. */
            U best = left < right ? left : right;
            if (best && centre >= 4 && 2 * centre >= 5 * best)
                mid = left < right ? a : b;
        }
    }
    SYS(uint16_t, 0x27e) = mid;
}
