/* Native, on-card FNIRSI gallery. All FatFs objects are private to a
   call. The BMP work buffer is also available for validating a WAV
   before any display, acquisition or backup state changes. */
#include <stdint.h>

typedef unsigned U;
typedef uint8_t B;
typedef uint16_t H;
typedef struct { uint64_t word[74]; } File; /* FIL in the installed FatFs */
#define CODE(name) __attribute__((section("." #name), noinline))
#define SYS ((B *)0x40544e68u)
#define BYTE(o) (SYS[(o)])
#define HALF(o) (*(H *)(SYS+(o)))
#define WORD(o) (*(U *)(SYS+(o)))
#define CALL(addr) ((void (*)(void))(addr))()
#define PATH ((char *)(SYS+0x88c0))
#define STAGE ((B *)0x41d3e3a8u)
#define SERIAL (SYS+0x360404)
#define TILE (SYS+0x109684)
#define COUNT HALF(0xfa0)
#define ID ((H *)(SYS+0xfa6))
#define FILM(i) ((H *)(0x42ac7cf4u + (i)*0x62250u))
#define FB ((const H *)0x41fb8fe8u)
#define CAPTURED ((U *)0x40076f34u)
enum { NOT_FOUND = 4, NO_PATH = 5, EXISTS = 8, CREATE_NEW = 7, MAX_ID = 10000,
       TILE_W = 203, TILE_H = 138, TILE_SIZE = 4 + TILE_W*TILE_H*2,
       DISPLAY_W = 1022, DISPLAY_H = 600, PIXELS = DISPLAY_W*DISPLAY_H*2,
       BITMAP = 1300000, OFFSET = 57000, SERIAL_MAX = 500000 };

extern U crc(const void *data, U n);
extern B galleryPartial;
extern B galleryOwner; /* zero until an index has been completely loaded */
static U (*const openFile)(File *, const char *, U) = (void *)0x40059b8c;
static U (*const closeFile)(File *) = (void *)0x4005a694;
static U (*const seekFile)(File *, uint64_t) = (void *)0x4005a6cc;
static void (*const copy)(void *, const void *, U) = (void *)0x40035724;
static void (*const fill)(void *, U, U) = (void *)0x400356e4;
static U fileSize(const File *f)
{
    /* obj.objsize is FSIZE_t (64 bit) at +16. */
    return f->word[2] >> 32 ? ~0u : (U)f->word[2];
}
static CODE(gal_io) U transfer(File *f, void *p, U bytes, U write)
{
    U n = 0;
    U (*io)(File *, void *, U, U *) = (void *)(write ? 0x4005a1d4u : 0x40059f7cu);
    return !io(f, p, bytes, &n) && n == bytes;
}

static const char *table(U wave)
{
    return (const char *)(wave ? 0x4008e2d0u : 0x4008db60u);
}

CODE(gal_names) char *galleryPath(U id, U wave)
{
    const char *s = table(wave);
    char *d = PATH;
    U len = wave ? 10 : 13;
    copy(d, s, len);
    char *p = d += len;
    id &= 65535;
    U div = 10000;
    while (div > 1 && div > id)
        div /= 10;
    do {
        *d++ = '0' + id/div;
        id %= div;
        div /= 10;
    } while (div);
    copy(d, wave ? ".wav" : ".bmp", 5);
    return p;
}

static U capacity(U wave)
{
    return HALF(0x754+2*wave);
}

/* Entries after 'count' in legacy files can be stale. Clear them,
   require a spare terminator and reject duplicate and out-of-range IDs. */
static CODE(gal_names) U validIds(U cap)
{
    B *used = SYS+0x8924;
    if (cap < 2 || cap > MAX_ID || COUNT >= cap) return 0;
    fill(used, 0, cap);
    for (U i=0; i<COUNT; i++) {
        U id = ID[i];
        if (!id || id >= cap || used[id]) return 0;
        used[id] = 1;
    }
    fill(ID+COUNT, 0, 2*(cap-COUNT));
    return 1;
}

/* Return true only if the entire list has reached f_close. Write one
   contiguous record. Never recreate the index after a failed open. */
