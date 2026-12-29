/* User-supplied SCM1 strings are printable ASCII. The stock font has
   spacing but no ink for 18 symbols. It also draws 0/O and 1/I alike.
   Keep the native font for normal text. Fill gaps in custom names only.
   The wider W, M, w, m and % have narrow forms for a 9-character label. */
enum { MOD_CENTER, MOD_LEFT, MOD_FILE };
static const uint8_t modInk[95][7] = {
    ['"'-32]  = {10,10,10,0,0,0,0},
    ['#'-32]  = {10,10,31,10,31,10,10},
    ['$'-32]  = {4,15,20,14,5,30,4},
    ['&'-32]  = {12,18,16,12,21,18,13},
    ['\''-32] = {4,4,8,0,0,0,0},
    [';'-32]  = {0,4,4,0,4,4,8},
    ['<'-32]  = {1,2,4,8,4,2,1},
    ['>'-32]  = {16,8,4,2,4,8,16},
    ['@'-32]  = {14,17,23,21,23,16,14},
    ['['-32]  = {14,8,8,8,8,8,14},
    ['\\'-32] = {16,8,8,4,2,2,1},
    [']'-32]  = {14,2,2,2,2,2,14},
    ['^'-32]  = {4,10,17,0,0,0,0},
    [96-32]   = {8,4,0,0,0,0,0},
    ['{'-32]  = {3,4,4,8,4,4,3},
    ['|'-32]  = {4,4,4,4,4,4,4},
    ['}'-32]  = {24,4,4,2,4,4,24},
    ['~'-32]  = {0,0,8,21,2,0,0},
    ['0'-32]  = {14,17,19,21,25,17,14},
    ['1'-32]  = {4,12,4,4,4,4,14},
    ['I'-32]  = {14,4,4,4,4,4,14},
    ['l'-32]  = {12,4,4,4,4,4,6},
    ['_'-32]  = {0,0,0,0,0,0,31},
    ['%'-32]  = {25,26,2,4,8,11,19},
    ['M'-32]  = {17,27,21,21,17,17,17},
    ['W'-32]  = {17,17,17,21,21,27,17},
    ['m'-32]  = {0,0,26,21,21,21,21},
    ['w'-32]  = {0,0,17,17,21,21,10}
};

static void drawModGlyph(int x, int y, unsigned col, unsigned c)
{
    /* Two-pixel upright strokes, like the stock 0 and I. */
    static const uint8_t edge[6] = {0,2,3,5,6,8};
    /* Match FONT14: capitals occupy rows 2..11, lowercase starts at 4. */
    static const uint8_t row[8] = {1,2,3,5,6,8,10,11};
    const uint8_t *dots = modInk[c-32];
    for (unsigned j = 0; j < 7; ++j) {
        unsigned b = dots[j];
        for (unsigned i = 0; i < 5; ) {
            if (!(b & (16u>>i))) { ++i; continue; }
            unsigned l = i++;
            while (i < 5 && (b & (16u>>i))) ++i;
            unsigned top = c == 'l' && j == 0 ? 0 : row[j];
            fill(x+edge[l],y+top+1,edge[i]-edge[l],row[j+1]-top,col);
        }
    }
}

/* At most 31 bytes, already checked by moduleName() or modText().
   'A' in FONT14 is eight pixels wide before inter-letter spacing. */
static __attribute__((noinline)) void modString(int x, int y, int w, int h,
                                                unsigned col, const char *s, int kind)
{
    unsigned extra = 0, wide = 0, n = 0;
    for (; n < 31 && s[n]; ++n) {
        unsigned c = (uint8_t)s[n];
        if (c < 32 || c > 126) return;
        if (c == 'W' || c == 'M' || c == 'w' || c == 'm' || c == '%')
            wide |= 1u << n;
        else if (c == '0' || c == '1' || c == 'I' || c == 'l' || c == '_') {
            if (kind == MOD_FILE) extra |= 1u << n;
        } else if (modInk[c-32][0] || c == ';' || c == '~')
            extra |= 1u << n;
    }
    if (!extra && (!wide || 11*n <= (unsigned)w)) {
        if (kind == MOD_LEFT) {
            FACE(FONT14);
            GAP(1);
            at(x,y,col,s);
        } else
            mid(x,y,w,h,col,s,0);
        return;
    }
    FACE(FONT14);
    unsigned gap = kind == MOD_FILE && 12*n <= (unsigned)w ? 2 : 1;
    GAP(gap);
    char text[32] = {0};
    for (unsigned i = 0; i < n; ++i)
        text[i] = extra & (1u << i) ? 'A' : s[i];
    int total = width(text);
    if (total > w) {
        extra |= wide;
        for (unsigned i = 0; i < n; ++i)
            if (wide & (1u << i)) text[i] = 'A';
        total = width(text);
    }
    if (total > w) return;
    if (kind != MOD_LEFT) {
        x += (w-total)/2;
        y += (h-14)/2;
    }
    unsigned first = 0;
    for (unsigned i = 0; i < n; ++i) {
        if (!(extra & (1u << i))) continue;
        if (first < i) {
            text[i] = 0;
            at(x,y,col,text+first);
            x += width(text+first)+gap;
        }
        drawModGlyph(x,y,col,(uint8_t)s[i]);
        x += 8+gap;
        first = i+1;
    }
    if (first < n) at(x,y,col,text+first);
}
