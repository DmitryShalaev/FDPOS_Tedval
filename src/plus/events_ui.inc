/* Volatile controls. A module can provide the initial channel and limit,
   but the bank monitor also works with no file on the card. */
static EVENT unsigned stepLimit(unsigned current, int up)
{
    unsigned prior = 0;
    for (unsigned base = 1; base < 1000000000; base *= 10)
        for (unsigned m = 1; m <= 5; m = m == 1 ? 2 : m == 2 ? 5 : 10) {
            unsigned next = m * base;
            if (up && current < next)
                return next;
            if (!up && current <= next)
                return prior;
            prior = next;
        }
    return up ? 1000000000 : prior;
}

/* Side panel of ACQ. Keep control geometry common to paint and touch. */
enum { BX = 56, BY = 219, BW = 342, BH = 332,
       BL = BX+20, BC = BL+153, BR = BL+248, WB = 302,
       CHANNEL_Y = 282, LIMIT_Y = 373, ARM_Y = 432, KEY_H = 40 };

static EVENT void eventKeys(void)
{
    EventState *s = EVENTS;
    fill(BX, BY, BW, BH, PANEL);
    lineText(BL, BY+21, FG, T("FPGA segments", "Сегменты FPGA"));
    mid(BL+152, BY+10, 150, 36, INACTIVE, S(uint8_t,0x27c) ? "TRI = CH2" : "TRI = CH1", 0);
    for (unsigned k = 0; k < 4; k++)
        key(BL + 76*k, CHANNEL_Y, 73, KEY_H, !k ? T("Off", "Выкл.") :
            k == 1 ? "CH1" : k == 2 ? "CH2" : "TRI", s->mode == k);
    lineText(BL, 341, FG, T("Pulse shorter than", "Импульс короче"));
    key(BL, LIMIT_Y, 54, KEY_H, "-", 0);
    key(BR, LIMIT_Y, 54, KEY_H, "+", 0);
    if (!s->limit)
        mid(BL+56, LIMIT_Y, 190, KEY_H, INACTIVE, T("No width limit", "Без порога"), 0);
    else {
        char label[24];
        unsigned value = s->limit, unit = 0;
        while (value%1000 == 0) {
            value /= 1000;
            unit++;
        }
        append(label, numstr(label, value, 0, 0),
               unit == 3 ? T(" s", " с") : unit == 2 ? T(" ms", " мс") :
               unit == 1 ? T(" us", " мкс") : T(" ns", " нс"));
        mid(BL+56, LIMIT_Y, 190, KEY_H, CH2, label, 0);
    }
    if (s->mode && s->limit)
        key(BL, ARM_Y, 149, KEY_H, T("Stop on hit", "Стоп по событию"), s->once);
    else
        mid(BL, ARM_Y, 149, KEY_H, INACTIVE, "STOP --", 0);
    key(BC, ARM_Y, 149, KEY_H, T("Clear", "Очистить"), 0);
    fill(BL, 492, WB, 1, KEY);
    unsigned tb = S(uint8_t,0x588);
    const char *why = 0;
    if (S(uint8_t,0x652))
        why = T("Switch off X-Y", "Отключите X-Y");
    else if (S(uint8_t,0x27a) || tb < 12 || tb > 28)
        why = T("Auto 5ns..1ms/div", "Auto 5нс..1мс/дел");
    else if (s->mode && !S(uint8_t, (s->mode == 3 ? S(uint8_t,0x27c) : s->mode-1) ? 0x102 : 0x3e))
        why = T("Input off", "Канал выключен");
    mid(BL, 496, WB, 45, why ? WARN : INACTIVE, why ? why :
        !s->mode ? T("Select input or TRI", "Выберите канал или TRI") :
        !s->limit ? T("Set width to use STOP", "Для STOP задайте порог") :
        s->once ? T("Stop on first short pulse", "Стоп на первом нарушении") :
                  T("Keep shortest pulse", "Запомнить кратчайший импульс"), 0);
}

static EVENT void touchEvents(int x, int y)
{
    unsigned mode = EVENTS->mode, limit = EVENTS->limit, once = 0;
    if (mode && limit && tapped(x, y, BL, ARM_Y, 149, KEY_H))
        once = !EVENTS->once;
    else if (tapped(x, y, BL, LIMIT_Y, 54, KEY_H))
        limit = stepLimit(limit, 0);
    else if (tapped(x, y, BR, LIMIT_Y, 54, KEY_H))
        limit = stepLimit(limit, 1);
    else if (!tapped(x, y, BC, ARM_Y, 149, KEY_H)) {
        unsigned k = (unsigned)(x-BL) / 76;
        if (k >= 4 || !tapped(x, y, BL+76*k, CHANNEL_Y, 73, KEY_H) || k == mode)
            return;
        mode = k;
    }
    eventReset(mode, limit);
    EVENTS->once = once;
    if (MOD->status == MOD_READY)
        clearModule();
}

