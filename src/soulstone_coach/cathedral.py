"""One Cathedral round. No previous inventory or inferred ownership."""
from dataclasses import replace
import re
from engine import Card, Engine
from ranking import POS


def slots(icons):
    if len(icons)!=6:
        return None
    count=0
    for index,icon in enumerate(icons):
        if not icon:
            return None
        # The three empty slots measured at 0:32 had RGB range 24..37, mean 30.
        if min(icon)>=22 and max(icon)<=39 and 28<=sum(icon)/len(icon)<=32:
            continue
        # A skill on cooldown measured only 33 mean but still had 184 contrast.
        contrast=max(icon)-min(icon)
        if count!=index or contrast<65 or (sum(icon)<35*len(icon) and contrast<130 and (contrast<95 or sum(v>65 for v in icon)<16)):
            return None
        for other in icons[:count]:
            if sum(abs(i-j) for i,j in zip(icon,other))<12*len(icon):
                return None
        count+=1
    return count


class InitialStat(str):
    """Only assigned to a complete line with an empty previous-value column."""


_CHECK_LINE_LABELS = {
    "Merciless": ("Critical Damage",),
    "Expansive": ("Area Modifier", "Area"),
    "Agile": ("Movement Speed",),
    "Behemoth": ("Max Health",),
    "Resilient": ("Armor Power", "Armor"),
    "Relentless": ("Cast Frequency",),
    "Powerful Strikes": ("Damage Modifier", "Damage"),
    "Indomitable": ("Block Power",),
    "Lethality": ("Critical Chance", "Critical Strike Chance", "Critical Hit Chance"),
    "Multi Cast": ("Multi Cast Chance", "Multicast Chance"),
    "Damage Increase": ("Damage Modifier",),
    "Bloodshed": ("Total Damage",),
}


def check_line(ocr,block,words,name,desc):
    labels=_CHECK_LINE_LABELS.get(name)
    if not labels or not words:
        return desc
    x,y,_,v=words[-1]
    label,sep,tail=desc.rpartition(":")
    if not sep or not any(label.endswith(s) for s in labels) or not 410<=x<485 or not 17<=y<=318 or tail.strip()!=v:
        return desc
    if name=="Bloodshed":
        if not re.fullmatch(r"\d+",v) or not re.search(r"Chance:\s*\d+%",label):
            return desc
        prefix=re.sub(r"Chance:\s*\d+%","",label)
        if re.search(r"[+%0-9]",prefix):
            return desc
    else:
        if not re.fullmatch(r"\+\d+%?",v) or re.search(r"[?+%0-9]",label):
            return desc
    strip=block.crop((205,y-17,490,y+30))
    if strip.crop((0,10,x-215,37)).convert("L").getextrema()[1]>140:
        return desc
    retry=ocr.words(strip.resize((570,94)),7)
    if len(retry)==1 and retry[0][2]>=85 and retry[0][3]==v and words[-1][2]>=85:
        return InitialStat(desc)
    return desc


def split_stat(ocr,block,words,desc):
    """Retry separated endpoints only when the original OCR saw both signs."""
    label,sep,tail=desc.rpartition(":")
    if words and words[-1][1]>318 and words[-1][3]==">" and tail.endswith(" >"):
        words=words[:-1]
    if not sep or "?" not in tail or len(words)<2:
        return desc
    (x,y,_,a),(right,dy,_,b)=words[-2:]
    match=re.fullmatch(r"(\+\d+%)[>»›→]",a)
    if not (match and re.fullmatch(r"\+\d+%",b) and 315<=x<right<=435
            and abs(y-dy)<=3 and 50<=right-x<=84 and 15<=y<=318):
        return desc
    for start,end,expected in ((x-8,right-18,match[1]),(right-8,490,b)):
        crop=block.crop((start,y-15,end,y+30))
        retry=ocr.words(crop.resize((160,96)),7)
        if len(retry)!=1 or retry[0][2]<85 or retry[0][3]!=expected:
            return desc
    return label+": "+match[1]+" → "+b


