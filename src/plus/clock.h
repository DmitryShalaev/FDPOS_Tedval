/* Two independent clock domains, in the slot previously occupied by
   the private MS5351 literal pool. Keep failures even before Plus boot. */
#ifndef PLUS_CLOCK_H
#define PLUS_CLOCK_H
typedef struct {
    unsigned failures[2], hz[2], failed[2], target[2], tick[2];
} ClockStatus;
#define OSC ((volatile ClockStatus *)0x4005f530u)
_Static_assert(sizeof(ClockStatus) == 40, "clock status layout");
#endif
