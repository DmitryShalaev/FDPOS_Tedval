/* A stopped record can be inspected without moving the trigger, changing
   the timebase, or replacing the capture. The two vertical rules are one
   measured duration apart, including the fractional ends. */
static unsigned rfFocus, rfBoxes;
static RF int rfY(int v, unsigned low, unsigned span)
{
    int y = 65-(v-(int)low)*54/(int)span;
    return y < 1 ? 1 : y > 75 ? 75 : y;
}

static RF void rfDetail(unsigned i)
{
    unsigned k = i/2;
    int d = i&1;
    const RFCache *c = rfCache+k;
    const RFResult *r = &c->reading;
    const uint16_t *p = (const uint16_t *)(0x42ac7cf4u + 402000*k) + c->start;
    double left = r->range[d][0], step = (r->range[d][1]-left)/110;
    if (r->status[d] != RF_OK || !(step > 0) || !c->count) return;
    unsigned span = r->hi-r->lo, color = CH(k);
    const Readout *box = readout(250, 116, RF_DETAIL);
    int origin = box->x, top = box->y;
    int x = origin+15, y = top+28, dy = rfOptions & RF_20 ? 11 : 5;
    mid(origin+2, top+2, 50, 23, color, k ? "CH2" : "CH1", 0);
    mid(origin+51, top+2, 75, 23, FG, rfLabel(d), 0);
    char time[24];
    mid(origin+126, top+2, 86, 23, color, rfText(time, RF_OK, r->ns[d]), 0);
    mid(origin+213, top+2, 37, 23, INACTIVE, "X", 0);
    fill(x, y, 221, 77, 0);
    fill(x+55, y, 111, 77, 0x112536);
    for (int j = 0; j < 2; ++j) {
        fill(x, y+(j ? 65-dy : 11+dy), 221, 1, 0x555555);
        fill(x+55+110*j, y, 1, 77, INACTIVE);
    }
    int prev = -1;
    /* Interpolate only inside the captured support. Cover every sample
       between consecutive display columns so a narrow glitch survives
       horizontal compression. */
    unsigned first = 0;
    for (int j = 0; j <= 220; ++j) {
        double u = left+(j-55)*step;
        if (u < 0 || u > c->count-1) continue;
        unsigned a = (unsigned)u;
        int v = p[a];
        if (a+1 < c->count) v += (int)((p[a+1]-v)*(u-a));
        int next = rfY(v, r->lo, span);
        if (prev < 0) {
            prev = next;
            first = a;
        }
        int lo = prev < next ? prev : next, hi = prev > next ? prev : next;
        if (first <= a) {
            unsigned range = meterExtrema(p+first, a-first+1);
            int b = rfY(range>>16, r->lo, span), e = rfY((uint16_t)range, r->lo, span);
            if (lo > b) lo = b;
            if (hi < e) hi = e;
        }
        first = a+1;
        fill(x+j, y+lo, 1, 1+hi-lo, color);
        prev = next;
    }
    for (int j = 0; j < 2; ++j)
        fill(x+53+110*j, y-2+(j == d ? 65-dy : 11+dy), 5, 5, 0xffffff);
}

/* Only actual values open details, and only in STOP. The parent card
   also keeps warning cells and the header out of waveform gestures. */
static RF int rfTouch(int x, int y, int tap)
{
    if (!S(uint8_t, 0x3c) || VMODE == 2 || page || S(uint8_t, 0x652) || TW(23))
        return 0;
    unsigned choice = 0;
    const Readout *box = cardBox(RF_CARD);
    int py = box->y+24;
    for (unsigned k = 0; k < 2; ++k) {
        if (!(rfBoxes & (3u << (2*k)))) continue;
        int px = box->x+62;
        for (unsigned j = 0; j < 2; ++j) {
            if (!(rfBoxes & (5u<<j))) continue;
            unsigned i = 2*k+j;
            if ((rfBoxes & (1u<<i)) && rfCache[k].reading.status[j] == RF_OK &&
                hit(x,y,px,py,94,23)) {
                if (!tap || !tapped(x,y,px,py,94,23)) return 1;
                choice = 1+i;
            }
            px += 94;
        }
        py += 23;
    }
    if (!choice && (!rfFocus || cardAt(x,y) != RF_DETAIL)) return 0;
    rfFocus = choice == rfFocus ? 0 : choice;
    dirty();
    return 1;
}