def single_stat(ocr,block,words,desc):
    label,sep,tail=desc.rpartition(":")
    if words and sep and tail.strip()=="?" and label.endswith("Max Health") and re.fullmatch(r"\+\d+",words[-1][3]):
        x,y,_,expected=words[-1]
        if x>=435 and 14<=y<=322:
            for start in (417,432):
                retry=ocr.words(block.crop((start,y-14,490,y+26)).resize((150,80)),7)
                if len(retry)!=1 or retry[0][2]<85 or retry[0][3]!=expected:
                    return desc
            return label+": "+expected
    if not words or not sep or not re.fullmatch(r" \? \+\d+%",tail):
        return desc
    y=max(w[1] for w in words)
    # Include the entire numerical column, never just the right endpoint.
    for offset in (16,13):
        strip=block.crop((213,y-offset,490,y-offset+54))
        retry=ocr.words(strip.resize((554,108)),7)
        if len(retry)!=1 or retry[0][2]<85 or retry[0][3]!=tail.split()[-1]:
            return desc
    return label+": "+tail.split()[-1]


class RunStatTracker:
    """Cumulative passive stat tracker per run/cycle for deterministic delta recovery.

    Never guesses from unknown history: only resolves missing old values against
    previously verified baselines (from InitialStat, clean old->new transitions,
    or confirmed picks in the current cycle).
    """

    def __init__(self):
        self.values={}
        self.uncertain=set()

    def reset(self):
        self.values.clear()
        self.uncertain.clear()

    def observe_initial(self,name,targets=()):
        key=(name,tuple(targets))
        if key not in self.values and key not in self.uncertain:
            self.values[key]=0

    def observe_transition(self,name,old_val,new_val,targets=()):
        if isinstance(old_val,int) and isinstance(new_val,int) and 0<=old_val<new_val:
            key=(name,tuple(targets))
            self.values[key]=old_val
            self.uncertain.discard(key)

    def record_pick(self,name,delta=None,new_val=None,targets=()):
        key=(name,tuple(targets))
        if isinstance(new_val,int) and new_val>=0:
            self.values[key]=new_val
            self.uncertain.discard(key)
        elif key in self.values and key not in self.uncertain and isinstance(delta,int) and delta>0:
            self.values[key]=self.values[key]+delta
        else:
            self.values.pop(key,None)
            self.uncertain.add(key)

    def resolve_delta(self,name,observed_new,targets=()):
        key=(name,tuple(targets))
        if key in self.uncertain or key not in self.values:
            return None
        prev=self.values[key]
        if isinstance(observed_new,int) and observed_new>prev:
            delta=observed_new-prev
            if 0<delta<=200:
                return prev,delta
        return None


_INTEGER_STATS=frozenset({"Behemoth","Resilient","Indomitable"})
_TRACKABLE_GLOBAL=frozenset({
    "Behemoth","Resilient","Relentless","Merciless","Expansive",
    "Agile","Multi Cast","Lethality","Powerful Strikes","Indomitable",
})


