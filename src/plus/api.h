#define EXT 0x43054d30u
#define NEXT (0x43063000u - EXT)
typedef struct {
    unsigned (*touch)(void);
    void (*pre)(void), (*paint)(void), (*corrected)(void), (*shutdown)(void);
    unsigned (*verify)(unsigned, unsigned, unsigned);
    int (*scope_available)(void);
} Interface;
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
} PcInterface;
int gen_channel(int ch, int plateau, int paired_gain, int *mv);
#define PC ((const PcInterface *)0x4305dce0u)
