/* On-demand file selector for the Measure menu. Opening the list walks
   the root directory only. A single tap reads one (and only one) .MOD
   into a staging buffer. It cannot change the active measurement. */
enum { FILES_PER_PAGE = 6, FILE_NAME = sizeof MOD->filename,
       LIST_X = 20, LIST_Y = 119, LIST_W = 311, LIST_H = 46, LIST_DY = 53,
       INFO_X = 357, INFO_W = 383, ACTION_Y = 450, ACTION_H = 48,
       BACK_X = 602, BACK_Y = 59, BACK_W = 140 };
_Static_assert(FILE_NAME == 32, "displayed module filename");
typedef struct {
    unsigned open, start, count, more, readError, skipped, selected, status;
    char files[FILES_PER_PAGE][FILE_NAME];
    ModFile staged;
} ModuleCatalog;
static ModuleCatalog catalog;
static unsigned char catalogDrag;

static void closeCatalog(void)
{
    catalogDrag = 0;
    __builtin_memset(&catalog, 0, sizeof catalog);
}

/* Only display unambiguous single-file choices. FF_LFN_BUF is 255 on
   this image. Read the actual name at FILINFO+26, not the 8.3 alias.
   Preserve case for opening. Keep paths and control codes out of labels. */
static int moduleName(const uint8_t *name)
{
    unsigned n = 0;
    while (n < 256 && name[n]) ++n;
    if (n < 5 || n == 256 || name[n-4] != '.' ||
        (name[n-3]|32) != 'm' || (name[n-2]|32) != 'o' || (name[n-1]|32) != 'd')
        return 0;
    if (n >= FILE_NAME || name[0] == '.' || name[0] == ' ') return -1;
    for (unsigned i = 0; i < n; i++) {
        unsigned c = name[i];
        if (c < 32 || c >= 127 || c == '/' || c == '\\' || c == ':') return -1;
    }
    return n;
}

static AUX void listModules(unsigned start)
{
    /* Stock FatFs directory API, as used by the application's SD scanner.
       No directory handle remains live during a repaint, capture or USB. */
    unsigned (*open)(void *, const char *) = (void *)0x4005aa2c;
    unsigned (*next)(void *, void *) = (void *)0x4005ab48;
    unsigned (*close)(void *) = (void *)0x4005ab20;
    uint64_t dir[128], record[36];
    uint8_t *info = (uint8_t *)record;
    closeCatalog();
    catalog.open = 1;
    catalog.start = start;
    if (open(dir, "0:/")) {
        catalog.readError = 1;
        return;
    }
    unsigned found = 0;
    for (unsigned j = 0; ; ++j) {
        /* Bound a damaged FAT chain. Very large unrelated folders do
           not cost anything because the lookup never descends into them. */
        if (j == 4096 || next(dir, record)) {
            catalog.readError = j == 4096 ? 2 : 1;
            break;
        }
        if (!info[26]) break;
        if (info[12] & 0x1e) continue; /* hidden, system, label, directory */
        int n = moduleName(info+26);
        if (n < 0) catalog.skipped = 1;
        if (n <= 0 || found++ < start) continue;
        if (catalog.count == FILES_PER_PAGE) {
            catalog.more = 1;
            break;
        }
        __builtin_memcpy(catalog.files[catalog.count++], info+26, n+1);
    }
    if (close(dir)) catalog.readError = 1;
    if (catalog.readError) catalog.count = catalog.more = 0;
}

static AUX void selectModule(unsigned slot)
{
    char path[FILE_NAME+1] = {'/'};
    __builtin_memcpy(path+1, catalog.files[slot], FILE_NAME);
    catalog.selected = slot+1;
    ModFile *next = &catalog.staged;
    __builtin_memset(next, 0, sizeof *next);
    catalog.status = readModule(path, next);
    if (catalog.status != MOD_READY)
        __builtin_memset(next, 0, sizeof *next);
}

static int moduleChangesWatch(const ModFile *f)
{
    /* No watch in a module leaves the user's independent ACQ alone.
       Matching settings retain an armed stop and the held minimum. */
    return f->watch && (EVENTS->mode != f->watch || EVENTS->limit != f->threshold_ns);
}

static AUX void activateModule(int enable)
{
    const ModFile *f = &catalog.staged;
    if (enable && (!catalog.selected || catalog.status != MOD_READY || checkModule(f) != MOD_READY))
        return;
    /* Publish the old, complete DME1 to any intervening USB interrupt.
       The committed programme and its readings change together. */
    modSnapshot(&MOD->prior);
    __asm__ volatile ("dmb sy" ::: "memory");
    MOD->switching = 1;
    __asm__ volatile ("dmb sy" ::: "memory");
    if (enable) {
        MOD->file = *f;
        MOD->status = MOD_READY;
        __builtin_memcpy(MOD->filename, catalog.files[catalog.selected-1], FILE_NAME);
        if (moduleChangesWatch(f))
            eventReset(f->watch, f->threshold_ns);
    } else {
        MOD->status = MOD_ABSENT;
        __builtin_memset(&MOD->file, 0, sizeof MOD->file);
        MOD->filename[0] = 0;
    }
    configureModule();
    clearModule();
    __asm__ volatile ("dmb sy" ::: "memory");
    MOD->switching = 0;
    closeCatalog();
    closePanel();
}