static CODE(gal_table) U putTable(U wave, U create)
{
    U cap = capacity(wave);
    File f;
    if (galleryOwner != 1+wave || !validIds(cap)) return 0;
    const char *path = table(wave);
    U bytes = (cap+1)*2;
    if (openFile(&f, path, create ? CREATE_NEW : 3)) return 0;
    *(H *)STAGE = COUNT;
    copy(STAGE+2, ID, bytes-2);
    U ok = (create || fileSize(&f) == bytes) && transfer(&f, STAGE, bytes, 1);
    U closed = closeFile(&f);
    if (!ok || closed) return 0;
    if (create) {
        U (*chmod)(const char *, U, U) = (void *)0x4005b130;
        chmod(path, 6, 6);  /* Match the original system and hidden flags. */
    }
    return 1;
}

static CODE(gal_table) void invalidate(void)
{
    galleryOwner = 0;
    COUNT = ID[0] = HALF(0xfa2) = HALF(0xfa4) = HALF(0xf9e) = HALF(0xf9c) = 0;
}

CODE(gal_table) U galleryLoad(U wave)
{
    File f;
    U cap = capacity(wave);
    galleryOwner = 0;
    if (cap < 2 || cap > MAX_ID) goto failed;
    U bytes = 2+2*cap, status = openFile(&f, table(wave), 1);
    if (status == NOT_FOUND || status == NO_PATH) {
        if (status == NO_PATH) {
            U (*mkdir)(const char *) = (void *)0x4005aed4;
            status = mkdir((const char *)(wave ? 0x4008ffb4u : 0x4008f82cu));
            if (status && status != EXISTS) goto failed;
        }
        COUNT = 0;
        galleryOwner = 1+wave;
        if (!putTable(wave, 1)) goto failed;
    } else {
        if (status) goto failed;
        U ok = fileSize(&f) == bytes && transfer(&f, STAGE, bytes, 0);
        if (closeFile(&f) || !ok) goto failed;
        COUNT = *(H *)STAGE;
        copy(ID, STAGE+2, bytes-2);
        if (!validIds(cap)) goto failed;
        galleryOwner = 1+wave;
    }
    HALF(0xf9a) = 15;  /* the page walker is hard-wired for 5 x 3 tiles */
    HALF(0xfa2) = (COUNT + 14)/15;
    return 1;
failed:
    invalidate();
    return 0;
}

CODE(gal_publish) U gallerySave(U wave)
{
    if (putTable(wave, 0)) return 1;
    invalidate();
    return 0;
}

CODE(gal_free) U galleryReserve(U wave)
{
    File f;
    U cap = capacity(wave);
    HALF(0xf9c) = 0;
    if (galleryOwner != 1+wave || !validIds(cap) || COUNT+1u >= cap) return 0;
    for (U id=1; id<cap; id++) {
        if (BYTE(0x8924+id)) continue;
        galleryPath(id, wave);
        U r = openFile(&f, PATH, 1);
        if (r == NOT_FOUND) {
            HALF(0xf9c) = id;
            return 1;
        }
        /* An orphan after a failed save or an externally copied file
           is occupied. No conclusion can be drawn from other errors. */
        if (r || closeFile(&f)) break;
    }
    return 0;
}

CODE(gal_delete) void galleryRemove(U wave, U marked)
{
    File f;
    U (*unlink)(const char *) = (void *)0x4005ad8c;
    void (*drop)(U) = (void *)0x40034a0c;
    if (galleryOwner != 1+wave || !validIds(capacity(wave))) return;
    U before = COUNT;
    for (U i=before; i; ) {
        --i;
        if (marked && !BYTE(0x5dc6+i)) continue;
        U id = ID[i];
        galleryPath(id, wave);
        U status = marked ? unlink(PATH) : openFile(&f, PATH, 1);
        if (!marked && !status) {
            if (closeFile(&f)) break;
            continue;
        }
        if (status && status != NOT_FOUND) break;
        drop(id);
    }
    if (marked) {
        CALL(0x40035320);
        BYTE(0xf90) = 0;
    }
    if (COUNT != before) {
        gallerySave(wave);
        galleryLoad(wave);
    }
    CALL(0x40035248);
}

static CODE(gal_io) U selected(U wave)
{
    U i = HALF(0xfa4);
    if (i >= COUNT || COUNT >= capacity(wave) || COUNT >= MAX_ID ||
        !ID[i] || ID[i] >= capacity(wave) || galleryOwner != 1+wave) return 0;
    galleryPath(ID[i], wave);
    return 1;
}