class CathedralEngine(Engine):
    def __init__(self,snapshot):
        super().__init__(snapshot)
        self.first_owned=set()
        self.stats=RunStatTracker()

    def reset(self):
        from active_titles import active_title
        self.active_title=active_title
        self.first_owned=set()
        self.stats=RunStatTracker()
        # The present run's two starting skills were named on the frontal
        # upgrade. The third was independently confirmed at level four.
        self.build=replace(self.build,bar=("explosive_arrows","cluster_bomb","storm_of_arrows"),
                           low=False,passive=False)

    def mark_initial(self,name,targets=()):
        self.first_owned.add(name)
        self.stats.observe_initial(name,targets)

    def record_choice(self,name,delta=None,new_val=None,targets=()):
        self.first_owned.discard(name)
        self.stats.record_pick(name,delta=delta,new_val=new_val,targets=targets)

    def observe_offer(self,names,details):
        for name,desc in zip(names,details):
            if not name or name not in self.rules or not isinstance(desc,str):
                continue
            if isinstance(desc,InitialStat):
                self.mark_initial(name)
                continue
            _,sep,tail=desc.rpartition(":")
            if not sep or "?" in tail:
                continue
            unit="" if name in _INTEGER_STATS else "%"
            pattern=r"\+(\d+)" if not unit else r"\+(\d+)%"
            nums=re.findall(pattern,tail)
            if len(nums)==2:
                old_val,new_val=int(nums[0]),int(nums[1])
                if old_val<new_val:
                    targets=tuple(dict.fromkeys(
                        self.by_name[self.aliases[m[0].casefold()]]["id"]
                        for m in self.pattern.finditer(desc)))
                    self.first_owned.discard(name)
                    self.stats.observe_transition(name,old_val,new_val,targets)

    def title(self,words):
        if not words or any(w[2]<85 for w in words):
            return None
        text=" ".join(w[3] for w in sorted(words))
        name=self.active_title(text) or (text if text in ("Chaos Golem","Build Ballista","Combustion") else None)
        if not name or name in self.by_name:
            return name if name in self.active else None
        ident="active:"+name
        self.active.add(name)
        self.aliases[name.casefold()]=name
        self.cards[ident]=self.by_name[name]=dict(id=ident,name=name,kind="active",
                tags="active",target="bar",effect="Aktiver Skill")
        return name

    def _resolve_tracked(self,name,desc,build):
        if name=="Bloodshed" or name not in self.rules:
            return None
        label,sep,tail=desc.rpartition(":")
        if not sep:
            return None
        unit="" if name in _INTEGER_STATS else "%"
        val_re=r"\+(\d+)" if not unit else r"\+(\d+)%"
        cleaned=tail.strip().replace("−","-")
        found=re.findall(val_re,cleaned)
        if len(found)!=1:
            return None
        # Reject any extra digits (e.g. garbled unsigned old value like "2% +20%").
        if re.search(r"\d",re.sub(val_re,"",cleaned)):
            return None
        observed_new=int(found[0])
        targets=tuple(dict.fromkeys(
            self.by_name[self.aliases[m[0].casefold()]]["id"]
            for m in self.pattern.finditer(desc)))
        if name in _TRACKABLE_GLOBAL and targets:
            return None
        resolved=self.stats.resolve_delta(name,observed_new,targets)
        if resolved is None:
            return None
        prev,delta=resolved
        suffix=" Pkt." if unit else ""
        effect=f"{prev} → {observed_new}{unit} ({delta:+}{suffix})"
        return Card(self.by_name[name]["id"],"passive",targets,delta,effect)

    def parse(self,name,desc,build):
        from initial_values import parse_initial
        extra=parse_initial(name,desc) if name in self.rules else None
        if name=="Nature's Guardian" and desc=="Common Power Reduces the time necessary to tame panthers. Time: -10%":
            return Card("nature_s_guardian","passive",delta=-10,effect="Zähmzeit −10%")
        if name in self.rules:
            is_initial=isinstance(desc,InitialStat)
            numbers=re.findall(r"[+−-]\d+%?",desc)
            if is_initial:
                if extra:
                    if any(t not in self.active for t in extra["targets"]):
                        return Card("","unknown")
                    return Card(self.by_name[name]["id"],"passive",
                                tuple(self.by_name[t]["id"] for t in extra["targets"]),
                                extra["chance"] if name=="Bloodshed" else extra["delta"],extra["effect"])
                if name in _TRACKABLE_GLOBAL:
                    return super().parse(name,desc,build)
            if extra and name in self.first_owned:
                if any(t not in self.active for t in extra["targets"]):
                    return Card("","unknown")
                return Card(self.by_name[name]["id"],"passive",
                            tuple(self.by_name[t]["id"] for t in extra["targets"]),
                            extra["chance"] if name=="Bloodshed" else extra["delta"],extra["effect"])
            if len(numbers)==1:
                tracked=self._resolve_tracked(name,desc,build)
                if tracked is not None:
                    return tracked
            if extra and name not in self.first_owned and not is_initial:
                return Card(self.by_name[name]["id"],"passive")
            if not extra and (name=="Bloodshed" or len(numbers)<2):
                return Card(self.by_name[name]["id"],"passive")
        if not extra:
            return super().parse(name,desc,build)
        if any(t not in self.active for t in extra["targets"]):
            return Card("","unknown")
        return Card(self.by_name[name]["id"],"passive",
                    tuple(self.by_name[t]["id"] for t in extra["targets"]),
                    extra["chance"] if name=="Bloodshed" else extra["delta"],extra["effect"])

    def rank(self,names,details,texts,passive=False,low=False):
        if len(names)==3 and set(names)=={"Touch of Wrath","Touch of Decadence","Touch of Evil"}:
            values={"Touch of Wrath":(-20,"−20 Rüstung, +30% Frequenz"),
                    "Touch of Decadence":(40,"+40% Bewegung"),
                    "Touch of Evil":(26,"+26% Schaden")}
            rows=[dict(name=n,target="",active=False,delta=values[n][0],effect=values[n][1],
                       score=1 if n=="Touch of Evil" else 0,why="Schaden ohne Rüstungsverlust") for n in names]
            idx=names.index("Touch of Evil")
            return POS[idx]+" · Touch of Evil",idx,rows[idx]["why"],list(names),rows
        result=super().rank(names,details,texts,passive,low)
        self.observe_offer(names,details)
        return result

    def choose(self,build,cards):
        cards=tuple(cards)
        result=super().choose(build,cards)
        if (len(cards)!=3 or len({c.id for c in cards})!=3 or len(build.bar)>=6
                or any(c.kind!="active" or c.id in build.bar for c in cards)):
            return result
        order=(*build.desired,"chromatic_bolt","ricochet_shot","rain_of_arrows","spread_shot",
               "bladed_chakram","arctic_shot","noxious_shot","active:Infected Shot","active:Build Ballista","active:Bombardment","shoot")
        _,_,_,labels,rows=result
        for ident in order:
            for i,card in enumerate(cards):
                if card.id==ident:
                    rows[i].update(score=96,why="Freier Platz · Bogenpriorität")
                    return POS[i]+" · "+labels[i],i,rows[i]["why"],labels,rows
        return result


