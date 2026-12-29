/* Dedicated high-impedance probes only. Neither pin is a real bus endpoint.
   The 2 MHz push-pull outputs synthesize BOTH sides, including I2C ACKs. */
#define DMA(o) REG(0x40020000u + (o))
#define CCR2   DMA(0x1c)
#define CPAR2  DMA(0x24)
#define CMAR2  DMA(0x28)
enum { BUS_BUFFER_WORDS = 320, DMA_TE2 = 1u << 7 };
/* No C startup. The entire active region is filled before the first request.
   A separate NOLOAD address range keeps BSRR words outside the code image. */
static volatile uint32_t stream[BUS_BUFFER_WORDS] __attribute__((section(".pulsebus")));

/* Each entry contains PA1:PA0 levels. One word sets/resets exactly these
   two pins atomically. No register-wide writes to GPIOA_ODR. */
static uint32_t pins(unsigned state)
{
    state &= 3;
    return state | ((state ^ 3u) << 16);
}

#define TX(v,i,m) ((((v) >> (i)) & 1u) * 2u + (m))
#define UART(v,m) (m),TX(v,0,m),TX(v,1,m),TX(v,2,m),TX(v,3,m), \
                      TX(v,4,m),TX(v,5,m),TX(v,6,m),TX(v,7,m),2u+(m)
static const uint8_t uart[] = {
    2,2,2,2,2,2,2,2,2,2,2,2,2,2,  /* 14 idle bits, then 8N1 */
    UART(0x55,1), UART(0xa6,0), UART(0x00,0), UART(0xff,0), UART(0x39,0)
};
#undef UART
#undef TX

/* Moves on SDA/MOSI are placed one full step away from either clock edge.
   A bit takes four steps, 5 us per step. SCL/SCLK is PA0. */
#define BIT(v) ((v)&1u)*2u, ((v)&1u)*2u+1, ((v)&1u)*2u+1, ((v)&1u)*2u
#define OCTET(v) BIT((v)>>7),BIT((v)>>6),BIT((v)>>5),BIT((v)>>4), \
                 BIT((v)>>3),BIT((v)>>2),BIT((v)>>1),BIT(v)
static const uint8_t spi[] = {
    0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,
    OCTET(0x96), OCTET(0x3d), OCTET(0xa5), OCTET(0), OCTET(0xff)
};
static const uint8_t i2c_pattern[] = {
    3,3,3,3,3,3,3,3,3,3,3,3,3,3,3,3,
    1,0,                             /* START */
    OCTET(0xa4), BIT(0),             /* 0x52 W, ACK */
    OCTET(0x19), BIT(0),             /* data, ACK */
    2,3,1,0,                         /* repeated START */
    OCTET(0xa5), BIT(0),             /* 0x52 R, ACK */
    OCTET(0x96), BIT(0),             /* data, ACK */
    OCTET(0x3d), BIT(1),             /* data, NACK */
    0,1,3                            /* STOP */
};
#undef OCTET
#undef BIT
_Static_assert(LENGTH(uart) == 64 && LENGTH(spi) == 176 &&
               LENGTH(i2c_pattern) == 205, "bus recipe length");

/* This source owns TIM2 and TIM3. Do not steal a foreign DMA channel. */
static void bus_stop(void)
{
    TIM(0x0c) = 0;
    TIM(0x00) = 0;
    if ((RCC(0x14) & 1u) && CPAR2 == (uintptr_t)&BSRR && CMAR2 == (uintptr_t)stream) {
        CCR2 = 0;
        (void)CCR2;
        DMA(4) = 0xf0;               /* clear channel 2 flags only */
    }
    __asm__ volatile ("dsb" ::: "memory");
}

static int bus_start(const Profile *p)
{
    RCC(0x14) |= 1;                 /* DMA1 clock */
    (void)RCC(0x14);
    /* RM0008 DMA1 channel 2 has OR-ed request sources. TIM3 was just
       reset. Reject other enabled requests, even on an idle peripheral. */
    if ((CCR2 & 1u)
        || ((RCC(0x18) & (1u<<11)) && (REG(0x40012c0cu) & (1u<<9))) /* TIM1 CC1 */
        || ((RCC(0x18) & (1u<<12)) && (REG(0x40013004u) & 1u))      /* SPI1 RX */
        || ((RCC(0x1c) & (1u<<18)) && (REG(0x40004814u) & (1u<<7)))) /* USART3 TX */
        return 0;
    const uint8_t *recipe = p->mode == UART_BUS ? uart : p->mode == SPI_BUS ? spi : i2c_pattern;
    if (p->mode == MARKER) {
        /* 1 kHz PA0, 50% high. PA1 starts 100 us later, then counts
           from 50 through 800 us in steps of 50 us, repeating every 16 ms. */
        for (unsigned frame = 0; frame < 16; ++frame)
            for (unsigned slot = 0; slot < 20; ++slot)
                stream[20*frame+slot] = pins((slot < 10) | ((slot >= 2 && slot <= frame+2) << 1));
    } else {
        for (unsigned j = 0; j < p->a; ++j)
            stream[j] = pins(recipe[j]);
    }
    BSRR = stream[p->a - 1];        /* stable idle until the first wrap */
    TIM(0x28) = 0;
    TIM(0x2c) = p->ticks - 1;
    TIM(0x14) = 1;                  /* UG before UDE so the first entry is not consumed */
    TIM(0x10) = 0;
    DMA(4) = 0xf0;
    CPAR2 = (uintptr_t)&BSRR;
    CMAR2 = (uintptr_t)stream;
    DMA(0x20) = p->a;
    /* High priority, 32-bit memory and peripheral, fixed peripheral
       address, incrementing SRAM source, circular memory-to-peripheral. */
    __asm__ volatile ("dmb" ::: "memory");
    CCR2 = (2u<<12) | (2u<<10) | (2u<<8) | (1u<<7) | (1u<<5) | (1u<<4) | 1;
    TIM(0x0c) = 1u<<8;              /* update DMA request */
    TIM(0) = 1;
    return 1;
}