static U be16(const B *p)
{
    return (U)p[0]*256+p[1];
}
static U be32(const B *p)
{
    return be16(p)*65536+be16(p+2);
}
static U le32(const B *p)
{
    return __builtin_bswap32(be32(p));
}
static void put16(B *p, U v)
{
    p[0] = v >> 8;
    p[1] = v;
}
static void put32(B *p, U v)
{
    put16(p, v >> 16);
    put16(p+2, v);
}
static CODE(gal_io) void blank(void)
{
    *(U *)TILE = TILE_W | TILE_H<<16;
    fill(TILE+4, 0, TILE_SIZE-4);
}

CODE(gal_bmp) U galleryBitmap(U full)
{
    File f;
    B h[70];
    void *dst = (void *)0x42468a58;
    U ok = 0;
    if ((!full || selected(0)) && !openFile(&f, PATH, 1)) {
        /* Only the instrument's bottom-up RGB565 container is valid.
           Old releases used a different biSizeImage. Use bfOffBits,
           masks and file size instead of trusting this field. */
        ok = fileSize(&f) == BITMAP && transfer(&f, h, sizeof h, 0) &&
             be16(h) == 0x424d && le32(h+2) == BITMAP && le32(h+10) == OFFSET &&
             le32(h+14) == 40 && le32(h+18) == DISPLAY_W && le32(h+22) == DISPLAY_H &&
             le32(h+26) == 0x00100001 && le32(h+30) == 3 && le32(h+54) == 0xf800 &&
             le32(h+58) == 0x7e0 && le32(h+62) == 0x1f;
        if (ok) {
            if (full)
                ok = !seekFile(&f, OFFSET) && transfer(&f, dst, PIXELS, 0);
            else
                ok = transfer(&f, TILE, TILE_SIZE, 0) && *(U *)TILE == (TILE_W | TILE_H<<16);
        }
        if (closeFile(&f)) ok = 0;
    }
    if (!ok) {
        if (full) fill(dst, 0, PIXELS);
        else blank();
    }
    return ok;
}

/* Partition the entire graticule into disjoint integer rectangles.
   At most 6*5 pixels: the blue sum cannot carry into red. */
CODE(gal_preview) void galleryPreview(void)
{
    U w = HALF(8), h = HALF(10), left = HALF(4), top = HALF(6);
    if (w < TILE_W || h < TILE_H || left+w > DISPLAY_W || top+h > DISPLAY_H) {
        blank();
        return;
    }
    *(U *)TILE = TILE_W | TILE_H<<16;
    H *dst = (H *)(TILE+4);
    U y0 = 0;
    for (U j=1; j<=TILE_H; j++) {
        U y1 = j*h/TILE_H, x0 = 0;
        for (U i=1; i<=TILE_W; i++) {
            U x1 = i*w/TILE_W, rb = 0, g = 0;
            for (U y=y0; y<y1; y++) {
                const H *p = FB+(top+y)*DISPLAY_W+left;
                for (U x=x0; x<x1; x++) {
                    U v = p[x];
                    rb += v & 0xf81f;
                    g += v & 0x7e0;
                }
            }
            U n = (x1-x0)*(y1-y0), round = n/2;
            *dst++ = ((((rb>>11)+round)/n)<<11) | ((((g>>5)+round)/n)<<5) |
                     (((rb & 2047)+round)/n);
            x0 = x1;
        }
        y0 = y1;
    }
}

/* Legacy big-endian scalar sequence at 0x400448b4. The high two bits
   encode log2(width). The old format duplicates X midpoint, skips Y
   midpoint and does not include the length of the measurement list. */
#define B_(n) (n)
#define H_(n) (0x4000 | (n))
#define W_(n) (0x8000 | (n))
#define Q_(n) (0xc000 | (n))
enum { BANKS = 0xffff, DSW1 = 0x44535731u, SETTINGS = 781, MAX_BANKS = 50,
       PREFIX_MAX = 50+SETTINGS+12*MAX_BANKS+96+TILE_SIZE };
