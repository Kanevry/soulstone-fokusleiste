"""Translate OCR once, evaluate only structured, immutable inputs."""
import re
from dataclasses import dataclass
from ranking import POS, priority, row
from catalog import load
from buildscore import refine
import sqlite3


@dataclass(frozen=True)
class Build:
    bar: tuple
    desired: tuple
    goal: str
    version: int
    low: bool = False
    passive: bool = False


@dataclass(frozen=True)
class Card:
    id: str
    kind: str
    targets: tuple = ()
    delta: int | None = None
    effect: str = "unklar"
    trigger: str = ""
    magnetic_stats: tuple = ()


class Engine:
    def __init__(self, snapshot):
        run, cards = snapshot
        self.build = Build(tuple(run["bar"]),tuple(run["desired"]),run["goal"],run["version"])
        self.cards = {c["id"]:c for c in cards}
        self.aliases = {c[k].casefold():c["name"] for c in cards for k in ("name","alias")}
        self.by_name = {c["name"]:c for c in cards}
        self.active = {c["name"] for c in cards if c["kind"]=="active"}
        self.rules = {c["name"]:(int(c["weight"]),c["effect"]) for c in cards if c["kind"]=="passive"}
        self.pattern = re.compile(r"\b(?:"+"|".join(map(re.escape,sorted(self.active,key=len,reverse=True)))+r")\b",re.I)

    def enable_bleed_run(self, owned):
        """RAM only. No global rule or database import for another character."""
        if not {"Bloodshed","Laceration"} <= set(owned):
            return
        name="Deep Wounds"
        card=dict(id="deep_wounds",kind="passive",name=name,target="global",tags="passive")
        self.cards[card["id"]]=self.by_name[name]=card
        self.aliases[name.casefold()]=name
        self.rules[name]=(80,"Bloodshed und Laceration · häufigere Blutungstreffer")

    def parse(self,name,desc,build):
        name=self.aliases.get((name or "").casefold())
        if not name:
            return Card("","unknown")
        c=self.by_name[name]
        if name in self.active:
            return Card(c["id"],"active",effect=c["effect"])
        if name=="Bloodshed" and "Deep Wounds" in self.rules:
            match=re.search(r"Chance: 25%[^0-9]*Total Damage: (\d+)\s*(?:»|→|->)?\s+(\d+)$",desc)
            if match:
                a,b=map(int,match.groups())
                if 0<a<b<=3*a:
                    return Card(c["id"],"passive",delta=b-a,effect=f"25% · Blutung {a} → {b}")
            return Card(c["id"],"passive")
        if name=="Deep Wounds":
            # The bleed icon may cause OCR to reject the word directly next to it.
            if re.fullmatch(r"Rare Power (?:Bleed|\?) now causes damage more frequently[.]? Frequency: \+30%",desc):
                return Card(c["id"],"passive",delta=30,effect="Selten · Blutungsfrequenz +30%")
            return Card(c["id"],"passive")
        matches=list(self.pattern.finditer(desc))
        targets=tuple(dict.fromkeys(self.by_name[self.aliases[m[0].casefold()]]["id"] for m in matches))
        trigger=""
        if c["target"]=="direction":
            types=list(re.finditer(r"\b(bomb|projectile)s?\b",desc,re.I))
            targets=()
            if len(types)==2:
                first,second=types
                mid=desc[first.end():second.start()].lower()
                # Remove only the type arrow, preserving embedded chances.
                desc=desc[:first.end()]+re.sub(r"(?<!%)\s*(?:←|<-|→|->)(?!\s*[+]?\d)", " ",mid)+desc[second.start():]
                a,b=first[1].lower(),second[1].lower()
                if re.search(r"←|<-|triggered by|when (?:you )?cast|after casting",mid):
                    trigger,targets=b,(a,)
                elif re.search(r"→|->|triggers?|to cast|to activate|\bto\b|target|another|random|immediately cast",mid):
                    trigger,targets=a,(b,)
        if name in ("Multi Cast","Damage Increase") and not targets:
            if re.search(r"\bprojectiles?\b",desc,re.I):
                targets=tuple(x for x in build.bar if self.cards[x]["tags"]=="projectile")
                if not targets:
                    return Card(c["id"],"passive")
            elif re.search(r"\?|\b(?:skill|shot|arrows|bomb)\b",desc.split(":")[0],re.I):
                return Card(c["id"],"passive")
        # Some OCR passes preserve the arrow but lose the leading plus.
        desc=re.sub(r"(?<![+\d-])(\d+)%?\s*(?:→|»|->|›)\s*\+?(\d+)%",r"+\1% → +\2%",desc)
        parsed=row(name,desc,"",rules=self.rules,parse_only=True)
        delta=parsed.get("delta")
        if "Δ unklar" in parsed["effect"] and name!="Magnetic":
            delta=None
        if name=="Leviathan" and not re.search(r"-\s*\d+%",desc):
            delta=None
        stats=()
        if name=="Magnetic" and delta:
            xp,marker,radius=desc.partition("Pick Up Area:")
            left,right=(re.findall(r"[+](\d+)%",part) for part in (xp,radius))
            if marker and len(left)==len(right)==2:
                stats=tuple(map(int,left+right))
        return Card(c["id"],"passive",targets,delta,parsed["effect"],trigger,stats)

    def evaluate(self,build,card):
        c=self.cards.get(card.id)
        r=dict(name=c["name"] if c else "Unklar",active=card.kind=="active",target="",
               effect=card.effect,delta=card.delta,score=None,why="Erkennung prüfen")
        if not c or c["kind"]!=card.kind:
            return r
        if r["active"]:
            if len(build.bar)==6:
                r.update(score=0,why="Leiste voll · kein belegter Tauschvorteil")
            elif card.id in build.desired and card.id not in build.bar:
                r.update(score=95,why="Freier Platz für Zielskill")
            else:
                r.update(score=0,why="Kein fehlender Zielskill")
            return r
        scope=c["target"]
        if scope=="direction":
            tags={tag for x in build.bar if x in self.cards for tag in self.cards[x]["tags"].split()}
            pair=(card.trigger,*card.targets)
            r.update(trigger=card.trigger,targets=card.targets,target=" → ".join(x.title() for x in pair))
            if len(pair)!=2 or set(pair)!={"projectile","bomb"} or not set(pair)<=tags:
                return dict(r,why="Kettenrichtung oder Leiste prüfen")
            if type(card.delta) is not int or card.delta<=0:
                return dict(r,why="Kettenchance unklar")
            return dict(r,score=self.rules[c["name"]][0],why="Zusatzchance · Auslösungen pro Sekunde offen")
        skills=[self.cards[x]["name"] for x in card.targets if x in self.cards]
        r["target"]=", ".join(skills)
        if (not set(card.targets)<=set(build.bar) or len(set(card.targets))!=len(card.targets)
            or (scope=="skills" and not skills)
            or (scope=="global" and skills)):
            r["why"]="Ziel oder Richtung prüfen"
            return r
        if card.id=="nature_s_guardian" and type(card.delta) is int and card.delta==-10:
            score,why=self.rules[r["name"]]
            return dict(r,score=score,why=why)
        if type(card.delta) is not int or card.delta<=0 or card.id=="nature_s_guardian":
            r["why"]="Zuwachs unklar"
            return r
        score,why=self.rules[r["name"]]
        if r["name"]=="Bloodshed" and "Deep Wounds" in self.rules:
            return dict(r,score=82,why="Blutungsschaden mit Laceration")
        if card.id=="agile" and build.low:
            score,why=105,"HP vermutlich niedrig · schneller ausweichen"
        if card.id=="multi_cast" and not skills and len(build.bar)<6:
            return dict(r,score=score,why=why)
        return priority(r,score,why,skills,card.delta)

    def choose(self,build,cards):
        cards=tuple(cards)
        valid=(build.goal==self.build.goal and build.version==self.build.version and
               len(build.bar)==len(set(build.bar))<=6 and
               all(self.cards.get(x,{}).get("kind")=="active" for x in build.bar+build.desired))
        rows=[self.evaluate(build,c) for c in cards]
        labels=[" · ".join(filter(None,(r["name"],"" if r["active"] else r["effect"],r["target"]))) for r in rows]
        none=("Keine Empfehlung",-1,"Auswahl unsicher" if rows else "Keine Auswahl erkannt",labels,rows)
        if not valid or len(rows)!=3 or len(set(labels))!=3 or any(r["score"] is None for r in rows):
            return none
        rows=refine(build,cards,rows)
        scores=[r["score"] for r in rows]
        best=max(scores)
        if best==0 and build.passive and len(build.bar)==6 and all(r["active"] for r in rows):
            return "T · Passive Upgrades",-1,"Leiste voll · Würfe sparen",labels,rows
        if best>0 and scores.count(best)>1 and "Deep Wounds" in self.rules and all(not r["active"] for r in rows):
            i=min((i for i,v in enumerate(scores) if v==best),key=lambda i:(cards[i].id,labels[i]))
            return POS[i]+" · "+labels[i],i,"Gleichstand nach Katalog-ID und Effekt",labels,rows
        if best==0 or scores.count(best)!=1:
            return (*none[:4],rows)
        i=scores.index(best)
        return POS[i]+" · "+labels[i],i,rows[i]["why"],labels,rows

    def rank(self,names,details,texts,passive=False,low=False):
        from dataclasses import replace
        build=replace(self.build,low=low,passive=passive)
        return self.choose(build,[self.parse(n,d,build) for n,d in zip(names,details)])

    def rank_strategy(
        self,
        names,
        details=(),
        *,
        owned_skills=None,
        character="sentinel",
        character_stage="advanced",
        build_id=None,
        goal="farm_prestige_stones",
        rerolls_left=0,
        banishes_left=0,
        locks_left=0,
        can_switch_passive=False,
        hp_ratio=None,
        low=False,
        banished_cards=(),
        locked_slots=(),
        cathedral_cycle=None,
        current_crit_chance=0.0,
        level=1,
        prefer_banish_nuisance=False,
    ):
        """Opt-in 409-card + RunStrategyEngine evaluation without altering Engine.rank()."""
        strategy = getattr(self, "_strategy_engine", None)
        if strategy is None:
            from progression_advisor import get_advisor
            strategy = get_advisor().strategy_engine
            self._strategy_engine = strategy

        if owned_skills is None:
            owned_skills = tuple(
                self.cards[cid]["name"] if cid in self.cards else cid
                for cid in self.build.bar
            )
        if hp_ratio is None:
            hp_ratio = 0.28 if low else 1.0

        offers = []
        padded_details = list(details) + [""] * max(0, len(names) - len(details))
        for raw_name, raw_detail in zip(names, padded_details):
            if isinstance(raw_name, dict):
                offers.append(raw_name)
            elif raw_detail:
                offers.append({"name": raw_name, "effect": raw_detail})
            else:
                offers.append({"name": raw_name})

        return strategy.recommend_action(
            offers,
            character=character,
            character_stage=character_stage,
            build_id=build_id,
            goal=goal,
            owned_skills=owned_skills,
            hp_ratio=hp_ratio,
            rerolls_left=rerolls_left,
            banishes_left=banishes_left,
            locks_left=locks_left,
            can_switch_passive=can_switch_passive,
            banished_cards=banished_cards,
            locked_slots=locked_slots,
            cathedral_cycle=cathedral_cycle,
            current_crit_chance=current_crit_chance,
            level=level,
            prefer_banish_nuisance=prefer_banish_nuisance,
        )


def startup(loader=load):
    try:
        return Engine(loader())
    except (sqlite3.Error,OSError,ValueError,TypeError,KeyError,IndexError):
        return None
