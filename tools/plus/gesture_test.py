"""Exercise axis selection through real window dispatch, GT911 and USB EP0.

Uses synthetic illuminated lines, not emulated JS trace hitboxes. Check
positions, physical trigger coupling and delays as numbers in the ARM guest.
"""
import argparse
from itertools import product

from plus.armtest import SYS, TOUCH
from plus.intensity_test import LCD, PLOT, STRIDE
from plus.meter_touch_test import Meter, ACCEPTED
from plus.paths import OUT

MATH, HIDDEN, ZERO = 0x4001D314, 0x40017254, 0x4007A8FC
HANDLER, PICK, PLOT_BUTTON = 0x6E114, 0x42E68998, 0x42E61FF8+0xF2
MAIN, ZOOM = -6900000000, -4800000000
STEP = 100000
ORIGINAL = (MAIN, ZOOM, 251, 375, 290)


class Surface(Meter):
    def __init__(self, data):
        super().__init__(data)
        self.reset(0)
        self.taps = []
        for pc in (0x3BDB0, 0x3BDE8, 0x4245C, 0x42470):
            self.fake(pc, lambda *_, site=pc: self.taps.append(site))
        self.fake(0x3A654, lambda *_: None)
        self.w(SYS+0x24, "2H", 430, 475)
        self.w(SYS+0x580, "B", 1)
        self.w(SYS+0x654, "B", 50)
        self.w(SYS+0x590, "Q", STEP)
        self.w(SYS+0x5A0, "Q", STEP//2)
        self.w(PICK+4, "I", 8)
        self.grid()

    def grid(self, left=0, top=48, w=950, h=503, split=False):
        self.w(SYS+4, "6H", left,top,w,h,w//2,h//2)
        self.w(PLOT_BUTTON+2, "4H", left,top,left+w,top+h)
        self.w(SYS+0x2AA, "B", split)
        rows = (109, 46, 291, 358) if split else (252, 128)
        for k, y in enumerate(rows):
            col = bytearray(2*h)
            col[2*y] = 50
            self.m.mem_write(PLOT+k*0x12BE70, bytes(col)*w)

    def start(self, fine=False):
        self.w(SYS+0x3C, "B", 0)
        self.w(SYS+0x664, "B", 0)
        self.w(SYS+0x274, "BB", 1, 1)
        self.w(SYS+0x570, "qq", MAIN, ZOOM)
        self.w(SYS+0x60, "i", ORIGINAL[2])
        self.w(SYS+0x120, "i", ORIGINAL[3])
        self.w(SYS+0x27C, "BBH", 0,0,ORIGINAL[4])
        self.w(SYS+0x671, "B", fine)
        self.w(SYS+0x652, "B", 0)
        self.w(SYS+0x802, "BB", 0,0)
        self.w(SYS+0x3E, "B", 1)
        self.w(SYS+0x102, "B", 1)
        self.w(MATH, "B", 0)
        self.w(HIDDEN, "B", 0)
        self.taps.clear()

    def event(self, phase, x, y):
        self.w(TOUCH, "HH", x if phase != 2 else 0, y if phase != 2 else 0)
        if phase:
            self.w(TOUCH+4*phase, "HH", x,y)
        self.w(TOUCH+12, "BB", phase,phase != 2)
        self.call(HANDLER)

    def position(self):
        return tuple(self.r(SYS+i, fmt) for i, fmt in (
            (0x570,"q"), (0x578,"q"), (0x60,"i"), (0x120,"i"), (0x27E,"h")))

    def stroke(self, a, b):
        self.event(1,*a)
        self.event(0,*b)
        self.event(2,*b)
        assert not self.taps, (a,b,self.taps)
        return self.position()


def expected(dx, dy, ch, fine=False, pane=0):
    step = int(dx/10) if fine else dx
    shift = int(dy * (1, 3, 1.5)[pane])
    if fine:
        shift = int(shift/10)
    r = list(ORIGINAL)
    r[int(bool(pane))] += step*(STEP, -STEP, STEP//2)[pane]
    r[2+ch] -= shift
    if not ch and pane != 2:
        r[4] -= shift
    return tuple(r)


def direction(t, matrix):
    # The upper row ends at y=111, the right column begins at x=856.
    # Both sides of the diagonal at the top-right intersection are tested.
    cases = [
        ((250,90),"x",1), ((891,295),"y",0), ((900,173),"y",1),
        ((420,310),"xy",0), ((230,170),"xy",1),
        ((855,111),"x",1), ((855,112),"xy",1), ((856,112),"y",1),
        ((920,79),"x",1), ((921,79),"y",1), ((880,87),"x",1),
    ]
    vectors = [(-43,21), (11,-23)]
    if matrix:
        vectors += [(0,28),(-35,0),(-70,-12),(-125,55)]
    count = 0
    for (a,kind,ch), fine, (dx,dy) in product(cases, (False,True), vectors):
        t.start(fine)
        t.event(1,*a)
        # Cross into the centre, switch the dominant movement, then
        # reverse both components. The same trace and axes must remain.
        for u,v in ((-113,119),(dx,dy)):
            t.event(0,a[0]+u,a[1]+v)
            ref = expected(u if "x" in kind else 0,v if "y" in kind else 0,ch,fine)
            assert t.position()==ref, (a,kind,ch,fine,u,v,t.position(),ref)
        t.event(2,a[0]+dx,a[1]+dy)
        assert t.position()==ref and not t.taps
        count += 1
    print(f"Plot: {count} drags including exact borders, reversals, fine and corner")


def special(t):
    for a in ((223,97),(889,321)):
        t.start()
        # A swipe along the blocked direction, even back to the exact
        # press point, must never be treated as a timebase tap.
        x,y = a
        t.event(1,x,y)
        t.event(0,x-3,y+3)
        assert t.position() == ORIGINAL
        t.event(0,x if x<800 else x-150, y+150 if x<800 else y)
        assert t.position() == ORIGINAL
        t.event(0,x,y)
        t.event(2,x,y)
        assert not t.taps and t.position()==ORIGINAL
        t.event(1,x,y)
        t.event(2,x,y)
        assert t.taps==[0x3BDB0 if x<800 else 0x3BDE8]
        t.start()
        t.event(1,x,y)
        t.event(2,0,0)
        assert t.position()==ORIGINAL and not t.taps
    # Drag on a blank side of a stopped waveform, and on hidden inputs.
    t.start()
    t.w(SYS+0x664, "B", 1)
    for k in (0,1):
        t.m.mem_write(PLOT+k*0x12BE70+2*875*503,bytes(2*40*503))
    assert t.stroke((890,275),(790,296))==expected(0,21,1)
    t.start()
    t.w(HIDDEN, "B", 2)
    assert t.stroke((890,165),(920,180))==expected(0,15,0)
    t.grid()
    t.start()
    t.w(SYS+0x652, "B", 1)
    assert t.stroke((890,190),(860,222))==(MAIN,ZOOM,221,343,290)
    # The X cursor in the vertical-only region takes priority.
    t.start()
    t.w(SYS+0x802, "B", 1)
    t.w(SYS+0x808, "II", 902,760)
    assert t.stroke((902,295),(820,330))==ORIGINAL
    assert t.r(SYS+0x808, "I")==820
    # Math marker panning and the fine movement retain their own sign.
    for a in ((401,98),(901,285)):
        t.start()
        t.w(MATH, "B", 1)
        t.w(HIDDEN, "B", 3)
        t.w(ZERO, "I", 270)
        t.w(LCD+2*(a[1]*STRIDE+a[0]), "H", 0xBBCA)
        result = t.stroke(a,(a[0]-37,a[1]+19))
        assert result==expected(-37 if a[0]==401 else 0,0,0)
        assert t.r(ZERO,"I")== (270 if a[0]==401 else 289)
    # Grid geometry can change. One division in the small grid is 80x50.
    t.grid(8,64,800,400)
    for x,y,kind in ((728,115,"xy"),(729,115,"y"),(180,114,"x")):
        t.start()
        assert t.stroke((x,y),(x-34,y+19))==expected(
            -34 if "x" in kind else 0,19 if "y" in kind else 0,1)
    t.grid(split=True)
    for x,y,pane,ch in ((387,88,1,1),(898,154,1,0),(885,404,2,1)):
        t.start()
        result = t.stroke((x,y),(x-71,y-33))
        assert result==expected(-71 if x==387 else 0,0 if x==387 else -33,ch,False,pane)
    t.grid()
    print("Stationary taps, cancel, suppressed movement, hidden traces, XY, cursors, Math and Zoom OK")


def reverse(t, start, delta, ref, zero=None):
    """Check each axis before and after reversing the same contact."""
    original, m = t.position(), t.r(ZERO, "i")
    t.event(1, *start)
    t.event(0, start[0]+delta[0], start[1]+delta[1])
    assert t.position()==ref, (start, delta, t.position(), ref)
    assert t.r(ZERO, "i")== (m if zero is None else zero)
    t.event(0, *start)
    t.event(2, *start)
    assert t.position()==original and t.r(ZERO, "i")==m
    assert not t.taps and not t.r(0x42E61FF8, "B")


def markers(t):
    # Inspect the original RGB565 renderer before dispatch. The H arrow
    # is painted on top of T. An uncovered pixel of T is still selectable.
    fb = t.r(0x40095498, "I")
    h, trigger = 0x07E0, 0x881F
    def paint(x, level):
        t.start()
        t.w(SYS+0x570, "qq", (x-475)*STEP, (x-475)*STEP//2)
        t.w(SYS+0x27E, "h", level)
        t.m.mem_write(fb, bytes(2*STRIDE*600))
        t.call(0x6DE90)
        return t.position()

    a, b, c1, c2, level = paint(948, 495)
    for x, y, ink in ((944,56,h), (948,56,h), (949,56,trigger),
                      (943,49,trigger), (943,63,trigger)):
        assert t.r(fb+2*(y*STRIDE+x), "H")==ink, (x,y,ink)
        ref = (a-387*STEP,b,c1,c2,level) if ink==h else (a,b,c1,c2,level-122)
        reverse(t,(x,y),(-387,122),ref)
    for x,y in ((944,56),(943,49)):
        t.taps.clear()
        t.event(1,x,y)
        t.event(2,x,y)
        assert t.taps==[0x3BDE8]
    for flag in (0x274,0x275):
        t.start()
        t.w(SYS+flag, "B", 0)
        reverse(t,(944,261),(-80,21),expected(0,21,0))
    for src in (0,1):
        t.start()
        t.w(SYS+0x27C, "B", src)
        for dy, target in ((-240,499), (24,266), (310,4)):
            reverse(t,(944,261),(-90,dy),ORIGINAL[:4]+(target,))
    for y,ch in ((300,0),(176,1)):
        t.start()
        reverse(t,(5,y),(123,24),expected(0,24,ch))
    t.start()
    t.w(MATH, "B", 1)
    t.w(ZERO, "i", 270)
    reverse(t,(5,270),(143,24),ORIGINAL,294)
    t.w(LCD+2*(270*STRIDE+486), "H", t.call(0x76DE8))
    reverse(t,(486,270),(143,24),expected(143,0,0),294)
    t.start()
    t.w(SYS+0x652, "B", 1)
    assert t.stroke((944,261),(914,293))==(MAIN,ZOOM,221,343,290)
    t.start()
    t.w(SYS+0x802, "B", 1)
    t.w(SYS+0x808, "II", 938,760)
    assert t.stroke((944,261),(907,285))==ORIGINAL and t.r(SYS+0x808,"I")==901

    t.grid(split=True)
    for fine in (False,True):
        paint(475,290)
        t.w(SYS+0x671, "B", fine)
        px = -3 if fine else -37
        for pt, ink, ref in (
                ((475,56),h,(px*STEP,0,c1,c2,290)),
                ((475,224),h,(0,px*STEP//2,c1,c2,290)),
                ((944,119),trigger,(0,0,c1,c2,290+(9 if fine else 93))),
                ((944,358),trigger,(0,0,c1,c2,290+(4 if fine else 46)))):
            assert t.r(fb+2*(pt[1]*STRIDE+pt[0]), "H")==ink
            reverse(t,pt,(-37,-31),ref)
        for y,pane,ch in ((114,1,1),(157,1,0),(349,2,0),(405,2,1)):
            t.start(fine)
            reverse(t,(480,y),(-37,-31),expected(-37,-31,ch,fine,pane))
    t.grid()
    print("Painted H/T, trigger limits, marker/cursor priority and two-axis Zoom OK")


def left_targets(t, matrix):
    """Treat the projected baseline as the handle, even on an empty column."""
    checks = 0

    def change(ch, dy, pane=0, fine=False):
        nonlocal checks
        before = list(t.position())
        scaled = int(dy * (1, 3, 1.5)[pane])
        shift = int(scaled / 10) if fine else scaled
        before[ch+2] -= shift
        if t.r(SYS+0x27C, "B")==ch and pane!=2:
            before[4] -= shift
        checks += 1
        return tuple(before)

    # Reference rows calculated from the specified grid, independent of
    # guest hit testing. Include the last pixel inside each side and first
    # free pixel, including a pure horizontal excursion and a reversal.
    t.grid()
    for ch,cy in enumerate((299,175)):
        for fine,stop in product((False,True),(False,True)):
            t.start(fine)
            t.w(SYS+0x3C,"B",stop)
            t.w(SYS+0x27C,"B",ch)
            for x,dy in ((1,32),(20,-32),(41,19),(72,-32),(72,32),(72,0)):
                reverse(t,(x,cy+dy),(152,34),change(ch,34,0,fine))
                reverse(t,(x,cy+dy),(126,0),change(ch,0,0,fine))
            for u,v in ((0,0),(5,5),(3,-4)):
                t.event(1,63,cy+10)
                t.event(0,63+u,cy+10+v)
                t.event(2,63+u,cy+10+v)
                assert not t.taps and t.position()==ORIGINAL
        for a in ((73,cy),(47,cy-33),(47,cy+33)):
            t.start()
            reverse(t,a,(38,-27),expected(38,-27,ch))
    # Clipping to a grid rim, partial overlap, coincidence, and selecting
    # the source without disturbing its neighbour or horizontal time.
    rows = ((390,407),(407,390),(300,300),(301,300),(287,311))
    for (a,b),selected in product(rows,(0,1)):
        t.start()
        t.w(SYS+0x60,'i',550-a)
        t.w(SYS+0x120,'i',550-b)
        t.w(SYS+0x664,'B',selected)
        t.w(SYS+0x27C,'B',selected)
        for y in range(min(a,b)-32,max(a,b)+33,1 if matrix else 7):
            da,db = abs(y-a),abs(y-b)
            winner = (int(y>a) if a==b and y!=a else
                      selected if da==db else int(db<da))
            reverse(t,(59,y),(251,-44),change(winner,-44))
    # Both origins off the same edge remain reachable, including in the
    # overlap with the time strip. A painted arrow retains exact priority.
    for a,b,y in ((600,601,56),(-11,-15,543)):
        t.start()
        t.w(SYS+0x60,'i',a)
        t.w(SYS+0x120,'i',b)
        for dy,ch in ((-6,0),(7,1)):
            reverse(t,(65,y+dy),(90,13 if y<100 else -13),change(ch,13 if y<100 else -13))
    # Touching the second marker's extended area must not pick it when
    # disabled or hidden. An actual cursor still owns its hit rectangle.
    for hidden in (0,1):
        t.start()
        t.w(SYS+0x102,'B',hidden)
        t.w(HIDDEN,'B',2 if hidden else 0)
        reverse(t,(68,175),(73,24),expected(73,24,0))
    t.start()
    t.w(SYS+0x802,'B',1)
    t.w(SYS+0x808,'II',55,765)
    assert t.stroke((55,299),(175,341))==ORIGINAL and t.r(SYS+0x808,'I')==175
    t.grid(split=True)
    for fine in (False,True):
        for cy,pane,ch in ((132,1,0),(90,1,1),(384,2,0),(301,2,1)):
            t.start(fine)
            reverse(t,(63,cy-16),(255,31),change(ch,31,pane,fine))
    t.grid()
    print(f"CH1/CH2 expanded handles: {checks} drags, 72 x 65 boundaries, overlaps, Zoom, clipping, taps OK")


def empty_and_cancel(t):
    # No columns before the next capture, or outside a short STOP record.
    for k in (0,1):
        t.m.mem_write(PLOT+k*0x12BE70,bytes(2*950*503))
    for stop, selected, hidden in product((0,1),(0,1),(0,1,2)):
        t.start()
        t.w(SYS+0x3C,"B",stop)
        t.w(SYS+0x664,"B",selected)
        t.w(HIDDEN,"B",hidden)
        ch = selected if not hidden else 2-hidden
        reverse(t,(475,260),(-35,62),expected(-35,62,ch))
    t.grid()
    t.start()
    t.w(SYS+0x664,"B",1)
    reverse(t,(475,300),(-35,62),expected(-35,62,0))
    for split in (False,True):
        t.grid(split=split)
        t.start()
        t.w(MATH,"B",1)
        t.w(HIDDEN,"B",3)
        t.w(ZERO,"i",270)
        reverse(t,(5,270) if not split else (5,364),(143,24),ORIGINAL,306 if split else 294)
        for x,y in ((475,140),(886,145),(480,310),(883,321)):
            pane = (1 if y<216 else 2) if split else 0
            ref = expected(-37 if x<856 else 0,0,0,False,pane)
            reverse(t,(x,y),(-37,24),ref,270+(24,72,36)[pane])
    t.grid()
    for pos, moved in product(((475,260),(944,261),(476,85),(895,309)),(False,True)):
        t.start()
        t.frame(pos,24)
        if moved:
            t.frame((pos[0]-37,pos[1]+24),24)
        prior=t.position()
        t.frame((1025,601),24)  # GT911 invalid point cancels both endpoints
        assert not any(t.packet()[:6]) and not t.r(0x42E61FF8,"B")
        t.frame(None,24)
        assert not t.taps and t.position()==prior
    print("Blank live and STOP frames, selected/hidden inputs, Math-only and GT911 cancel OK")


def native_return(t):
    # Stock targets: X1/X2, Y1/Y2, the pair delimiting an interval, XY.
    endpoints = 0x4091F39C
    registers = [SYS+0x808+i*4 for i in range(4)] + [endpoints,endpoints+4,SYS+0x60,SYS+0x120]
    def positions():
        return [t.r(reg,"i") for reg in registers]
    points = ((475,56),(885,315),(900,202),(560,384),(400,260),(800,240),(944,261))
    for (target, a), fine, combined in product(enumerate(points,7),(False,True),(False,True)):
        t.start(fine)
        t.w(SYS+0x652,"B",target==13)
        t.w(SYS+0x802,"BB",target in (7,8),target in (9,10))
        t.w(SYS+0x808,"4i",475,885,153,335)
        t.w(endpoints-8,"B",target in (11,12))
        t.w(endpoints,"4i",400,800,0,50)
        before = positions()
        t.event(1,*a)
        assert t.r(PICK,"B")==target
        t.event(0,a[0]-37,a[1]+24)
        dx,dy = (-3,2) if fine else (-37,24)
        changes = [0]*8
        changes[target-7] = dy if target in (9,10) else dx
        if target==13:
            changes[7] = -dy
        assert positions()==[x+y for x,y in zip(before,changes)], (target,fine,positions())
        if not combined:
            t.event(0,*a)
        t.event(2,*a)
        assert positions()==before and t.position()==ORIGINAL
        assert not t.taps and not t.r(0x42E61FF8,"B")
        t.event(1,*a)
        t.event(2,*a)
        assert t.taps==[0x3BDB0 if a[0]<475 else 0x3BDE8]
    t.w(endpoints-8,"B",0)
    print("XY and six cursors: 28 returns, including combined final movement and release, taps OK")


def readouts(data, matrix=False):
    """Press through actual panel dispatch, including captured STOP cards."""
    from plus.armtest import BASE
    from plus.lab import p
    from plus.meter_touch_test import MODE
    from plus.cursor_cards_test import stopped_banks
    t = Surface(data)
    active, events = 0x43BE1000, 0x43BE2000
    t.w(p["loaded"], "I", 1)
    t.w(SYS+0x27A, "B", 0)
    t.w(SYS+0x538, "Q", 95000000000)
    t.w(SYS+0x2B0, "I", 950)
    def panel(name, *args):
        return t.call(p[name]-BASE, *args)
    def paint():
        panel("renderFrame", 0)
    def prepare(stop):
        t.start()
        t.w(SYS+0x3C, "B", stop)
        t.w(active, "I", 4)  # CH2/CH1
        panel("eventReset", 1, 100)
        page = panel("beginEvents")
        stopped_banks(t, page, 4)
        t.w(events, "I", page)
        t.w(events+36, "I", stop)
        assert panel("eventAvailable") and panel("eventCurrent",page)
        paint()
    for usb,busy in product((False,True),repeat=2):
        def send(phase,pt):
            if usb:
                assert t.usb(phase,pt,24)==ACCEPTED
            t.frame(None if usb or phase==2 else pt,24,busy)
        def swipe(a,b):
            send(0,a)
            send(1,b)
            send(2,b)
        for stop in (False,True):
            prepare(stop)
            # Last visible pixel of a single measurement and the next
            # (free) pixel, a complete row, and a hidden row.
            for n,hidden,x,covered in ((1,0,172,True),(1,0,173,False),
                                       (6,0,410,True),(6,1,410,False)):
                t.w(SYS+0x880,"24H",*range(1,n+1),*([0]*(24-n)))
                t.w(SYS+0x29,"B",hidden)
                swipe((x,530),(x-37,500))
                assert t.position()==(ORIGINAL if covered else expected(-37,-30,0)) and not t.taps
                t.start()
                t.w(SYS+0x3C,"B",stop)
            t.w(SYS+0x29,"B",0)
            # A measurement blocks XY as well, but cannot take a visible
            # V2, trigger or input zero away from its own drag handler.
            t.w(SYS+0x652,"B",1)
            swipe((410,531),(338,460))
            assert t.position()==ORIGINAL and not t.taps
            t.w(SYS+0x652,"B",0)
            t.w(SYS+0x27E,"h",20)
            t.w(SYS+0x803,"B",1)
            t.w(SYS+0x810,"2i",125,482)
            swipe((940,531),(890,411))
            assert t.r(SYS+0x814,"i")==362 and t.position()==ORIGINAL[:4]+(20,)
            t.w(SYS+0x803,"B",0)
            swipe((940,531),(890,411))
            assert t.position()==ORIGINAL[:4]+(140,) and not t.taps
            t.w(SYS+0x60,"i",20)
            swipe((12,531),(95,496))
            assert t.position()==ORIGINAL[:2]+(55,375,175) and not t.taps
            t.start()
            t.w(SYS+0x3C,"B",stop)
            # CH1 and V2 intersect the measurement area at y~460. The
            # aligned rows now occupy x=20..925 even below the arrows.
            for pos in (19,20,925,926):
                t.start()
                t.w(SYS+0x3C,"B",stop)
                t.w(SYS+0x60,"i",93)
                t.w(SYS+0x880,"24h",*range(1,13),*range(-1,-13,-1))
                t.w(SYS+0x803,"B",1)
                t.w(SYS+0x810,"2i",125,417)
                before=t.position()
                swipe((pos,530),(pos+33 if pos<100 else pos-33,500))
                after = before if pos in (20,925) else (
                    MAIN + (33*STEP if pos == 19 else 0), ZOOM, 123, 375, 320)
                assert t.position()==after and not t.taps, (pos, t.position(), after)
            t.start()
            t.w(SYS+0x3C,"B",stop)
            # Full 36-item Zoom layout next to both cursor groups.
            ids = [*range(1,13), *range(-1,-13,-1), *range(13,25)]
            t.w(SYS+0x880,"24h",*ids[:24])
            t.w(0x40052CB8,"36b",*ids)
            t.w(MATH,"B",1)
            t.grid(split=True)
            t.w(SYS+0x808,"4i",10,760,166,375)
            t.w(SYS+0x802,"BB",1,1)
            # With H1 at x=10 the cursor column moves down. Check
            # the first actual measurement pixel and the free pixel above it.
            swipe((400,425),(363,395))
            assert t.position()==ORIGINAL and not t.taps
            swipe((400,424),(363,394))
            assert t.position()==expected(-37,-30,1,pane=2) and not t.taps
            t.w(SYS+0x880,"24H",*([0]*24))
            t.w(0x40052CB8,"36b",*([0]*36))
            t.grid()
            t.start()
            t.w(SYS+0x3C,"B",stop)
            # Corners of the painted RF, comparison and segment boxes.
            paint()
            for a in ((20,49),(269,121),(298,49),(651,98),(714,49),(949,113)):
                swipe(a,(447,270))
                assert t.position()==ORIGINAL and not t.taps,(a,t.position(),t.taps)
            # The RF and segment headings used to cover H1 and H2.
            # Only the selected cursor may move in RUN and STOP.
            values = [190,760,125,377]
            t.w(SYS+0x802,"BB",1,1)
            t.w(SYS+0x808,"4i",*values)
            paint()
            for i,(x,y) in enumerate(((190,56),(760,56),(940,174),(940,426))):
                swipe((x,y),(x-37,y+24))
                values[i] += -37 if i < 2 else 24
                assert [t.r(SYS+0x808+k*4,"i") for k in range(4)]==values
                assert t.position()==ORIGINAL and not t.taps
            paint()
            for a in ((298,49),(651,98),(146,99),(395,171),(714,74),(949,138)):
                swipe(a,(447,270))
                assert t.position()==ORIGINAL and not t.taps
            t.w(SYS+0x802,"BB",0,0)
            paint()
            if stop:
                for a in ((674,114),(949,223)):
                    swipe(a,(447,270))
                    assert t.position()==ORIGINAL and not t.taps
                # A reverse drag must not toggle the STOP preview.
                send(0,(805,85))
                send(1,(560,280))
                send(1,(805,85))
                send(2,(805,85))
                assert t.r(events+36,"I")==1
                send(0,(805,85))
                send(2,(805,85))
                assert not t.r(events+36,"I")
                paint()
            # A previous release in a card must not capture the next drag.
            swipe((666,76),(501,290))
            assert t.position()==expected(-165,0,1) and not t.taps
        # The time origin may cross either readout stack. Test both
        # panes with X/Y cursors, comparison and a retained event pair.
        for split in (False,True):
            t.grid(split=split)
            xs = (-40,45,145,475,782,905,990) if matrix else (45,905)
            for x,stop in product(xs, (False,True)):
                for y in ((56,224) if split else (56,)):
                    prepare(stop)
                    t.w(SYS+0x802,"BB",1,1)
                    t.w(SYS+0x808,"4i",190,760,125,377)
                    t.w(SYS+0x570,"qq",(x-475)*STEP,(x-475)*STEP//2)
                    t.call(0x6DE90)
                    t.call(0x3117C)
                    if matrix:
                        t.call(0x31794)  # stock cursor labels
                    paint()
                    px = min(944,max(6,x))
                    dx = 38 if x < 475 else -38
                    ref = list(t.position())
                    ref[int(y==224)] += dx*(STEP//2 if y==224 else STEP)
                    swipe((px,y),(px+dx,y+36))
                    assert t.position()==tuple(ref) and not t.taps, (
                        x,y,usb,busy,stop,split,t.position(),ref,t.taps)
                    assert [t.r(SYS+0x808+k*4,"i") for k in range(4)]==[190,760,125,377]
        t.grid()
        prepare(1)
        send(0,(886,176))  # preview disappears under a held finger
        t.w(events+36,"I",0)
        paint()
        send(1,(461,253))
        send(2,(461,253))
        assert t.position()==ORIGINAL and not t.taps
        send(0,(886,176))  # now a CH2 drag in the right strip
        t.w(events+36,"I",1)
        # Repaint a new frame with exchanged trace positions and a card
        # covering the starting coordinates. Keep the original axis/input.
        size = 2*950*503
        one,two = PLOT,PLOT+0x12BE70
        old = bytes(t.m.mem_read(one,size))
        t.m.mem_write(one,bytes(t.m.mem_read(two,size)))
        t.m.mem_write(two,old)
        paint()
        send(1,(886,176))
        send(1,(461,253))
        send(2,(461,253))
        assert t.position()==expected(0,77,1) and not t.taps
        t.grid()
        prepare(0)
        t.reset(1)
        t.w(p["placed"],"I",0)
        paint()
        assert (t.r(p["xwin"],"i"),t.r(p["ywin"],"i"))==(643,114)
        swipe((885,136),(776,223))
        assert (t.r(p["xwin"],"i"),t.r(p["ywin"],"i"))==(534,201)
        assert t.position()==ORIGINAL and not t.taps
        t.w(MODE,"I",0)
    print("Docked readouts, H, meter drag, STOP preview, record change and four dispatch paths OK")


def stationary(t):
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0
    # The window dispatcher requests a full redraw iff plot_contact returns 2.
    requests = []
    pc = 0x4006E11C
    hook = t.m.hook_add(UC_HOOK_CODE,lambda cpu,*_:requests.append(cpu.reg_read(UC_ARM_REG_R0)),
                        begin=pc,end=pc)
    for start in ((420,310),(250,90),(891,295),(944,261)):
        t.start()
        t.w(SYS+0x3C,"B",1)
        t.event(1,*start)
        dest = start[0]-37,start[1]+24
        t.event(0,*dest)
        assert requests[-1]==2
        moved = t.position()
        requests.clear()
        for _ in range(25):
            t.event(0,*dest)
        t.event(2,*dest)
        assert requests==[1]*26 and t.position()==moved and not t.taps
    t.m.hook_del(hook)
    print("STOP: 100 held positions and 4 releases without duplicate window redraws OK")


def transport(t, matrix):
    count=0
    cases = (((221,90),"x",1), ((901,309),"y",0), ((404,172),"xy",1),
             ((475,56),"H",0), ((944,261),"T",0),
             ((69,269),"y",0), ((72,204),"y",1))
    for usb, busy, elapsed in product((False, True),(False, True), (17,24,41) if matrix else (24,)):
        for (x,y),kind,ch in cases:
            t.start()
            if kind=="H":
                t.w(SYS+0x570,"q",0)
            for phase,a,b in ((0,x,y),(1,x-44,y+25),(2,x-44,y+25)):
                if usb:
                    assert t.usb(phase,(a,b),elapsed)==ACCEPTED
                t.frame(None if usb or phase==2 else (a,b),elapsed,busy)
            t.frame(None,elapsed)
            ref = expected(-44 if "x" in kind else 0,25 if "y" in kind else 0,ch)
            if kind=="H":
                ref = (-44*STEP,)+ORIGINAL[1:]
            elif kind=="T":
                ref = ORIGINAL[:4]+(265,)
            assert t.position()==ref and not t.taps, (usb,busy,elapsed,kind,t.position(),ref)
            count+=1
    print(f"GT911 and EP0: {count} strokes, both ordinary and deferred dispatch OK")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    args = parser.parse_args()
    t = Surface(OUT.read_bytes())
    direction(t,args.matrix)
    special(t)
    markers(t)
    left_targets(t,args.matrix)
    empty_and_cancel(t)
    native_return(t)
    stationary(t)
    readouts(OUT.read_bytes(),args.matrix)
    transport(t,args.matrix)