static const char *catalogError(unsigned status)
{
    switch (status) {
    case MOD_ABSENT: return T("File not found", "Файл не найден");
    case MOD_IO: return T("Card read error", "Ошибка чтения карты");
    case MOD_SIZE: return T("Expected 612 bytes", "Нужен файл из 612 байт");
    case MOD_VERSION: return T("Unsupported format", "Неизвестный формат");
    case MOD_CRC: return T("CRC error", "Ошибка CRC");
    case MOD_TEXT: return T("Invalid labels", "Ошибка в названии");
    default: return T("Invalid expression", "Ошибка в формуле");
    }
}

static AUX void moduleInfo(void)
{
    const ModFile *f = &catalog.staged;
    int chosen = catalog.selected != 0;
    if (chosen && catalog.status != MOD_READY) {
        mid(INFO_X, 160, INFO_W, 47, WARN, catalogError(catalog.status), 0);
        mid(INFO_X, 219, INFO_W, 40, FG, T("Select another file", "Выберите другой файл"), 0);
        return;
    }
    if (!chosen) {
        if (catalog.readError) {
            mid(INFO_X, 159, INFO_W, 42, WARN, catalog.readError == 2 ?
                T("Too many root entries", "Слишком много файлов в корне") : catalogError(MOD_IO), 0);
            mid(INFO_X, 207, INFO_W, 42, FG, T("Reopen the list to retry", "Откройте список заново"), 0);
            return;
        }
        mid(INFO_X, 139, INFO_W, 46, FG, catalog.count ?
            T("Select one file", "Выберите один файл") :
            T("No .MOD files", "Нет файлов .MOD"), 0);
        mid(INFO_X, 207, INFO_W, 32, INACTIVE, T("Place .MOD in the card root", "Поместите .MOD в корень карты"), 0);
        mid(INFO_X, 243, INFO_W, 32, CH2, T("At startup only SCOPE.MOD", "При запуске только SCOPE.MOD"), 0);
        mid(INFO_X, 279, INFO_W, 32, INACTIVE, T("Manual choice lasts until restart", "Выбор действует до перезапуска"), 0);
        if (catalog.skipped) {
            mid(INFO_X, 338, INFO_W, 32, WARN, T("Some names cannot be shown", "Часть имён нельзя показать"), 0);
            mid(INFO_X, 372, INFO_W, 32, FG, T("Use ASCII, up to 31 characters", "Имя ASCII до 31 знака с .MOD"), 0);
        }
        return;
    }
    modString(INFO_X, 115, INFO_W, 40, CH2, f->name, MOD_CENTER);
    for (unsigned j = 0; j < f->rows; ++j) {
        const ModTitle *title = f->row+j;
        int y = 164 + j*35;
        fill(INFO_X, y, INFO_W, 1, KEY);
        modString(INFO_X+14, y+10, 232, 14, FG, title->label, MOD_LEFT);
        modString(INFO_X+255, y, 122, 34, CH2, title->unit, MOD_CENTER);
    }
    if (moduleChangesWatch(f)) {
        char label[32] = "ACQ   ";
        const char *ch = f->watch == 1 ? "CH1   " : f->watch == 2 ? "CH2   " : "TRI   ";
        append(label, 6, ch);
        append(label, 12+numstr(label+12, f->threshold_ns, 0, 0), T(" ns", " нс"));
        mid(INFO_X, 311, INFO_W, 33, FG, label, 0);
        mid(INFO_X, 345, INFO_W, 33, WARN, T("Replaces ACQ and resets the series", "Смена ACQ и сброс серии FPGA"), 0);
        mid(INFO_X, 379, INFO_W, 33, WARN, T("Stop on hit will be disarmed", "Стоп по событию будет снят"), 0);
        if (!f->visible)
            mid(INFO_X, 411, INFO_W, 30, FG, T("Initially hidden", "Скрыт при включении"), 0);
    } else {
        mid(INFO_X, 312, INFO_W, 33, INACTIVE, T("ACQ settings retained", "Настройки ACQ сохранятся"), 0);
        mid(INFO_X, 346, INFO_W, 33, INACTIVE, T("Active until restart", "Действует до перезапуска"), 0);
        mid(INFO_X, 380, INFO_W, 33, FG,
            !f->visible ? T("Initially hidden", "Скрыт при включении") :
            S(uint8_t,0x3c) ? T("Press RUN for new readings", "Для расчёта нажмите RUN") :
            T("Starts a new measurement", "Начнётся новое измерение"), 0);
    }
}