_EVIL_RE=re.compile(r"Damage Modifier:\s*\+(\d+)%$")
_DECADENCE_RE=re.compile(r"Movement Speed:\s*\+(\d+)%$")
_WRATH_FREQ_RE=re.compile(r"Cast Frequency:\s*\+(\d+)%$")
_WRATH_ARMOR_RE=re.compile(r"^[-−]\d+$")


def cycle_powers(ocr,frame,centers):
    """Verify the Cathedral cycle trio dynamically via title + sign/number patterns."""
    result=[]
    for x in centers:
        words=ocr.words(frame.crop((x-255,85,x+255,420)),6)
        body=" ".join(w for _,_,q,w in words if q>=85)
        if "Unholy Power" not in body or "between cycles" not in body:
            return None
        evil=_EVIL_RE.search(body)
        decadence=_DECADENCE_RE.search(body)
        wrath=_WRATH_FREQ_RE.search(body)
        if evil and int(evil[1])>0:
            key,width="Evil",210
        elif decadence and int(decadence[1])>0:
            key,width="Decadence",265
        elif wrath and int(wrath[1])>0 and "Armor Power:" in body:
            labels=ocr.words(frame.crop((x+148,221,x+249,267)).resize((224,92)),7)
            if len(labels)!=1 or labels[0][2]<85 or not _WRATH_ARMOR_RE.fullmatch(labels[0][3]):
                return None
            key,width="Wrath",210
        else:
            return None
        crop=frame.crop((x-width,28,x+width,82))
        title=ocr.words(crop.resize((375,41)) if width==265 else crop,7)
        if ("Touch of" not in " ".join(w for _,_,_,w in title)
                or not any(w==key and q>=85 for _,_,q,w in title)):
            return None
        result.append("Touch of "+key)
    return result if len(set(result))==3 else None
