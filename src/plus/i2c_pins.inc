/* Single-master open-drain GPIO. PIN_MUX and PIN_PORT select a bank.
   SDA/SCL are the GPIO output bits in the mux, DATA/CLOCK in DAT. */
static inline void drive(U low)
{
    PIN_MUX = (PIN_MUX & ~(7u * BOTH)) | low;
}

/* Return 0 or 1 for SDA, 2 for a stuck clock. The interval starts
   after the clock has actually risen, including any clock stretch. */
static U high(U low)
{
    drive(low);
    for (U i=0; i<64; i++) {
        if (PIN_PORT & CLOCK) {
            delay(PIN_HIGH_US);
            return !!(PIN_PORT & DATA);
        }
        delay(1);
    }
    return 2;
}

static U bit(U low)
{
    drive(SCL|low);
    delay(2);
    U v = high(low);
    drive(SCL|low);
    return v;
}

static U start(U repeated)
{
    if (repeated) {
        drive(SCL);
        delay(2);
    } else {
        /* Only the first START can require bus clear. No stray clocks
           between the two START conditions in a register read. */
        for (U i=0; !(PIN_PORT&DATA) && i<9; i++) {
            if (bit(0)>1) return 1;
            delay(2); /* also observe tLOW on the final recovery pulse */
        }
        if (!(PIN_PORT&DATA)) return 1; /* STOP only, do not clock a new START */
    }
    if (high(0)!=1) return 1;
    drive(SDA);
    delay(2);
    drive(BOTH);
    return 0;
}

static U send(U byte)
{
    for (U mask=0x80; mask; mask>>=1)
        if (bit(byte & mask ? 0 : SDA)>1) return 1;
    return bit(0); /* ninth rising edge, a NACK ends this transaction */
}

static U beginBus(void)
{
    drive(0);
    PIN_PORT &= ~(DATA | CLOCK);
    delay(2);
    return start(0);
}

static U endBus(void)
{
    /* STOP. Leave both wires released, even after clock timeout. */
    drive(BOTH);
    delay(2);
    U error = high(SDA)>1;
    drive(0);
    delay(2);
    return error || (PIN_PORT & (DATA|CLOCK)) != (DATA|CLOCK);
}
