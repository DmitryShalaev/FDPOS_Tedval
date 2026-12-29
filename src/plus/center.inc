/* The white dot handles a short tap even if press and release arrive
   within one slow frame. Its timer belongs to the key, never to the
   rise/fall cache or the per-source trigger voltage storage. */

/* Use only committed, consecutive banks. In particular a timeout must
   not add an old tail to the histogram, nor can a partially loaded Roll
   screen be treated as a complete display. */
static __attribute__((noinline, section(".center_record"))) unsigned centerSamples(void)
{
    unsigned banks = S(uint16_t, 0x550);
    unsigned start = S(unsigned, 0x2c4), n = S(unsigned, 0x454);
    if (!banks || banks > 50 || !n || n > 201000 || start > 201000-n)
        return 0;
    if (S(uint8_t, 0x28))
        return n < S(unsigned, 0x6fc) ? n : S(unsigned, 0x6fc);
    unsigned count = n;
    for (unsigned j = 1; j < banks && n <= 201000-start-count; ++j) {
        if (S(unsigned, 0x2c4+4*j) != start+count || S(unsigned, 0x454+4*j) != n)
            break;
        count += n;
    }
    return count;
}

/* Place the halfway point of each waveform on the central graticule.
   A held trace retains its OWN gain and zero across repeated taps and
   changes to V/div. Reusing the live zero would apply the offset twice.
   Only T's screen coordinate follows the selected channel. */
static __attribute__((noinline, section(".center_vertical"))) void centerSignals(void)
{
    unsigned n = centerSamples();
    for (unsigned k = 0; k < 2; k++) {
        unsigned offset = k*192;
        if (!S(uint8_t, 0x3e + 196*k))
            continue;
        unsigned gain = CAPTURE_GAIN(k);
        int base = CAPTURE_ZERO(k);
        if (CAPTURE_GAIN(0) == ~0u || S(uint8_t, 0x665)) {
            gain = S(unsigned, 0x58+offset);
            base = S(int, 0x64+offset);
        }
        unsigned scale = S(unsigned, 0x50+offset);
        int old = S(int, 0x60+offset);
        if (!n || !scale || !gain || S(unsigned, 0x1bc+168*k) != 6 ||
            S(unsigned, 0x1c0+168*k) != 64)
            continue;
        const uint16_t *p = (const uint16_t *)(0x42ac7cf4u+402000*k) + S(unsigned, 0x2c4);
        unsigned level = triggerCenter(p,n,2,0);
        if (level > 503*64)
            continue;
        /* Keep fractional pixels until after vertical magnification.
           The on-disk setup stores a signed 16-bit electrical zero. */
        double shift = (level/64.0-base)*gain/scale;
        int target = shift >= 33019 ? -32768 : shift <= -32516 ? 32767 :
                     251 - (int)(shift + (shift < 0 ? -0.5 : 0.5));
        S(int, 0x60+offset) = target;
        if (S(uint8_t, 0x27c) == k) {
            int v = S(int16_t, 0x27e) + target - clamp(old, -32768, 32767);
            S(int16_t, 0x27e) = clamp(v, 4, 499);
        }
    }
}

__attribute__((section(".center_key"))) void centerButton(volatile uint8_t *keys)
{
    unsigned event = keys[0x70], state = TRIG(4);
    if (!event) {
        if (state) TRIG(4) = 0;
        return;
    }
    unsigned selected = S(uint8_t, 0x664);
    unsigned elapsed = state ? lastTick()-TRIG(3) : 0;
    int normal = !(S(uint8_t, 0x28) | S(uint8_t, 0x652) | S(uint8_t, 0x2aa));
    if (event == 1 && !state) {
        TRIG(3) = lastTick();
        TRIG(4) = 1;
        return;
    }
    if (event != 1 && event != 2)
        return;
    if (event == 2) TRIG(4) = 0;
    /* Retain the STOP shortcuts for advancing an edge filter or its
       duration. Do not wrap to a different mode on a short tap. */
    if (event == 2 && elapsed >= 2000 && S(uint8_t, 0x3c) &&
        !S(uint8_t, 0x28) && !S(uint8_t, 0x652)) {
        unsigned active = 0;
        for (unsigned i = 26; i < 46; i++)
            active += TW(i) != 0;
        if (active == 5) {
            unsigned mode = TRIG(0);
            if (elapsed >= 4000 && (mode == T_GAP || mode == T_INTERVAL))
                triStep(1);
            else if (elapsed >= 4000 && mode == T_SKIP)
                TRIG(2) = TRIG(2) < 8 ? TRIG(2)+1 : 1;
            else
                TRIG(0) = (mode+1)%5;
            S(uint64_t, 0x570) = TRIG(5) = 0;
            return;
        }
    }
    int hold = elapsed > 1000;
    if ((event == 1 && !hold) || state == 2)
        return;
    /* Preserve X anchoring on the active input, independently of the
       trigger source. The 1 s hold is X-only as before. */
    if (normal && selected < 2 && S(uint8_t, 0x3e + 196*selected)) {
        if (!hold) S(uint64_t, 0x570) = 0;
        ((void (*)(unsigned, unsigned))0x430629a9u)(selected, hold);
    }
    if (!hold)
        centerSignals();
    if (event == 1)
        TRIG(4) = 2;
}