static int activeName(const char *name)
{
    if (MOD->status != MOD_READY) return 0;
    for (unsigned j = 0; j < FILE_NAME; ++j) {
        char a = name[j], b = MOD->filename[j];
        if (a >= 'a' && a <= 'z') a -= 32;
        if (b >= 'a' && b <= 'z') b -= 32;
        if (a != b) return 0;
        if (!a) return 1;
    }
    return 0;
}

static void fileLabel(int x, int y, int w, int h, unsigned color, const char *name)
{
    /* A valid 31-byte name can be wider than the key even at 12 px.
       Never leave a working touch target without a readable caption. */
    unsigned n = 0;
    while (n < FILE_NAME && name[n]) ++n;
    if (11*n <= (unsigned)w) {
        modString(x,y,w,h,color,name,MOD_FILE);
        return;
    }
    char first[17] = {0};
    __builtin_memcpy(first, name, 16);
    modString(x,y,w,h/2,color,first,MOD_FILE);
    modString(x,y+h/2,w,h/2,color,name+16,MOD_FILE);
}

static AUX void drawCatalog(void)
{
    fill(MX, MY, 749, MH, PANEL);
    /* FONT18 mixes 8- and 10-pixel lowercase Cyrillic stems.
       Keep the same native FONT14 baseline as the hints and controls. */
    mid(ML, BACK_Y, LIST_W, KEY_H, FG, T("Modules on card", "Модули на карте"), 0);
    if (MOD->status == MOD_READY) {
        fill(INFO_X, BACK_Y, 4, KEY_H, OKAY);
        fileLabel(INFO_X+7, BACK_Y, BACK_X-INFO_X-12, KEY_H, CH2, MOD->filename);
    } else
        mid(INFO_X, BACK_Y, 230, KEY_H, INACTIVE, T("Module off", "Модуль выключен"), 0);
    key(BACK_X, BACK_Y, BACK_W, KEY_H, T("Back", "Назад"), 0);
    fill(ML, 107, 720, 1, KEY);
    fill(344, LIST_Y, 1, ACTION_Y+ACTION_H-LIST_Y, KEY);
    for (unsigned i = 0; i < catalog.count; i++) {
        int y = LIST_Y + i * LIST_DY;
        int selected = catalog.selected == i+1;
        fill(LIST_X, y, LIST_W, LIST_H, selected ? PICK : KEY);
        if (activeName(catalog.files[i])) fill(LIST_X, y, 4, LIST_H, OKAY);
        fileLabel(LIST_X+5, y, LIST_W-10, LIST_H, selected ? 0 : FG, catalog.files[i]);
    }
    if (!catalog.count)
        mid(LIST_X, LIST_Y, LIST_W, LIST_H, INACTIVE, catalog.readError ? "SD --" : "--", 0);
    if (catalog.start || catalog.more) {
        if (catalog.start)
            key(LIST_X, ACTION_Y, 109, ACTION_H, T("Prev", "Назад"), 0);
        if (catalog.more)
            key(LIST_X+LIST_W-109, ACTION_Y, 109, ACTION_H, T("Next", "Далее"), 0);
        char number[12];
        numstr(number, 1+catalog.start/FILES_PER_PAGE, 0, 0);
        mid(LIST_X+109, ACTION_Y, LIST_W-218, ACTION_H, FG, number, 0);
    }
    moduleInfo();
    if (MOD->status == MOD_READY)
        key(INFO_X, ACTION_Y, 166, ACTION_H, T("Disable", "Выключить"), 0);
    if (catalog.selected && catalog.status == MOD_READY)
        key(532, ACTION_Y, 208, ACTION_H, moduleChangesWatch(&catalog.staged) ?
            T("Enable + ACQ", "Включить + ACQ") : T("Enable", "Включить"), 1);
}

static AUX void catalogTouch(int x, int y)
{
    if (tapped(x,y,BACK_X,BACK_Y,BACK_W,KEY_H) || !hit(x,y,MX,MY,749,MH)) {
        closeCatalog();
        return;
    }
    for (unsigned i = 0; i < catalog.count; ++i)
        if (tapped(x,y,LIST_X,LIST_Y+i*LIST_DY,LIST_W,LIST_H)) {
            selectModule(i);
            return;
        }
    if (catalog.start && tapped(x,y,LIST_X,ACTION_Y,109,ACTION_H))
        listModules(catalog.start - FILES_PER_PAGE);
    else if (catalog.more && tapped(x,y,LIST_X+LIST_W-109,ACTION_Y,109,ACTION_H))
        listModules(catalog.start + FILES_PER_PAGE);
    else if (MOD->status == MOD_READY && tapped(x,y,INFO_X,ACTION_Y,166,ACTION_H))
        activateModule(0);
    else if (tapped(x,y,532,ACTION_Y,208,ACTION_H))
        activateModule(1);
}
