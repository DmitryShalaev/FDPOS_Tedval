"""Visible channel tags on the ARM framebuffer and contacts through the real poll path.

Use --matrix for the dense cursor/Math/Zoom and GT911/EP0 cross-product.
No USB device is opened. Both input paths run inside the Cortex-A7 guest.
"""
import argparse
from itertools import product

from plus.armtest import BASE, SYS
from plus.cursor_cards_test import MATH, M_ZERO, SIZE, STRIDE, VRAM, bench
from plus.gesture_test import HIDDEN, STEP, Surface
from plus.lab import p
from plus.meter_touch_test import ACCEPTED
from plus.paths import OUT

COLORS = (0xFFE0, 0x07FF)
IDS = [*range(1,13), *range(-1,-13,-1), *range(13,25)]


def setup(t, first, second, zoom, axes, math, clock, x1, side=0, rows=False):
    for ch,y in enumerate((first,second)):
        t.w(SYS+0x60+192*ch, "i", 550-y)
    t.w(SYS+0x664, "B", side)
    t.w(SYS+0x2AA, "B", zoom)
    t.w(SYS+0x580, "B", 1)
    t.w(SYS+0x590, "Q", STEP)
    t.w(SYS+0x5A0, "Q", STEP//2)
    t.w(SYS+0x570, "qq", (clock-475)*STEP, (clock-475)*STEP//2)
    t.w(SYS+0x802, "BB", axes&1, axes>>1)
    t.w(SYS+0x808, "4i", x1,760,125,377)
    t.w(MATH, "B", bool(math))
    t.w(M_ZERO, "i", math or 301)
    t.w(0x40018798, "B", 3 if x1<20 else 0)
    t.w(SYS+0x29, "B", 0)
    t.w(SYS+0x880, "24h", *(IDS[:24] if rows else [0]*24))
    t.w(0x40052CB8, "36b", *(IDS if rows else [0]*36))


def pane(y, view):
    # Independent reference, derived from the standard 950 x 503 plot.
    return (min(543,max(56,y)),min(207,max(56,48+(y-47)//3)),
            min(543,max(224,216+2*(y-47)//3)))[view]


def pixels(full):
    t = bench()
    t.w(MATH, "B", 1)
    t.run(0x1D6D0)
    t.run(0x529F0)
    t.w(p["rfOptions"], "I", 15)
    blank = bytes(SIZE)
    checks=0

    def snapshot():
        return memoryview(t.m.mem_read(VRAM,SIZE)).cast("H")

    def paint(c):
        nonlocal checks
        a,b,zoom,axes,math,clock,h1,side,rows = c
        setup(t,*c)
        t.m.mem_write(VRAM,blank)
        t.run(0x6DE90)
        t.run(0x3117C)
        if rows:
            t.run(0x1DA44)
        if axes:
            t.run(0x31794)
        before=snapshot()
        t.run(p["renderFrame"]-BASE)
        after=snapshot()
        # A visible M, H, cursor head and native readings must remain
        # intact. The dashed cursor line may cross a number.
        for y in range(49,551):
            start=y*STRIDE
            if axes:
                assert after[start+20:start+146]==before[start+20:start+146], (c,y)
            for x in range(1,20):
                i=start+x
                if before[i] not in (0,0x8C51,*COLORS):
                    assert after[i]==before[i], (c,x,y,hex(before[i]),hex(after[i]))
        for view in range(zoom,2*zoom+1):
            ys=[pane(k,view) for k in (a,b)]
            if abs(ys[0]-ys[1])>(12 if view==1 else 14):continue
            # A real, legible coloured edge means at least seven contiguous
            # scan lines. Infer the order solely from guest pixels.
            first=max((49,49,217)[view],min(ys)-64)
            last=min((550,214,550)[view],max(ys)+64)
            def band(color):
                start,maximum = first, (0,0)
                for y in range(first,last+1):
                    # A clipped fragment behind an H1/H2 triangle is not a full tab.
                    if after[y*STRIDE+1]!=color or after[y*STRIDE+(8 if view==1 else 11)]!=color:
                        start=y+1
                    elif y-start+1>maximum[0]:
                        maximum=(y-start+1,start)
                n,start=maximum
                assert n>=7, (c,view,ys,hex(color),maximum)
                assert any(after[j*STRIDE+x]==0 for j in range(start,start+n)
                           for x in range(2,10)), ("missing digit",c,view)
                return start
            y1,y2 = map(band,COLORS)
            assert (y1<y2)==(ys[0]<=ys[1]), (c,view,y1,y2,ys)
            if not math and min(ys)>260 and max(ys)<500 and view!=1:
                for ch,y in enumerate(ys):
                    expected=ch if ys[0]!=ys[1] else side
                    assert after[y*STRIDE+19]==COLORS[expected], ("zero",c,view,y)
            checks+=1

    for d,sel in product(range(-8,9),range(2)):
        paint((402,402+d,0,0,0,475,190,sel,False))
    for zoom,axes,y in product(range(2), (0,1,2,3) if full else (3,), (56,299,402,543)):
        for dy in (-8,-1,0,1,8) if full else (0,):
            paint((y,y+dy,zoom,axes,y,4 if y<100 else 475,10 if y<100 else 190,dy&1,True))
    for y,zoom in product((56,70,402,543),range(2)):
        paint((y,y,zoom,3,y+11,4,10,0,True))
    # No extra coloured ink when one channel is hidden, disabled,
    # separated or when the XY renderer owns the grid.
    setup(t,299,299,0,0,0,475,190)
    for addr,fmt,off,on in ((HIDDEN,"B",1,0),(SYS+0x102,"B",0,1),
                            (SYS+0x652,"B",1,0),(SYS+0x120,"i",100,251)):
        t.w(addr,fmt,off)
        t.m.mem_write(VRAM,blank)
        t.run(0x6DE90)
        before=snapshot()
        t.run(p["renderFrame"]-BASE)
        after=snapshot()
        assert all(before[y*STRIDE+1:y*STRIDE+20]==after[y*STRIDE+1:y*STRIDE+20]
                   for y in range(220,500)), (hex(addr),off)
        t.w(addr,fmt,on)
    print(f"ARM: {checks} channel pairs, hue, digit, true tip, H/M, cursor and native rows OK")


def touch(full):
    t=Surface(OUT.read_bytes())
    t.w(p["loaded"], "I", 1)
    t.w(0x40095498, "I", VRAM)
    count=0

    def paint():
        t.call(p["renderFrame"]-BASE)

    def send(event,x,y,ep0=False,deferred=False):
        if ep0: assert t.usb(event,(x,y),24)==ACCEPTED
        t.frame(None if ep0 or event==2 else (x,y),24,deferred)

    def start(y,dy=0,zoom=0,axes=0,math=0,clock=475,h1=190,side=0,fine=False,stop=0):
        t.grid(split=zoom)
        t.start(fine)
        t.w(SYS+0x3C,"B",stop)
        setup(t,y,y+dy,zoom,axes,math,clock,h1,side)
        t.w(SYS+0x27C,"B",side)
        paint()

    def move(x,y,ch,view=0,fine=False,ep0=False,deferred=False):
        nonlocal count
        before=t.position()
        m=t.r(M_ZERO,"i")
        send(0,x,y,ep0,deferred)
        assert t.position()==before
        for delta in (24,-24,0):
            ref=list(before)
            displacement=int(delta*(1,3,1.5)[view])
            if fine: displacement=int(displacement/10)
            ref[2+ch]-=displacement
            if t.r(SYS+0x27C,"B")==ch and view!=2:ref[4]-=displacement
            send(1,143 if delta else x,y+delta,ep0,deferred)
            assert t.position()==tuple(ref), (x,y,ch,view,delta,t.position(),ref)
            assert t.r(M_ZERO,"i")==m
            if delta==24:paint() # the displayed pair has separated during drag
        send(2,x,y,ep0,deferred)
        assert t.position()==before and not t.taps and not t.r(0x42E61FF8,"B")
        count+=1
        paint()

    for dy in range(-8,9):
        for selected in range(2):
            start(402,dy,side=selected,stop=selected)
            mid=402+dy//2
            for y in (mid-6,mid,mid+6):
                d1,d2=abs(y-402),abs(y-402-dy)
                winner=(int(y>402) if not dy and y!=402 else
                        selected if d1==d2 else int(d2<d1))
                move(7,y,winner)
            for y in (mid-1,mid+1):
                move(63,y,int(y>mid)^(dy<0))

    for view,ep0,delayed,fine in product(range(3),range(2),range(2),range(2) if full else (0,)):
        start(402,zoom=bool(view),axes=3,math=402,fine=fine,stop=delayed)
        row=pane(402,view)
        for ch,dy in ((0,-15),(1,15)):
            move(6,row+dy,ch,view,fine,ep0,delayed)
    start(402,math=402,axes=3)
    send(0,7,402);send(1,95,425);send(2,95,425)
    assert t.r(M_ZERO,"i")==425 and t.position()[2:4]==(148,148)
    start(56,clock=4)
    initial=t.position()
    send(0,7,56);send(1,57,98);send(2,57,98)
    assert t.position()==(initial[0]+50*STEP,*initial[1:])
    for zoom,which,dy,x in product((0,1),(0,1),(0,11),(2,10,18)):
        start(56,zoom=zoom,axes=3,math=56+dy,h1=10)
        if which:
            t.w(SYS+0x808,"2i",760,10)
            paint()
        initial=t.position()
        radius=t.r(0x42E6899C,"I")
        y=224 if zoom else 56
        send(0,x,y);send(1,x+80,y+26);send(2,x+80,y+26)
        assert t.r(SYS+0x808+4*which,"i")==90, (zoom,which,dy,x)
        assert t.position()==initial and t.r(M_ZERO,"i")==56+dy
        assert t.r(0x42E6899C,"I")==radius
    start(402)
    for x,y in ((7,396),(7,411)):
        old=t.position()
        send(0,x,y);send(2,x,y)
        assert t.position()==old and not t.taps
        send(0,x,y)
        t.frame((1025,601),24)
        t.frame(None,24)
        assert t.position()==old and not t.taps and not t.r(0x42E61FF8,"B")
    print(f"GT911/EP0: {count} vertical reversals, ties, trigger, Zoom, priority, tap and cancel OK")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", action="store_true")
    options=parser.parse_args()
    pixels(options.matrix)
    touch(options.matrix)
