#define EXT 0x43054d30u
#define NEXT (0x43063000u - EXT)
typedef struct {
    unsigned (*touch)(void);
    void (*pre)(void), (*paint)(void), (*corrected)(void), (*shutdown)(void);
    unsigned (*verify)(unsigned, unsigned, unsigned);
} Interface;
#define API ((const Interface *)EXT)