enum { OPEN, SAVE, PREVIEW };
static const H layout[] = {
    H_(0x004), H_(0x006), H_(0x008), H_(0x00a), H_(0x00c), H_(0x00c), H_(0x010), H_(0x012),
    H_(0x014), H_(0x016), H_(0x018), H_(0x01a), H_(0x01c), H_(0x01e), H_(0x020), H_(0x022),
    H_(0x024), H_(0x026), B_(0x028), B_(0x02a), H_(0x02c), Q_(0x030), B_(0x039), B_(0x03c),
    B_(0x03d), B_(0x03e), B_(0x03f), B_(0x040), B_(0x041), B_(0x042), H_(0x044), B_(0x046),
    Q_(0x050), Q_(0x058), W_(0x060), W_(0x064), Q_(0x0d8), W_(0x0e0), W_(0x0e4), W_(0x0e8),
    H_(0x0ec), H_(0x0ee), H_(0x0f0), H_(0x0f2), H_(0x0f4), H_(0x0f6), B_(0x100), B_(0x102),
    B_(0x103), B_(0x104), B_(0x105), B_(0x106), H_(0x108), B_(0x10a), Q_(0x110), Q_(0x118),
    W_(0x120), W_(0x124), Q_(0x198), W_(0x1a0), W_(0x1a4), W_(0x1a8), B_(0x1b0), B_(0x1b1),
    B_(0x1b2), B_(0x1b8), B_(0x1b9), B_(0x1ba), W_(0x1bc), W_(0x1c0), W_(0x264), W_(0x268),
    W_(0x26c), W_(0x270), B_(0x274), B_(0x275), H_(0x276), B_(0x278), B_(0x279), B_(0x27a),
    B_(0x27b), B_(0x27c), H_(0x27e), H_(0x280), H_(0x282), W_(0x288), W_(0x28c), W_(0x290),
    H_(0x29c), W_(0x2a0), B_(0x2a4), B_(0x2a5), B_(0x2a6), B_(0x2a9), B_(0x2aa), H_(0x2ac),
    W_(0x2b0), W_(0x2b4), W_(0x2b8), W_(0x2bc), W_(0x2c0), W_(0x520), W_(0x524), Q_(0x530),
    Q_(0x538), Q_(0x528), W_(0x540), H_(0x544), H_(0x546), H_(0x548), H_(0x54a), H_(0x54c),
    W_(0x554), W_(0x558), W_(0x55c), W_(0x560), W_(0x564), W_(0x568), W_(0x56c), Q_(0x570),
    Q_(0x578), B_(0x581), B_(0x588), Q_(0x590), B_(0x598), Q_(0x5a0), H_(0x550), B_(0x54f),
    H_(0x5d0), Q_(0x5a8), B_(0x5b0), Q_(0x5b8), B_(0x5c0), Q_(0x5c8), W_(0x5d4), W_(0x5d8),
    Q_(0x5e0), W_(0x5e8), W_(0x5ec), H_(0x5f4), W_(0x5f8), W_(0x5fc), W_(0x600), W_(0x604),
    W_(0x608), W_(0x60c), W_(0x610), W_(0x614), W_(0x618), W_(0x61c), W_(0x620), W_(0x624),
    B_(0x628), W_(0x634), W_(0x63c), H_(0x640), H_(0x642), H_(0x644), B_(0x652), B_(0x653),
    B_(0x654), B_(0x655), B_(0x660), B_(0x284), B_(0x664), B_(0x666), B_(0x667), B_(0x668),
    B_(0x669), B_(0x66a), B_(0x671), B_(0x672), B_(0x673), W_(0x710), W_(0x714), W_(0x71c),
    W_(0x720), W_(0x728), W_(0x72c), W_(0x724), W_(0x730), W_(0x738), W_(0x73c), W_(0x740),
    W_(0x744), W_(0x748), W_(0x74c), H_(0x750), H_(0x752), H_(0x754), H_(0x756), H_(0x758),
    BANKS,
    B_(0x800), B_(0x801), B_(0x802), B_(0x803), B_(0x804), W_(0x808), W_(0x80c), W_(0x810),
    W_(0x814), Q_(0x9a8), Q_(0x9b0), Q_(0x9b8), Q_(0x9c0), Q_(0x9c8), Q_(0x9d0), Q_(0x9d8),
    Q_(0x9e0), Q_(0x9e8), Q_(0x9f0), Q_(0x9f8), Q_(0xa00), Q_(0xa08), Q_(0xa10), Q_(0xa18),
    Q_(0xa20), Q_(0xa28), Q_(0xa30), Q_(0xa38), Q_(0xa40), Q_(0xa48), Q_(0xa50), Q_(0xa58),
    Q_(0xa60),
};

