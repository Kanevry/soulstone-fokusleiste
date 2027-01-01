"""Experimental, offline-only foreground lookup. No input or observer hooks."""
from hashlib import sha256
import re
from time import monotonic

from fastvision import FastVision

# Only the dark synthetic background range is discarded. Keep exact intensities,
# full width and all vertical offsets, including isolated minus strokes.
INK = [0 if i < 48 else i for i in range(256)]
TITLE = (500,54)
BODY = (490,348)


def features(image,mode):
    if (image.size,mode) not in ((TITLE,7),(BODY,6)):
        return None
    ink=image.convert("L").point(INK)
    if ink.getextrema()[1]<200:
        return None
    _,rows=ink.getprojection()
    bands=[]
    for y,present in enumerate(rows):
        if not present:
            continue
        if not bands or y-bands[-1][1]>3:
            bands.append([y,y])
        else:
            bands[-1][1]=y
    if not bands or len(bands)>2 or any(b-a<8 or b-a>42 for a,b in bands):
        return None
    if mode==7:
        if len(bands)!=1:
            return None
        return ("title",sha256(ink.tobytes()).digest())
    # Last line includes the complete signed value. If a target is on that
    # same line it is covered too. Never assemble text from different hits.
    cut=bands[-1][0]
    target=sha256(ink.crop((0,0,image.width,cut)).tobytes()).digest()
    value=sha256(ink.crop((0,cut,image.width,image.height)).tobytes()).digest()
    return ("detail",cut,target,value)


class Foreground(FastVision):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.feature_seconds=0
        self.title_hits=self.detail_hits=0

    def words(self,image,mode=11):
        start=monotonic()
        key=features(image,mode)
        self.feature_seconds+=monotonic()-start
        if key is not None and key in self.cache:
            self.hits+=1
            if mode==7:
                self.title_hits+=1
            else:
                self.detail_hits+=1
            self.cache.move_to_end(key)
            return list(self.cache[key])
        self.misses+=1
        words=self.ocr.words(image,mode)
        if key is None or self.limit<=0 or not self._trusted(image.size,words):
            return words
        if mode==6 and not any(y>=key[1]-3 and re.fullmatch(r"[+-]\d+%?",w)
                               for _,y,_,w in words):
            return words
        self.cache[key]=tuple(words)
        if len(self.cache)>self.limit:
            self.cache.popitem(last=False)
        return words
