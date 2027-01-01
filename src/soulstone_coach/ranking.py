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
    "Lethality": (81,"More critical hits with all attacks"),
    "Critical Chance": (81,"More critical hits"),
    "Multi Cast": (79,"Extra hits without extra wait time"),
    "Magnetic": (76,"More experience for faster leveling"),
    "Attack Speed": (68,"More frequent hits with the target skill"),
    "Relentless": (71,"Shorter gaps between attacks"),
    "Cast Frequency": (71,"Attack more often"),
    "Critical Damage": (60,"Stronger critical hits"),
    "Merciless": (60,"Stronger critical hits"),
    "Damage Increase": (57,"More damage with the target skill"),
    "Infused Gunpowder": (58,"Boosts non-Bomb attacks"),
    "Reinforced Projectiles": (52,"Boosts non-Projectile attacks"),
    "Powerful Strikes": (49,"More damage for all attacks"),
    "Area of Effect": (53,"Larger hit area for the target skill"),
    "Agile": (45,"More speed for dodging"),
    "Expansive": (54,"Larger projectiles hit more enemies"),
    "Leviathan": (31,"Trade movement speed for damage"),
    "Behemoth": (32,"More maximum HP"),
    "Resilient": (34,"Better protection when hit"),
    "Indomitable": (28,"Block protects against individual hits"),
    "Bloodshed": (25,"Bleed is secondary here"),
    "Nature's Guardian": (15,"Faster taming offers little for this bow"),
}
KNOWN = {n.casefold():n for n in (*ACTIVE,*RULES)}
POS = ("Left","Middle","Right")


def change(nums, unit="%"):
    if not nums:
        return "unclear", None
    if len(nums)>2:
        return "Δ unclear", None
    if len(nums)==1:
        return nums[0]+unit, int(nums[0])
    old,new=map(int,nums[-2:])
    return f"{old} → {new}{unit} ({new-old:+}"+(" pts" if unit else "")+")", new-old


def row(name,desc,text,owned=SLOTS[:5],rules=RULES,parse_only=False):
    skills=[s for s in SLOTS if s in desc]
    target=", ".join(skills)
    result=dict(name=name or (text+" ?" if text else "Unknown"),target=target,
                effect="unclear",why="Check recognition",score=None,active=False)
    if name in ACTIVE:
        result.update(effect="Active attack",active=True,score=0,why="All six slots occupied")
        if name in GOALS and name not in owned:
            result.update(score=95,why="Target skill · check swap before choosing")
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
                return (shown+" · Δ unclear",None) if len(values)==1 else (shown,d)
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
        effect+=" damage · "+slow+" speed"
    else:
        effect,delta=change(nums)
    if name not in ("Leviathan","Magnetic","Bloodshed") and delta is not None and "→" not in effect and re.search(r"[?→»›]|->",desc.rsplit(":",1)[-1]):
        delta=None
        if name in ("Behemoth","Resilient","Indomitable"):
            delta=1  # fixed priority only, never scale an unknown change
        effect="Current "+effect+" · Δ unclear"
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
        score,why=99,"Four attacks benefit at once"
    elif name=="Multi Cast" and len(skills)>=4 and delta>=24:
        score,why=101,"Multiple hits for four attacks"
    elif name=="Multi Cast" and delta>=60 and skills:
        score,why=96,"High chance of extra hits"
    elif name=="Attack Speed" and delta>=20 and target in ("Frag Shot","Ricochet Shot"):
        score=85
    elif name=="Infused Gunpowder" and len(skills)>=3:
        score=83
    elif name=="Multi Cast" and not skills and delta>=8:
        score,why=84,"All six attacks can trigger multiple times"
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
            r.update(score=105,why="HP likely low · speed helps dodge bosses")
    labels=[" · ".join(filter(None,[r["name"],"" if r["active"] else r["effect"],r["target"]])) for r in rows]
    none=("No recommendation",-1,"Uncertain selection" if rows else "No selection detected",labels,rows)
    if len(rows)!=3 or any(r["score"] is None for r in rows) or len(set(labels))!=3:
        return none
    best=max(r["score"] for r in rows)
    if best==0:
        if passive:
            return "T · Passive Upgrades",-1,"Six slots filled · save rerolls",labels,rows
        return none
    winners=[i for i,r in enumerate(rows) if r["score"]==best]
    if len(winners)!=1:
        return none
    i=winners[0]
    return POS[i]+" · "+labels[i],i,rows[i]["why"],labels,rows
