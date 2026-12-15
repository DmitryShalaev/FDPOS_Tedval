#ifndef PLUS_PC_CAPTURE_H
#define PLUS_PC_CAPTURE_H

#include <stdint.h>

/* Calibrated 16-bit display samples. The interval between adjacent words
 * is 1000 / rate_mhz seconds. Striding by step takes one bank per column.
 * uV = (word / q - zero[ch]) * gain_uv[ch] / ydiv, with fractional division. */
#define PC_CH1 0x42ac7cf4u
#define PC_CH2 0x42b29f44u
struct pc_frame {
    uint32_t sequence, start, count, step;
    uint64_t rate_mhz;
    uint32_t gain_uv[2];
    int32_t zero[2];
    uint32_t ydiv, q;
};

enum {
    PC_CAPTURE_WAIT = 0,
    PC_CAPTURE_READY = 1,
    PC_CAPTURE_INVALID = -1,
    PC_CAPTURE_MODE = -2,
    PC_CAPTURE_TIMEOUT = -3,
    PC_CAPTURE_DATA = -4,
    PC_CAPTURE_GEN = -5
};

/* Read-only limits for the optional DC offset command, in mV. */
struct pc_limits {
    uint16_t max_offset, max_vpp;
};
struct pc_limits pc_gen_limits(uint32_t vpp_mv);
int pc_gen_valid(uint32_t vpp_mv, int32_t offset_mv);

/* GUI thread only. Zero Vpp selects an external signal and requires zero
 * offset. The first point saves the user settings for the whole
 * sweep. On READY, snapshot both channels before the next capture. Call
 * pc_next for another record or pc_point to retune. Always call pc_end on
 * exit, cancellation, connection loss and shutdown. */
int pc_point(uint32_t hz, uint32_t vpp_mv, uint32_t settle_ms, int32_t offset_mv);
int pc_poll(void);
int pc_next(void);
int pc_active(void);
int pc_cancelled(void);
void pc_end(void);
/* Also usable outside a sweep for manual reads. 1 = valid, 0 = unavailable. */
int pc_frame(struct pc_frame *out);

#endif