/* In STOP a short tap on the summary opens the retained minimum, or
   the first current bank when no pulse matched. The left/right ends
   of the detail are navigation keys over its *whole* height. Keep the
   middle as the original quick close target. Never alter the EP0 page
   pin or either copy of the sticky event while browsing. */
enum { MIN_VIEW = 1, BANK_VIEW = 2, VIEW_WIDTH = 276, VIEW_KEY = 64 };

static int eventValid(const EventReport *r)
{
    return r && r->magic == 0x31455344u && r->sequence && r->rate && r->rate <= 1000000000000ull &&
           !r->invalid && r->requested <= BANKS && r->captured &&
           r->captured <= r->requested && r->samples >= TRACE_POINTS && r->samples <= 51000 &&
           r->channel < 2 && r->enabled <= 3 && (r->enabled & (1u << r->channel));
}

static int usableBank(const EventReport *r, const BankInfo *v)
{
    if (v->flags & (INVALID_BANK | NO_INPUT) || v->start > r->samples-TRACE_POINTS)
        return 0;
    unsigned span = shortest(v->high,v->low), end = (r->samples-1) << 16;
    if (span && ((v->flags & (SAT1 << r->channel)) || v->crossing > end ||
                 span > end-v->crossing || span != (v->flags & HIGH_SPAN ? v->high : v->low)))
        return 0;
    for (unsigned k = 0; k < 2; k++)
        if ((r->enabled & (1u << k)) && v->lo[k] > v->hi[k]) return 0;
    return 1;
}

static int hasMinimum(const EventPage *page)
{
    const EventReport *r = &page->report;
    const Preview *t = &page->saved;
    return r->savedSequence && r->savedWidth && t->magic == 0x31525444u &&
           t->size == TRACE_POINTS && t->sequence == r->savedSequence && t->frame == r->savedFrame &&
           t->index == r->savedIndex && t->index < BANKS && usableBank(r,&t->info) &&
           shortest(t->info.high,t->info.low) == r->savedWidth;
}

static int hasBank(const EventPage *page, unsigned i)
{
    const EventReport *r = &page->report;
    return i < r->captured && usableBank(r, r->bank+i) &&
           (page->stride == TRACE_POINTS || page->stride == r->samples) &&
           page->stride <= 51000 && bankWords(page)*r->captured <= PAGE_WORDS &&
           (uintptr_t)page->stream == EVENT_DATA + (page-EVENTS->pages)*PAGE_STRIDE;
}

static const Preview *eventSelection(const EventPage *page, unsigned view)
{
    if (view == MIN_VIEW)
        return hasMinimum(page) ? &page->saved : 0;
    const Preview *t = &EVENTS->local;
    const EventReport *r = &page->report;
    if (view < BANK_VIEW || !hasBank(page,view-BANK_VIEW) ||
        t->magic != 0x31525444u || t->size != TRACE_POINTS ||
        t->sequence != r->sequence || t->frame != r->frame || t->index != view-BANK_VIEW)
        return 0;
    return t;
}

static void eventTouch(unsigned id, int x)
{
    EventState *s = EVENTS;
    const EventPage *p = s->published;
    if (!S(uint8_t, 0x3c) || !eventAvailable() || !p ||
        !eventCurrent(&p->report) || !eventValid(&p->report))
        return;
    unsigned view = s->showSaved, last = p->report.captured+1;
    int direction = 0;
    if (id == EVENT_DETAIL) {
        const Readout *box = cardBox(id);
        if (!eventSelection(p,view)) return;
        int a = x - box->x, b = PX(8) - box->x;
        int prev = a < VIEW_KEY, next = a >= VIEW_WIDTH-VIEW_KEY;
        if (prev != (b < VIEW_KEY) || next != (b >= VIEW_WIDTH-VIEW_KEY)) return;
        if (last > BANK_VIEW || hasMinimum(p)) direction = next-prev;
    } else if (!eventSelection(p,view)) {
        view = 0;
        direction = 1;
    }
    unsigned selected = 0;
    if (direction) {
        /* At most 24 current banks plus the retained event. Skip a
           malformed slot before computing any stream address. */
        for (unsigned n = 0; n < last; ++n) {
            view += direction;
            if (view > last) view = 1;
            if (!view) view = last;
            if (view == MIN_VIEW) {
                if (!hasMinimum(p)) continue;
            } else {
                if (!hasBank(p,view-BANK_VIEW)) continue;
                eventPreview(&s->local,p,view-BANK_VIEW);
            }
            selected = view;
            break;
        }
    }
    s->showSaved = selected;
    dirty();
}

