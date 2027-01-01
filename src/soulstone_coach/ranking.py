"""Pure decision functions. No capture, file access or agent calls."""
import re
from catalog import STAT_LABELS

SLOTS = ("Explosive Arrows","Cluster Bomb","Ricochet Shot","Frag Shot","Bladed Chakram","Split Shot","Sniper Shot")
GOALS = ("Split Shot","Sniper Shot")
ACTIVE = SLOTS + ("Arcane Explosion","Demolish","Fire Wall","Shockwave Totem","Arctic Shot",
    "Blizzard","Frost Bolt","Frozen Salvo","Noxious Shot","Obscure Arrow","Pestilence",
    "Poison Bolt","Poison Cloud","Rain of Arrows","Shoot","Spread Shot","Venomous Volley",
    "Void","Void Trap","Chromatic Bolt","Subdue","Storm of Arrows","Shadow Orb","Bladestorm",
    "Chaos Totem","Call Lightning","Chaos Bolt","Rupture","Death Vortex","Chaotic Missile",
    "Shadow Nova","Lightning Bolt","Sinister Strike","Skeletal Archers","Putrid Hounds","Flamethrower")
# Relative priorities for this six-slot run only.
RULES = {
    "Lethality": (81,"Mehr kritische Treffer mit allen Angriffen"),
    "Critical Chance": (81,"Mehr kritische Treffer"),
    "Multi Cast": (79,"Zusätzliche Treffer ohne längere Wartezeit"),
    "Magnetic": (76,"Mehr Erfahrung bringt früher neue Stufen"),
    "Attack Speed": (68,"Häufigere Treffer mit dem Zielskill"),
    "Relentless": (71,"Kürzere Pausen zwischen Angriffen"),
    "Cast Frequency": (71,"Häufiger angreifen"),
    "Critical Damage": (60,"Stärkere kritische Treffer"),
    "Merciless": (60,"Stärkere kritische Treffer"),
    "Damage Increase": (57,"Mehr Schaden mit dem Zielskill"),
    "Infused Gunpowder": (58,"Stärkt Angriffe ohne Bomben"),
    "Reinforced Projectiles": (52,"Stärkt Angriffe ohne Projektiltyp"),
    "Powerful Strikes": (49,"Mehr Schaden für alle Angriffe"),
    "Area of Effect": (53,"Größere Trefferfläche mit dem Zielskill"),
    "Agile": (45,"Mehr Tempo zum Ausweichen"),
    "Expansive": (54,"Größere Projektile treffen mehr Gegner"),
    "Leviathan": (31,"Mehr Schaden kostet Bewegungstempo"),
    "Behemoth": (32,"Mehr maximale Lebenspunkte"),
    "Resilient": (34,"Mehr Schutz bei Treffern"),
    "Indomitable": (28,"Blocken schützt bei einzelnen Treffern"),
    "Bloodshed": (25,"Blutung ist hier zweitrangig"),
    "Nature's Guardian": (15,"Schneller zähmen hilft dem Bogen wenig"),
}
KNOWN = {n.casefold():n for n in (*ACTIVE,*RULES)}
POS = ("Links","Mitte","Rechts")


def change(nums, unit="%"):
    if not nums:
        return "unklar", None
    if len(nums)>2:
        return "Δ unklar", None
    if len(nums)==1:
        return nums[0]+unit, int(nums[0])
    old,new=map(int,nums[-2:])
    return f"{old} → {new}{unit} ({new-old:+}"+(" Pkt." if unit else "")+")", new-old


