/* FNIRSI has three RGB565 buffers. Menu painters target a temporary layer.
   Their opening animation bypasses the normal full-frame paint callback.
   Prepare all keys there once, then move both rectangles in the same step. */
#define LAYER 0x4233cbbcu
#define SCENE 0x41bfbf68u
#define FRONT 0x41fb8fe8u
#define COPY_PIXELS ((void (*)(unsigned, unsigned, unsigned))0x40035728u)

typedef struct {
    unsigned target, face, layout, metrics, ink;
} PaintState;
static OPTIONS void startPaint(PaintState *s, unsigned target)
{
    s->target = R(unsigned, 0x40095498);
    s->face = R(unsigned, 0x42e68c74);
    s->layout = R(unsigned, 0x42e68be0);
    s->metrics = R(unsigned, 0x42e68be4);
    s->ink = R(unsigned, 0x42e68664);
    TW(48) = 0;
    R(unsigned, 0x40095498) = target;
}
static OPTIONS void endPaint(const PaintState *s)
{
    R(unsigned, 0x40095498) = s->target;
    FACE(s->face);
    R(unsigned, 0x42e68be0) = s->layout;
    R(unsigned, 0x42e68be4) = s->metrics;
    RGB(s->ink);
}
static OPTIONS void menuKeys(unsigned id)
{
    if (id == 6)
        controls();
    if (id == 11)
        measureTools();
    if (id == 16)
        eventKeys();
    if (id == 17)
        triPanel();
}

/* Keep the original direction and easing. Draw only the visible rows,
   never the uninitialized gap or the unused part of a side panel. */
static OPTIONS void slideRect(const uint16_t *rect, unsigned progress, int up)
{
    unsigned x = rect[0], y = rect[1], w = rect[2], h = rect[3];
    if (!w || !h || x + w > 1022 || y + h > 600)
        return;
    unsigned rows = h * progress / 10000;
    unsigned shift = 2044 * (h - rows);
    unsigned origin = y * 2044 + 2 * x;
    unsigned src = LAYER + origin + (up ? 0 : shift);
    unsigned dst = FRONT + origin + (up ? shift : 0);
    /* Intermediate positions are transient. Publish the exact completed
       pixels to the scene used by partial repaints and screenshots. */
    while (rows--) {
        COPY_PIXELS(dst, src, w);
        if (progress == 10000)
            COPY_PIXELS(SCENE + origin, src, w);
        origin += 2044;
        dst += 2044;
        src += 2044;
    }
}
static OPTIONS void menuOpen(const uint16_t *descriptor, unsigned id)
{
    /* Seven distinct positions sampled from the original 71 steps.
       The old tail repeatedly copied the same height and flushed caches. */
    static const uint16_t progress[] = {2173, 3896, 5309, 6418, 7898, 9176, 10000};
    static const uint16_t sys[] = {390, 49, 342, SYSTEM_HEIGHT};
    static const uint16_t tools[] = {MX, MY, MW, MH};
    static const uint16_t banks[] = {BX, BY, BW, BH};
    static const uint16_t tri[] = {164, 49, 332, 502};
    static const uint16_t gen[] = {32, 358, 269, 126};
    const uint16_t *side = id == 6 ? sys : id == 11 ? tools : id == 16 ? banks :
                           id == 17 ? tri : id == 18 ? gen : 0;
    PaintState paint;
    startPaint(&paint, LAYER);
    menuKeys(id);
    if (id == 18)
        genKeys();
    endPaint(&paint);
    for (unsigned j = 0; j < sizeof progress / sizeof *progress; j++) {
        slideRect(descriptor + 3, progress[j], id > 12);
        if (side)
            slideRect(side, progress[j], id > 12);
        PROC(0x4003e6f4)();
    }
    PROC(0x4003ca88)();
}