static int currentBank(const EventReport *r, const Preview *t)
{
    return t->sequence == r->sequence && t->frame == r->frame;
}

static void eventHeading(int x, int y, const EventPage *page, const Preview *t)
{
    const EventReport *r = &page->report;
    char title[20] = "S", step[24] = "dt ";
    int saved = t == &page->saved;
    int i = 1;
    if (saved) {
        append(title,0,"MIN S");
        i = 5;
    }
    i += numstr(title+i, 1 + t->index, 0, 0);
    if (!saved) {
        title[i++] = '/';
        numstr(title+i, r->captured, 0, 0);
    }
    if (r->captured > 1 || hasMinimum(page)) {
        /* The native font tables leave both angle brackets blank. */
        fill(x+1,y+1,22,22,KEY);
        fill(x+253,y+1,22,22,KEY);
        for (int d = -6; d <= 6; d++) {
            fill(x+7+absval(d),y+12+d,4,1,CH2);
            fill(x+265-absval(d),y+12+d,4,1,CH2);
        }
    }
    mid(x+23,y,57,24,CH(r->channel),title,0);
    int prior = !currentBank(r,t);
    unsigned flags = t->info.flags;
    mid(x+80,y,44,24,prior ? CH1 : flags & EDGE_KEPT ? OKAY : flags & EDGE_LATCH ? WARN : INACTIVE,
        prior ? T("Prior","Ранее") : flags & EDGE_KEPT ? "TRI" :
        flags & EDGE_LATCH ? "TRI?" : T("Free","Своб."),0);
    mid(x+124,y,52,24,INACTIVE,T("Y Auto","Y Авто"),0);
    double dt = eventNs(r,65536);
    int us = dt >= 1000;
    if (us) dt *= .001;
    int dp = dt < 100 ? 2 : 1;
    append(step,3+numstr(step+3,(int)(dt*(dp == 2 ? 100 : 10)+.5),dp,0),us ? "us" : "ns");
    mid(x+176,y,77,24,FG,step,0);
}

/* Paired Q6 record, one ADC position per pixel. Each lane uses its own
   complete segment extrema. A plateau stays flat, even at clipping. */
static __attribute__((noinline)) void eventPlot(const EventPage *page, const Preview *t)
{
    const EventReport *r = &page->report;
    const BankInfo *v = &t->info;
    int h = r->enabled == 3 ? 110 : 70;
    if (h == 110 && DOCK->nextRight+h > DOCK->bottom) h = 90;
    unsigned lane = h == 90 ? 27 : 37;
    const Readout *box = readout(VIEW_WIDTH, h, EVENT_DETAIL);
    int x = box->x, y = box->y;
    eventHeading(x,y,page,t);
    unsigned spanQ = shortest(v->high,v->low);
    int start = ((v->crossing+32768)>>16)-v->start;
    int end = ((v->crossing+spanQ+32768)>>16)-v->start;
    if (end > TRACE_POINTS) end = TRACE_POINTS;
    for (unsigned k = 0; k < 2; ++k) {
        if (!(r->enabled & (1u << k))) continue;
        fill(x+10, y+25, TRACE_POINTS, lane, 0);
        if (spanQ && start >= 0 && start < TRACE_POINTS)
            fill(x+10+start, y+25, end > start ? end-start : 1, lane, 0x552b15);
        unsigned span = v->hi[k]-v->lo[k], prev = 0;
        for (unsigned j = 0; j < TRACE_POINTS; ++j) {
            unsigned q = t->trace[k][j];
            q = q < v->lo[k] ? 0 : q > v->hi[k] ? span : q-v->lo[k];
            unsigned next = span > 0 ? (q*(lane-5)+span/2)/span : (lane-5)/2;
            if (!j) prev = next;
            unsigned a = next < prev ? next : prev, b = next > prev ? next : prev;
            fill(x+10+j, y+22+lane-b, 1, b-a+1, CH(k));
            prev = next;
        }
        if (v->flags & (SAT1 << k))
            fill(x+3, y+25, 4, lane, WARN);
        y += lane+3;
    }
}