def row(name,desc,text,owned=SLOTS[:5],rules=RULES,parse_only=False):
    skills=[s for s in SLOTS if s in desc]
    target=", ".join(skills)
    result=dict(name=name or (text+" ?" if text else "Unklar"),target=target,
                effect="unklar",why="Erkennung prüfen",score=None,active=False)
    if name in ACTIVE:
        result.update(effect="Aktiver Angriff",active=True,score=0,why="Alle sechs Plätze belegt")
        if name in GOALS and name not in owned:
            result.update(score=95,why="Zielskill · Tausch vor Auswahl prüfen")
        return result
    if name not in rules:
        return result
    score,why=rules[name]
    desc=desc.replace("−","-")
    desc=re.sub(r"([+-])\s+(?=\d)",r"\1",desc)
    desc=re.sub(r"(\d+%?)\s*(?:→|»|->|›)\s*(?=\d)",r"\1 +",desc)
    nums=re.findall(r"([+-]\d+)%",desc)
    if name=="Nature's Guardian":
        label,_,tail=desc.rpartition(":")
        if (not any(label.casefold().endswith(s) for s in STAT_LABELS[name])
                or not re.fullmatch(r"\s*-\d+%\s*",tail) or len(nums)!=1):
            return result
    if name in ("Behemoth","Resilient","Indomitable"):
        effect,delta=change(re.findall(r"([+-]\d+)",desc),"")
    elif name=="Magnetic":
        if len(nums)==4:
            xp,delta=change(nums[:2])
            pickup,_=change(nums[2:])
        elif "Pick Up Area:" in desc:
            left,right=desc.split("Pick Up Area:",1)
            def part(value):
                values=re.findall(r"([+-]\d+)%",value)
                shown,d=change(values)
                return (shown+" · Δ unklar",None) if len(values)==1 else (shown,d)
            xp,delta=part(left)
            pickup,_=part(right)
        else:
            return result
        effect=f"XP {xp} · Radius {pickup}"
    elif name=="Bloodshed":
        match=re.search(r"Chance:\s*(\d+)%",desc)
        if not match:
            return result
        effect,delta=match[1]+"% Chance",int(match[1])
    elif name=="Leviathan":
        effect,delta=change([n for n in nums if n.startswith("+")])
        slow,_=change([n for n in nums if n.startswith("-")])
        effect+=" Schaden · "+slow+" Tempo"
    else:
        effect,delta=change(nums)
    if name not in ("Leviathan","Magnetic","Bloodshed") and delta is not None and "→" not in effect and re.search(r"[?→»›]|->",desc.rsplit(":",1)[-1]):
        delta=None
        if name in ("Behemoth","Resilient","Indomitable"):
            delta=1  # fixed priority only, never scale an unknown change
        effect="Stand "+effect+" · Δ unklar"
    result.update(effect=effect,why=why)
    if parse_only:
        result.update(delta=delta)
        return result
    if delta is None or (delta<=0 and name!="Nature's Guardian"):
        return result
    if name in ("Area of Effect","Attack Speed","Damage Increase","Infused Gunpowder","Reinforced Projectiles") and not skills:
        return result
    return priority(result,score,why,skills,delta)


def priority(result,score,why,skills,delta):
    name,target=result["name"],result["target"]
    if name=="Damage Increase" and len(skills)>=4 and delta>=30:
        score,why=99,"Vier Angriffe profitieren zugleich"
    elif name=="Multi Cast" and len(skills)>=4 and delta>=24:
        score,why=101,"Mehrfachtreffer für vier Angriffe"
    elif name=="Multi Cast" and delta>=60 and skills:
        score,why=96,"Hohe Chance auf zusätzliche Treffer"
    elif name=="Attack Speed" and delta>=20 and target in ("Frag Shot","Ricochet Shot"):
        score=85
    elif name=="Infused Gunpowder" and len(skills)>=3:
        score=83
    elif name=="Multi Cast" and not skills and delta>=8:
        score,why=84,"Alle sechs Angriffe können mehrfach auslösen"
    elif name=="Lethality" and delta>=8:
        score=86
    elif name=="Powerful Strikes" and delta==10:
        score=75
    result.update(score=score,why=why)
    return result


def rank(names,details,texts,passive=False,low=False,owned=SLOTS[:5]):
    rows=[row(*args,owned=owned) for args in zip(names,details,texts)]
    for r in rows:
        if low and r["name"]=="Agile" and r["score"]:
            r.update(score=105,why="HP vermutlich niedrig · Tempo zum Ausweichen bei Bossdruck")
    labels=[" · ".join(filter(None,[r["name"],"" if r["active"] else r["effect"],r["target"]])) for r in rows]
    none=("Keine Empfehlung",-1,"Auswahl unsicher" if rows else "Keine Auswahl erkannt",labels,rows)
    if len(rows)!=3 or any(r["score"] is None for r in rows) or len(set(labels))!=3:
        return none
    best=max(r["score"] for r in rows)
    if best==0:
        if passive:
            return "T · Passive Upgrades",-1,"Sechs Plätze belegt · Würfe sparen",labels,rows
        return none
    winners=[i for i,r in enumerate(rows) if r["score"]==best]
    if len(winners)!=1:
        return none
    i=winners[0]
    return POS[i]+" · "+labels[i],i,rows[i]["why"],labels,rows
