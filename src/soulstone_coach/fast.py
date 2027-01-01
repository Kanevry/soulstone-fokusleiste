"""Bounded OCR memoization. No pixel buffers or persistent cache."""
from collections import OrderedDict
from hashlib import sha256


class MemoOCR:
    def __init__(self,ocr,limit=96):
        self.ocr=ocr
        self.limit=limit
        self.cache=OrderedDict()
        self.misses=self.hits=0

    def words(self,image,mode=11):
        # Match exactly the input seen by Tesseract, including dimensions.
        key=(image.size,mode,sha256(image.convert("L").tobytes()).digest())
        if key in self.cache:
            self.hits+=1
            self.cache.move_to_end(key)
            return self.cache[key]
        self.misses+=1
        words=self.ocr.words(image,mode)
        self.cache[key]=words
        if len(self.cache)>self.limit:
            self.cache.popitem(last=False)
        return words


def decisive(pick,titles,details):
    """An unreadable separator between two verified stats is harmless."""
    import re
    def clear(detail):
        if "?" not in detail:
            return True
        tail=detail.rsplit(":",1)[-1]
        return bool(re.fullmatch(r"\s*[+]\d+%?\s+\?\s+[+]\d+%?\s*",tail))
    return (len(titles)==3 and all(titles) and pick not in ("No recommendation", "Keine Empfehlung")
            and all(clear(s) for s in details))


def intersects(x,y,w,h):
    return y<730 and y+h>328 and any(x<a+250 and x+w>a-250 for a in (712,1280,1848))


def damage_source(pixels):
    """Use only the observer's existing connection and pinned drawable."""
    import ctypes as c
    import select
    import time
    from watch import bind, P, I, U, current_wid
    wid = current_wid()
    if not wid:
        return None

    class Rect(c.Structure):
        _fields_=[("x",c.c_short),("y",c.c_short),("width",c.c_ushort),("height",c.c_ushort)]

    class Event(c.Structure):
        _fields_=[("type",I),("serial",U),("sent",I),("display",P),("drawable",U),
                  ("damage",U),("level",I),("more",I),("timestamp",U),("area",Rect),
                  ("geometry",Rect),("padding",U*24)]

    x=c.CDLL("libX11.so.6")
    damage=c.CDLL("libXdamage.so.1")
    d=pixels.d
    base,error=I(),I()
    query=bind(damage,"XDamageQueryExtension",I,P,P,P)
    if not query(d,c.byref(base),c.byref(error)):
        return None
    pending=bind(x,"XPending",I,P)
    next_event=bind(x,"XNextEvent",I,P,P)
    fd=bind(x,"XConnectionNumber",I,P)(d)
    pixels.failed=False
    handle=bind(damage,"XDamageCreate",U,P,U,I)(d,wid,0)
    pixels.sync(d,0)
    if pixels.failed or not handle:
        return None
    event=Event()
    def wait(captured):
        # Drop stale events and batch redraws. Continuous full-window updates
        # are not evidence of menu changes. Keep the 1 Hz budget there.
        deadline=captured+1
        partial=full=False
        while True:
            for _ in range(256):
                if not pending(d):
                    break
                next_event(d,c.byref(event))
                if event.type!=base.value or event.drawable!=wid or event.damage!=handle:
                    continue
                a=event.area
                if not intersects(a.x,a.y,a.width,a.height):
                    continue
                if a.width>=2500 and a.height>=1400:
                    full=True
                else:
                    partial=True
            if full:
                time.sleep(max(0,deadline-time.monotonic()))
                return "full"
            if partial:
                time.sleep(max(0,captured+.25-time.monotonic()))
                return "partial"
            delay=deadline-time.monotonic()
            if delay<=0 or not select.select([fd],[],[],delay)[0]:
                return "timer"
    return wait
