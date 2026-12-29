/* FPGA job diagnostics. This block is local to the installed handshake
   veneer so failures during early board setup are not lost on boot. */
#ifndef PLUS_JOBS_H
#define PLUS_JOBS_H
typedef struct {
    unsigned failures, startTimeouts, readyTimeouts, invalid, pending, tick;
} JobStatus;
#define JOBS ((volatile JobStatus *)0x40049fe8u)
_Static_assert(sizeof(JobStatus) == 24, "job status layout");
#endif
