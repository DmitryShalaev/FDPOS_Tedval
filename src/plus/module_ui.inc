/* Display-only module panel. All drawing uses the factory target and
   immediate strings. The plot remains draggable below the overlay. */
#define SYSTEM_HEIGHT 262
static AUX void clearModule(void)
{
    modReset();
    unsigned slot = MOD->posted ^ 1;
    ModReport *r = MOD->results + slot;
    *r = (ModReport){.epoch = MOD->epoch};
    __asm__ volatile ("dmb sy" ::: "memory");
    MOD->posted = slot;
}
#include "events_ui.inc"

/* Every Measure layout keeps the original 12 keys per trace. The
   sidecar belongs to all traces, even with Math enabled. */
enum { MX = 8, MY = 49, MW = 200, MH = 465, ML = MX+12, MK = MW-24,
       VM_Y = 61, RF_Y = 147, LEVEL_Y = 192, CMP_Y = 277, FILE_Y = 395,
       MOD_Y = 447, MOD_W = 86 };
#include "module_font.inc"
#include "module_files.inc"

static AUX void moduleStartupState(void)
{
    fill(410, 189, 302, 1, KEY);
    lineText(410, 209, FG, T("SCOPE.MOD at startup", "SCOPE.MOD при запуске"));
    if (MOD->bootStatus == MOD_READY) {
        modString(410, 241, 300, 14, CH2, MOD->bootName, MOD_LEFT);
        lineText(410, 273, INACTIVE, T("Readings in Measure", "Показания в меню Измерения"));
        return;
    }
    if (MOD->bootStatus == MOD_ABSENT)
        lineText(410, 241, INACTIVE, T("SCOPE.MOD not found", "Нет файла SCOPE.MOD"));
    else {
        char err[12] = {'E'};
        numstr(err + 1, MOD->bootStatus, 0, 0);
        lineText(410, 241, WARN, T("Module not loaded", "Модуль не загружен"));
        lineText(667, 241, WARN, err);
    }
    lineText(410, 273, INACTIVE, T("Pick a file in Measure", "Выбор файла в Измерениях"));
}

static AUX void measureTools(void)
{
    if (catalog.open) {
        drawCatalog();
        return;
    }
    fill(MX, MY, MW, MH, PANEL);
    rfKeys(0, 0, 1, 0);
    key(ML, VM_Y, MK, KEY_H, T("Voltmeter", "Вольтметр"), VMODE);
    fill(ML, 111, MK, 1, KEY);
    mid(ML, 114, MK, 31, FG, T("Rise and fall", "Подъём и спад"), 0);
    key(ML, RF_Y, MOD_W, KEY_H, "10-90%", !(rfOptions & RF_20));
    key(ML+90, RF_Y, MOD_W, KEY_H, "20-80%", rfOptions & RF_20);
    key(ML, LEVEL_Y, MOD_W, KEY_H, T("Levels", "Полки"), !(rfOptions & RF_MINMAX));
    key(ML+90, LEVEL_Y, MOD_W, KEY_H, "Min-Max", rfOptions & RF_MINMAX);
    fill(ML, 242, MK, 1, KEY);
    mid(ML, 244, MK, 31, FG, T("Channel comparison", "Сравнение каналов"), 0);
    key(ML, CMP_Y, MK, KEY_H, "CH2 / CH1", EXT_ACTIVE & 4);
    mid(ML, 318, MK, 31, INACTIVE, T("dB, delay, phase", "дБ, задержка, фаза"), 0);
    fill(ML, 352, MK, 1, KEY);
    modString(ML, 357, MK, 32, MOD->status == MOD_READY ? CH2 : FG,
              MOD->status == MOD_READY ? MOD->file.name : "SCOPE.MOD", MOD_CENTER);
    key(ML, FILE_Y, MK, KEY_H, T("Select .MOD", "Выбрать .MOD"), 0);
    if (MOD->status != MOD_READY) {
        mid(ML, MOD_Y, MK, KEY_H, MOD->status ? WARN : INACTIVE,
            MOD->status ? T("Error. See System", "Ошибка. См. Система") : T("Off", "Выкл."), 0);
        return;
    }
    key(ML, MOD_Y, MOD_W, KEY_H, T("Show", "На сетке"), MOD->visible);
    key(ML+90, MOD_Y, MOD_W, KEY_H, T("Reset", "Сброс"), 0);
}

static void modFormat(char *s, double value, unsigned dp)
{
    double x = __builtin_fabs(value), m = 1;
    for (unsigned j = 0; j < dp; j++)
        m *= 10;
    int e = 0;
    if (x * m > 99999999 || (x != 0 && x * m < .5)) {
        /* Keep extreme results legible within the 9-character column. */
        while (x >= 10) {
            x *= .1;
            e++;
        }
        while (x > 0 && x < 1e-16 && e > -320) {
            x *= 1e16;
            e -= 16;
        }
        while (x > 0 && x < 1 && e > -324) {
            x *= 10;
            e--;
        }
        dp = e < -99 ? 1 : 2;
        m = dp == 1 ? 10 : 100;
        if (x*m + .5 >= 10*m) {
            x *= .1;
            ++e;
        }
    }
    int n = (int)(x * m + .5);
    int end = numstr(s, value < 0 ? -n : n, dp, 0);
    if (e) {
        s[end++] = 'e';
        numstr(s + end, e, 0, 0);
    }
}

static __attribute__((noinline)) void modulePaint(void)
{
    if (!extensionScope())
        return;
    const ModFile *f = &MOD->file;
    unsigned show = MOD->visible && MOD->status == MOD_READY;
    if (!show) {
        eventPaint();
        return;
    }
    const ModReport *r = MOD->results + MOD->posted;
    unsigned valid = modCurrent(r->frame) ? r->valid : 0;
    /* Four rows plus a 65-pixel FPGA report fit exactly in the 168
       pixels above the Zoom cursors, unless another marker intervenes. */
    const Readout *box = readout(236, 27 + 19 * f->rows, MODULE_CARD);
    int x = box->x, top = box->y;
    fill(x, top, 3, box->h, CH2);
    FACE(FONT14);
    GAP(1);
    modString(x+11, top+5, 183, 14, CH2, f->name, MOD_LEFT);
    at(x+196, top + 5, INACTIVE, "MOD");
    for (unsigned i = 0; i < f->rows; i++) {
        const ModTitle *title = f->row + i;
        char value[24] = "--";
        if (valid & (1u << i))
            modFormat(value, r->value[i], title->digits);
        int y = top + 25 + 19 * i;
        modString(x+6, y, 85, 18, INACTIVE, title->label, MOD_CENTER);
        mid(x+91, y, 98, 18, FG, value, 0);
        modString(x+189, y, 46, 18, CH2, title->unit, MOD_CENTER);
    }
    eventPaint();
}