static EVENT void eventPaint(void)
{
    if (!EVENTS->mode)
        return;
    EventPage *page = EVENTS->published;
    const EventReport *r = page ? &page->report : 0;
    unsigned current = eventAvailable();
    unsigned active = current && eventCurrent(r);
    unsigned valid = active && eventValid(r);
    const Readout *box = readout(236, valid ? 65 : 45, EVENT_CARD);
    int left = box->x, top = box->y;
    fill(left, top, 3, valid ? 65 : 45, valid ? CH(r->channel) : INACTIVE);
    FACE(FONT14);
    GAP(1);
    unsigned fired = active && r->state && S(uint8_t, 0x3c);
    at(left+11, top+5, fired ? WARN : EVENTS->once ? CH2 : FG,
       fired ? "STOP" : EVENTS->once ? "ARM" : "FPGA");
    if (!valid) {
        const char *why = !current ? T("Auto 5ns..1ms/div", "Auto 5нс..1мс/дел") :
                          !active ? T("Waiting for data", "Ожидание данных") :
                          r->channel < 2 && !(r->enabled & (1u << r->channel)) ? T("Input off", "Канал выключен") :
                                       T("Invalid record", "Ошибка записи");
        at(left+11, top+25, INACTIVE, why);
        return;
    }
    at(left+57, top+5, CH(r->channel), r->channel ? "CH2" : "CH1");
    char count[24] = "TRI ";
    int end = 4 + numstr(count+4, r->accepted, 0, 0);
    count[end++] = '/';
    numstr(count+end, r->captured, 0, 0);
    int stopped = S(uint8_t, 0x3c);
    const Preview *t = stopped ? eventSelection(page,EVENTS->showSaved) : 0;
    mid(left+115, top+3, stopped ? 99 : 118, 18, FG, count, 0);
    if (stopped) {
        /* The complete summary remains the open/close target. */
        for (int d = -5; d <= 5; d++)
            fill(left+224+d, top+(t ? 8+absval(d) : 13-absval(d)), 1, 3, CH2);
    }
    int highlight = t && currentBank(r,t);
    int w = 216/r->requested;
    for (unsigned i = 0; i < r->requested; ++i) {
        const BankInfo *v = r->bank+i;
        unsigned col = i >= r->captured ? KEY :
                       v->violations || (v->flags & (SAT1 << r->channel)) ? WARN :
                       v->flags & EDGE_KEPT ? OKAY : v->flags & EDGE_LATCH ? CH1 : INACTIVE;
        fill(left+11+i*w, top+26, w-2, 8, col);
        if (highlight && t->index == i)
            fill(left+11+i*w, top+35, w-2, 3, CH(r->channel));
    }
    unsigned saved = t ? t == &page->saved : (r->savedWidth && hasMinimum(page));
    unsigned width = saved ? r->savedWidth : t ? shortest(t->info.high,t->info.low) :
                     shortest(r->high,r->low);
    if (width) {
        char value[24];
        double ns = eventNs(r, width);
        int n = numstr(value, (int)(ns * (ns >= 10000 ? .01 : 10) + .5), 1, 0);
        append(value, n, ns >= 10000 ? " us" : " ns");
        unsigned flags = t ? t->info.flags : saved ? r->savedFlags :
                         r->best < r->captured ? r->bank[r->best].flags : 0;
        unsigned col = flags & SHORT_SPAN ? WARN : FG;
        at(left+11, top+42, col, saved ? (flags & HIGH_SPAN ? "MIN+" : "MIN-") :
                                        (flags & HIGH_SPAN ? "T+" : "T-"));
        mid(left+50, top+40, 99, 18, col, value, 0);
    } else {
        unsigned clip = t ? t->info.flags & (SAT1 << r->channel) : r->clipped;
        at(left+11, top+42, clip ? WARN : INACTIVE, clip ? "CLIP" : "T --");
    }
    if (r->threshold) {
        char total[16] = "N ";
        if (r->total > 9999999)
            append(total,2,"9999999+");
        else
            numstr(total+2, r->total, 0, 0);
        mid(left+148, top+40, 84, 18, r->total ? WARN : INACTIVE, total, 0);
    }
    if (t) eventPlot(page,t);
}
