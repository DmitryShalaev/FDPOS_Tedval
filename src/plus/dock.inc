/* 1022 x 600 LCD. End coordinates are exclusive. Every box here is in
   screen pixels, including both independent views of the Zoom grid. */
#define EDGE __attribute__((noinline,section(".dock_edges")))
#define FIT __attribute__((noinline,section(".dock_fit")))
enum { GRID_L = 1, GRID_R = 950, GRID_T = 49, GRID_B = 550, CURSOR_END = 146 };
typedef struct { int16_t l,t,r,b; } Bounds;
typedef struct {
    int count, left, bottom, nextRight;
    unsigned times;
    Bounds occupied[24];
} Packing;
/* Foreground scratch, cleared on every layout. Neither a capture nor a
   module can overwrite this tail of the private 4 KiB runtime area. */
_Static_assert(sizeof(ModRuntime)+sizeof(Packing)<=4096, "readout scratch");
/* Each pane holds H, T, two Math boxes, two input markers and their
   joint. Four cursor flags replace both Math/CH groups when active. */
enum { NATIVE_LIMIT = 2*(2+2+2+1), DOCK_CAPACITY = sizeof(((Packing *)0)->occupied)/sizeof(Bounds) };
_Static_assert(NATIVE_LIMIT + sizeof(cards)/sizeof(*cards) <= DOCK_CAPACITY, "occupied rectangles");
_Static_assert(DOCK_CAPACITY <= 32, "time handle bit mask");
#define DOCK ((Packing *)(EXT_RUNTIME+4096-sizeof(Packing)))

static EDGE void reserve(int l, int t, int r, int b)
{
    DOCK->occupied[DOCK->count++] = (Bounds){l,t,r,b};
}

/* Native XY has a square plotting area inside the Y-T grid. It draws
   CH1 along the top and CH2 at the left of the square, irrespective
   of the Y-T enable bits (0x40024c4c). There is no cursor column. */
static FIT void dockXY(void)
{
    int top = S(uint16_t,6), h = S(uint16_t,10);
    int left = S(uint16_t,4) + S(uint16_t,8)/2 - h/2;
    int x = left+1+S(int,0x60);
    int y = clamp(top+h-1-S(int,0x120),top+8,top+h-8);
    DOCK->times = 1;
    reserve(x-7,top+1,x+8,top+20);
    reserve(left,y-7,left+19,y+8);
}

static EDGE void dockStart(void)
{
    DOCK->count = 0;
    DOCK->times = 0;
    DOCK->nextRight = GRID_T;
    DOCK->left = GRID_L;
    DOCK->bottom = GRID_B;
    if (TW(23)) return;
    unsigned math = R(uint8_t,0x4001d314);
    if (!S(uint8_t,0x29)) {
        int n = 0;
        if (math) {
            while (n < 36 && R(uint8_t,0x40052cb8+n)) ++n;
        } else {
            while (n < 24 && S(uint16_t,0x880+2*n)) ++n;
        }
        if (n) DOCK->bottom = 542-24*((n+5)/6);
    }
    if (S(uint8_t,0x652)) {
        dockXY();
        return;
    }
    /* Live Roll suspends the native cursor painter until STOP. */
    if (S(uint16_t,0x802) && (!S(uint8_t,0x28) || S(uint8_t,0x3c)))
        DOCK->left = CURSOR_END;
    int zoom = !!S(uint8_t,0x2aa);
    for (int view = zoom; view <= 2*zoom; ++view) {
        int h = S(uint16_t,10), split = h/3;
        int top = GRID_T + (view == 2 ? split+1 : 0);
        int bottom = GRID_T-1 + (view == 1 ? split : h);
        if (view != 1 && DOCK->left == CURSOR_END) {
            for (int j = 0; j < 8; j += 4) {
                if (S(uint8_t,0x802)) {
                    int x = S(int,0x808+j);
                    DOCK->times |= 1u << DOCK->count;
                    reserve(x-8,top,x+9,top+25);
                }
                if (S(uint8_t,0x803)) {
                    int v = S(int,0x810+j);
                    /* The native V flags clamp to the full screen, even
                       when their user coordinates belong to Zoom. */
                    int y = clamp(top+(view ? v*2/3 : v),GRID_T+7,GRID_T-1+h-8);
                    reserve(926,y-8,GRID_R,y+9);
                }
            }
        }
        if (S(uint8_t,0x580)) {
            /* The v0.2.7 time-handle painter's signed division helper. */
            unsigned d = view == 2 ? 0x578 : 0x570;
            int x = 475u + ((int (*)(volatile void *,volatile void *))0x40080a70u)(
                &S(int64_t,d),&S(int64_t,view == 2 ? 0x5a0 : 0x590));
            if (x < 8 || x > 942) {
                int l = x < 8 ? 1 : 930;
                reserve(l,top,l+19,top+15);
            } else {
                int r = view == 1 ? 6 : 7;
                DOCK->times |= 1u << DOCK->count;
                reserve(x-r,top,x+r+1,top+(view == 1 ? 16 : 19));
            }
        }
        if (S(uint8_t,0x274) && S(uint8_t,0x275)) {
            int v = h-S(int16_t,0x27e);
            int y = clamp(top-1+(view ? v*view/3 : v),top+7,bottom-8);
            int r = view == 1 ? 6 : 7;
            reserve(view == 1 ? 936 : 931,y-r,GRID_R,y+r+1);
        }
        if (DOCK->left == GRID_L) {
            int eyeEnd = 37;
            if (math) {
                /* The native label layout knows the actual scale width,
                   displaced eye icons and all five Math caption styles. */
                struct { int first,last,top,bottom,arrow; } label;
                ((void (*)(int,void *))0x40018805u)(view,&label);
                int v = R(int,0x4007a8fc);
                int y = clamp(view ? top-1+(v+2-GRID_T)*view/3 : v,top+7,bottom-8);
                reserve(GRID_L,y-7,20,y+8);
                reserve(GRID_L,label.top-1,label.last+2,label.bottom+2);
                if (label.arrow) eyeEnd = label.last+18;
            }
            for (int ch = 0; ch < 2; ++ch) {
                if (!S(uint8_t,0x3e + 196*ch)) continue;
                int y = ((int (*)(int,int))0x400546fdu)(ch,view);
                int hidden = R(uint8_t,0x40017254);
                int eye = hidden & (1u<<ch);
                int r = view == 1 ? 6 : 7;
                int end = eye ? eyeEnd + (ch && (hidden&1) ? 17 : 0) : view == 1 ? 15 : 20;
                reserve(GRID_L,y-r,end,y+r+1);
            }
        }
    }
}