/* A running Roll owns only the prefix committed by 0x4003bf98.
   The rest of the buffer can still belong to an older sweep. */
static CODE(gal_roll) U recordWords(void)
{
    U n = WORD(0x2b0);
    if (BYTE(0x28) && !BYTE(0x665) && WORD(0x6fc)<n)
        return WORD(0x6fc);
    return n;
}

static void settings(B *file, U write)
{
    B *p = file+50;
    U k = write ? 1 : be16(file+420);
    U m = write ? BYTE(0x8e4) : (be32(file+4)-SETTINGS-12*k)/2;
    for (U j=0; j<sizeof layout/sizeof *layout; j++) {
        U spec = layout[j];
        if (spec == BANKS) {
            /* Older readers have samples for only one bank. Give them
               exactly one descriptor. DSW1 appends any additional banks
               in physical order and restores their table on open. */
            if (write) {
                U n = recordWords();
                put32(file+288, n);
                put16(file+417, 1);
                put16(file+420, 1);
                put16(file+472, 1);
                put32(file+304, n);
                put32(p, 0);
                put32(p+4, n/2);
                put32(p+8, n);
            }
            p += 12*k;
            continue;
        }
        U off = spec & 0x3fff;
        for (U i=1u<<(spec>>14); i; --i) {
            if (write) *p = SYS[off+i-1];
            /* Capacity belongs to the mounted system, not to the file. */
            else if (off < 0x754 || off > 0x758) SYS[off+i-1] = *p;
            ++p;
        }
    }
    for (U j=0; j<m; j++,p+=2) {
        if (write) put16(p, HALF(0x880+2*j));
        else HALF(0x880+2*j) = be16(p);
    }
    if (!write) {
        fill(SYS+0x880+2*m, 0, 96-2*m);
        BYTE(0x8e4) = m;
    }
}

static U format(B *p, U length, U mode)
{
    /* Inspect sizes before computing pointers or reading a variable
       field. The bound also prevents additions wrapping through zero. */
    if (length < 50+SETTINGS+TILE_SIZE || length > SERIAL_MAX ||
        be32(p) != 50 || be32(p+24) != length) return 0;
    U size = be32(p+4), k = be16(p+420), m2 = size-SETTINGS-12*k;
    if (!k || k > MAX_BANKS || m2 > 96 || (m2 & 1) ||
        be32(p+8) != size+50 || be32(p+12) != TILE_SIZE ||
        be32(p+16) != size+50+TILE_SIZE || size+50+TILE_SIZE > length) return 0;
    U v1 = be32(p+28)==DSW1 || be32(p+40)==~(U)DSW1;
    U banks = v1 ? p[35] : 1, n = be32(p+288), inputs = p[101]+p[166];
    if (p[101] > 1 || p[166] > 1 || !inputs ||
        !banks || banks > MAX_BANKS || !n || n > 201000/banks ||
        n*2*inputs*banks != be32(p+20) || n*2*inputs*banks + size+50+TILE_SIZE != length ||
        be16(p+50+size) != TILE_W || be16(p+52+size) != TILE_H) return 0;
    /* In legacy files k could describe unrecorded banks. Do not feed
       those stale offsets to the display, measurement or GEN paths. */
    if (be16(p+50)+be16(p+54)>DISPLAY_W || be16(p+52)+be16(p+56)>DISPLAY_H ||
        !be16(p+54) || !be16(p+56) || !be16(p+74) || !be16(p+78) ||
        p[103]>2 || p[168]>2 || p[104]>19 || p[169]>19 ||
        p[254]>2 || p[255]>1 || p[256]>1 || p[399]>42 ||
        be32(p+292)>201000 || !be32(p+358) || !be32(p+354) ||
        !(be32(p+316)|be32(p+320)) || !(be32(p+324)|be32(p+328)) ||
        p[618+12*k] > m2/2) return 0;
    for (U j=0; j<2; j++) {
        const B *q = p + j*65;
        if (q[101] && (be32(q+109) || !be32(q+113) || be32(q+117) || !be32(q+121))) return 0;
    }
    if (v1) {
        if (be32(p+28)!=DSW1 || be32(p+40)!=~(U)DSW1 || p[34]!=m2/2 ||
            be16(p+32)>=DISPLAY_H || k!=1 || p[44]<banks || p[44]>MAX_BANKS ||
            p[45]>1 || (p[45] && (!p[86] || banks!=1))) return 0;
        /* Independent CRCs: the gallery reads only settings and tile.
           The prefix also protects the expected data checksum
           against accidental changes. Full open always checks both. */
        U split = 50+size+TILE_SIZE;
        if (mode == SAVE) put32(p+36, crc(p+split, length-split));
        U stored = be32(p+46);
        put32(p+46, 0);
        U sum = crc(p, split);
        put32(p+46, mode==SAVE ? sum : stored);
        if (mode!=SAVE && stored!=sum) return 0;
        if (mode==OPEN && crc(p+split, length-split)!=be32(p+36)) return 0;
    }
    return banks;
}

