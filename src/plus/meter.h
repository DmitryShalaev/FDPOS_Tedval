/* Shared ABI of the fixed-address R41 meter records. */
#define METER_AT(t, a) (*(volatile t *)(uintptr_t)(a))

/* Calibration of the retained Q6 sample banks. */
#define CAPTURE_GAIN(k) METER_AT(unsigned, 0x40076f34u + 8*(k))
#define CAPTURE_ZERO(k) METER_AT(int, 0x40076f38u + 8*(k))

#define VMODE METER_AT(unsigned, 0x430606dc)
#define HOLD METER_AT(unsigned, 0x430606f0)
#define AVG METER_AT(unsigned, 0x430606f8)
#define VU(k, i) METER_AT(uint8_t, 0x43060700 + 128 * (k) + (i))
#define VD(k, i) METER_AT(double, 0x43060700 + 128 * (k) + (i))
#define FREQ(k) METER_AT(double, 0x43060808 + 8 * (k))
enum { AVG_COUNT = 120, READING_STATE = 121, LIMITS_VALID = 122 };
void rollValues(void);
