#include "clock.h"
#include "jobs.h"
#define EXT 0x4304ed30u
#define NEXT (0x43068c30u - EXT)
#define FIRST_READ 0xf000u
/* Foreground-only flags at the head of the runtime area, outside the payload. */
#define EXT_RUNTIME 0x43be1000u
#define EXT_ACTIVE (*(volatile unsigned *)EXT_RUNTIME)
#define EXT_SEEN (*(volatile unsigned *)(EXT_RUNTIME + 4))
#define EXT_RAW 8u
#define EXT_FRESH (*(volatile unsigned *)(EXT_RUNTIME + 24))
/* Private DDR beyond the LCD, PC transfer and extension state. */
#define PC_FROZEN 0x43c00000u
#define EVENT_DATA 0x43cd0000u
#define EVENT_STICKY 0x43e00000u
typedef struct {
    unsigned (*touch)(void);
    int (*pre)(void);
    void (*paint)(unsigned caller), (*corrected)(void), (*shutdown)(void);
    unsigned (*verify)(unsigned, unsigned, unsigned);
    int (*scope_available)(void);
    void (*monitor_request)(const uint8_t *);
    void (*usb_lost)(void);
    void (*menu)(const uint16_t *descriptor, unsigned id);
    unsigned (*segments)(unsigned event, unsigned value);
    void (*startup)(void);
    void (*frame)(void);
} Interface;
enum { DPO_ARM, DPO_INPUT, DPO_DONE, DPO_WAIT, DPO_MID, DPO_BANK };
#define API ((const Interface *)EXT)
unsigned crc(const void *data, unsigned size);
/* Volatile for this boot only. The stock FPGA selector 0x63 is not
   an output switch. Zero requests a flat waveform at nominal 0 V. */
extern volatile unsigned gen_enabled;

/* PC functions share the panel's boot CRC. */
typedef struct {
    void (*request)(const uint8_t *);
    int (*service)(void);
    void (*cancel)(void), (*finish)(void), (*native_table)(void);
    unsigned (*frequency)(void);
    int (*gen_channel)(int ch, int plateau, int paired_gain, int *mv);
    int (*wake)(void);
} PcInterface;
int gen_channel(int ch, int plateau, int paired_gain, int *mv);
#define PC ((const PcInterface *)0x4305dce0u)