/* Data follows an odd-length header. Use byte accesses even with
   alignment checking enabled. The inner loops need no function calls. */
static CODE(gal_words) void samples(B *file, H *ram, U count, U write)
{
    if (write) {
        for (U i=0; i<count; i++) put16(file+2*i, ram[i]);
    } else {
        for (U i=0; i<count; i++) ram[i] = be16(file+2*i);
    }
}

static void payload(B *p, U banks, U write)
{
    U n = be32(p+288);
    samples(p+be32(p+8), (H *)TILE, TILE_SIZE/2, write);
    B *data = p+be32(p+16);
    for (U i=0; i<banks; i++) {
        for (U ch=0; ch<2; ch++) {
            if (!BYTE(ch ? 0x102 : 0x3e)) continue;
            samples(data, FILM(ch)+i*n, n, write);
            data += 2*n;
        }
    }
    for (U i=0; i<7; i++)
        WORD(0x75c+4*(i==6 ? 6 : (i>>1)+(i&1)*3)) = be32(p+4*i);
    if (!write) {
        galleryPartial = be32(p+28)==DSW1 && p[45];
        if (be32(p+28)==DSW1) HALF(14) = be16(p+32);
        HALF(0x550) = HALF(0x5d0) = HALF(0x5f4) = banks;
        WORD(0x2c0) = n*banks;
        if (BYTE(0x28)) WORD(0x6fc) = n;
        for (U ch=0; ch<2; ++ch) {
            CAPTURED[2*ch] = BYTE(ch ? 0x102 : 0x3e) ? WORD(0x58+192*ch) : 0;
            CAPTURED[2*ch+1] = WORD(0x64+192*ch);
        }
        for (U i=0; i<banks; i++) {
            WORD(0x2c4+4*i) = n*i;
            WORD(0x38c+4*i) = n*i+n/2;
            WORD(0x454+4*i) = n;
        }
    }
}

static CODE(gal_size) U waveSize(U *available)
{
    U n = recordWords(), inputs = BYTE(0x3e)+BYTE(0x102);
    U m = BYTE(0x8e4), banks = HALF(0x550);
    if (!n || n>201000 || m>48 || !inputs || inputs>2 || !banks || banks>MAX_BANKS)
        return 0;
    /* Never serialize an uninitialized Normal history slot. */
    if (BYTE(0x27a)==2 || BYTE(0x28)) banks = 1;
    U fixed = 50+SETTINGS+12+2*m+TILE_SIZE, stride = n*2*inputs;
    *available = banks;
    U i = 0;
    while (i<banks && n*(i+1)<=201000 && fixed+stride<=SERIAL_MAX &&
           WORD(0x2c4+4*i)==i*n && WORD(0x454+4*i)==WORD(0x2b0)) {
        fixed += stride;
        ++i;
    }
    return i ? fixed : 0;
}

CODE(gal_needed) U gallerySpace(void)
{
    U available;
    U (*freeBytes)(void) = (void *)0x40049be4;
    return freeBytes() >= waveSize(&available);
}