/* At each possible row, the first free interval is found by stepping
   past intersecting rectangles. No pixel scan or framebuffer dependency.
   A fixed order resolves ties, independently of the preceding frame. */
enum { LEFT_EDGE, RIGHT_EDGE, FREE, SAVED };
static FIT int dockFit(Readout *box, int x0, int y0, int mode)
{
    int w = box->w, h = box->h, best = 32767;
    int first = mode == RIGHT_EDGE ? GRID_R-w-24 : DOCK->left;
    int last = (mode == LEFT_EDGE && w <= 250 ? CURSOR_END+250 : GRID_R)-w;
    const Bounds *end = DOCK->occupied+DOCK->count;
    int rows = mode == SAVED ? 2*DOCK->count+1 : DOCK->count;
    for (int row = -2; row < rows; ++row) {
        if (row >= 0 && mode != SAVED) {
            const Bounds *p = DOCK->occupied+row;
            if (!(DOCK->times & (1u<<row)) &&
                ((p->r == GRID_R && p->l >= 926) || (p->l == GRID_L && p->r < CURSOR_END)))
                continue;
        }
        int y = row == -2 ? y0 : row < 0 ? DOCK->bottom-h :
                row < DOCK->count ? DOCK->occupied[row].b :
                row == DOCK->count ? GRID_T : DOCK->occupied[row-DOCK->count-1].t-h;
        int cost = absval(y-y0);
        if (y < (mode == SAVED ? GRID_T : y0) || y+h > DOCK->bottom || cost >= best) continue;
        for (int pass = 0; pass <= (mode == SAVED); ++pass) {
            int x = clamp(x0,first,last);
            while (x >= first && x <= last) {
                int moved = 0;
                for (const Bounds *p = DOCK->occupied; p < end; ++p) {
                    if (x < p->r && x+w > p->l && y < p->b && y+h > p->t) {
                        /* Do not chase an H cursor along its axis. In the top
                           strip its lower edge is the only moving constraint. */
                        if (mode != SAVED && (DOCK->times & (1u<<(p-DOCK->occupied)))) {
                            x = last+1;
                            moved = 1;
                            break;
                        }
                        x = mode == LEFT_EDGE || pass ? p->r : p->l-w;
                        moved = 1;
                    }
                }
                if (moved) continue;
                int distance = cost+absval(x-x0);
                if (distance < best) {
                    best = distance;
                    box->x = x;
                    box->y = y;
                    if (!best) return 1;
                }
                break;
            }
        }
    }
    return best != 32767;
}

static FIT Readout *readout(int w, int h, unsigned id)
{
    int right = id != RF_CARD && id != RF_DETAIL && id != COMPARE_CARD;
    int x = right ? GRID_R-w : DOCK->left;
    int y = right ? DOCK->nextRight : GRID_T;
    Readout *b = cardBox(id);
    b->w = w;
    b->h = h;
    /* Stay on the graticule centreline even with the cursor column open.
       An H marker in this span moves the box down, never along the axis. */
    if (id == COMPARE_CARD) x = (GRID_L+GRID_R-w)/2;
    if (!dockFit(b,x,y,right) && !dockFit(b,DOCK->left,GRID_T,LEFT_EDGE))
        dockFit(b,GRID_R-w,GRID_T,FREE);
    if (right) DOCK->nextRight = b->y+h;
    cardMask |= 1u << id;
    reserve(b->x,b->y,b->x+w,b->y+h);
    fill(b->x,b->y,w,h,READOUT);
    return b;
}