U galleryEncode(void)
{
    U available, length = waveSize(&available);
    WORD(0x774) = 0;
    if (!length) return 0;
    U n = recordWords(), m = BYTE(0x8e4), size = SETTINGS+12+2*m;
    U bytes = length-(50+size+TILE_SIZE);
    U banks = bytes/(2*n*(BYTE(0x3e)+BYTE(0x102)));
    B *p = SERIAL;
    put32(p, 50);
    put32(p+4, size);
    put32(p+8, 50+size);
    put32(p+12, TILE_SIZE);
    put32(p+16, 50+size+TILE_SIZE);
    put32(p+20, bytes);
    put32(p+24, length);
    put32(p+28, DSW1);
    put16(p+32, HALF(14));
    p[34] = m;
    p[35] = banks;
    put32(p+36, 0);
    put32(p+40, ~(U)DSW1);
    p[44] = available;
    p[45] = BYTE(0x665) ? galleryPartial : n != WORD(0x2b0);
    put32(p+46, 0);
    settings(p, 1);
    if (p[45]) {
        p[630] = 0;  /* No completed measurements on a partial sweep. */
        fill(p+651, 0, 24*8);
    }
    payload(p, banks, 1);
    if (format(p, length, SAVE)) return length;
    WORD(0x774) = 0;
    return 0;
}

CODE(gal_save) U galleryWrite(const char *path)
{
    File f;
    U n = WORD(0x774);
    if (!n || n>SERIAL_MAX || openFile(&f, path, CREATE_NEW)) return 0;
    U ok = transfer(&f, SERIAL, n, 1);
    return !closeFile(&f) && ok;
}

U galleryDecode(void)
{
    B *p = SERIAL;
    U banks = format(p, be32(p+24), OPEN);
    if (!banks) return 0;
    settings(p, 0);
    payload(p, banks, 0);
    return banks;
}

/* 0x4003f0c0 saves SYS and the front-end structures, but not the
   two Q6 arrays or the R41 USB conversion cache. The caller has stopped
   acquisition before entering the viewer. Keep this copy separate from
   a PC sweep and the three pinned event pages. */
#define FROZEN ((B *)0x43f01000u)
enum { FRAME_SIZE = 201000*4 };
_Static_assert(0x43f01000u + FRAME_SIZE+0x1000 < 0x44000000u, "gallery DDR");
static CODE(gal_freeze) void preserve(U restore)
{
    static const struct { U address, bytes; } ranges[] = {
        {0x40544e68u+4, 0x5f0-4},
        {0x40544e68u+0x868, 0xbb0-0x868},
        {0x40076f34u, 16},
        {0x42ac7cf4u, FRAME_SIZE},
    };
    B *p = FROZEN;
    for (U i=0; i<sizeof ranges/sizeof *ranges; i++) {
        B *a = (B *)ranges[i].address;
        U n = ranges[i].bytes;
        copy(restore ? a : p, restore ? p : a, n);
        p += n;
    }
}

CODE(gal_freeze) void galleryReturn(void)
{
    CALL(0x4003f0e0);
    preserve(1);
}

U galleryWave(U full)
{
    File f;
    B *p = STAGE;
    if ((!full || selected(1)) && !openFile(&f, PATH, 1)) {
        U length = fileSize(&f);
        U need = !full && length>PREFIX_MAX ? PREFIX_MAX : length;
        U ok = length <= SERIAL_MAX && transfer(&f, p, need, 0);
        if (!closeFile(&f) && ok) {
            U banks = format(p, length, full ? OPEN : PREVIEW);
            if (banks) {
                if (full) {
                    if (BYTE(0x665)) galleryReturn();
                    preserve(0);
                    CALL(0x4003f0c0);
                    settings(p, 0);
                    payload(p, banks, 0);
                    BYTE(0x665) = BYTE(0x3c) = 1;
                } else {
                    samples(p+be32(p+8), (H *)TILE, TILE_SIZE/2, 0);
                }
                return banks;
            }
        }
    }
    if (!full) blank();
    return 0;
}

/* Save / load callbacks share the native message window. The progress
   window, if visible, must be dismissed before backing up a new one. */
CODE(gal_alert) void galleryAlert(U read)
{
    void (*dialog)(U, U, const char *, U) = (void *)0x40034134;
    void (*delay)(U) = (void *)0x40042cf0;
    U ru = BYTE(0x7ac) == 3;
    const char *why = read ? (ru ? "Ошибка чтения WAV" : "Cannot open WAV") :
                             (ru ? "Ошибка записи на SD" : "Cannot save to SD");
    dialog(510, 300, why, 1);
    delay(850);
}

CODE(gal_alert) void galleryOpen(void)
{
    if (!galleryWave(1)) {
        galleryAlert(1);
        CALL(0x40034284);
    }
}
