"""Conservative second pass over validated Engine.choose rows, before max()."""


def refine(build, cards, rows):
    """Reuse the existing priority levels. Never infer missing stats or DPS.

    For survival_dps, prefer a broad area upgrade over an equally sized
    or smaller speed upgrade on one secondary attack. This is a preference,
    not a conversion between area and damage. Leave other matchups alone.
    """
    if (build.goal != "survival_dps" or build.version != 1 or build.low
            or len(cards) != 3 or len(rows) != 3
            or not 1 < len(set(build.bar)) == len(build.bar) <= 6
            or not build.desired or not set(build.desired).intersection(build.bar)):
        return rows

    for card, row in zip(cards, rows):
        if (card.kind != "passive" or row["score"] is None
                or type(card.delta) is not int or card.delta <= 0
                or row["delta"] != card.delta or "unclear" in card.effect or "unklar" in card.effect):
            return rows

    ids = [card.id for card in cards]
    # Late-run preference, based on the displayed old and new values.
    if ids.count("magnetic")==ids.count("area_of_effect")==1:
        m,a=ids.index("magnetic"),ids.index("area_of_effect")
        stats=cards[m].magnetic_stats
        area=cards[a]
        if (len(stats)==4 and stats[0]>=100 and stats[2]>=500
                and 0<stats[1]-stats[0]==cards[m].delta<=10 and 0<stats[3]-stats[2]<=50
                and area.delta>=40 and len(set(area.targets))>=5
                and set(area.targets)<=set(build.bar)
                and rows[m]["score"]>max(r["score"] for i,r in enumerate(rows) if i!=m)):
            result=list(rows)
            result[a]=dict(rows[a],score=rows[m]["score"],
                           why=f"Area +{area.delta} pts for {len(area.targets)} attacks with +{stats[0]}% XP and +{stats[2]}% radius already active")
            result[m]=dict(rows[m],score=rows[a]["score"],
                           why="Extra XP and range are lower priorities here")
            return result
    if ids.count("expansive") != 1 or ids.count("attack_speed") != 1:
        return rows
    area, speed = ids.index("expansive"), ids.index("attack_speed")
    global_card, local_card = cards[area], cards[speed]
    if (global_card.targets or len(local_card.targets) != 1
            or local_card.targets[0] not in build.bar
            or local_card.targets[0] in build.desired
            or global_card.delta < local_card.delta):
        return rows

    # Only reverse this pair when local speed alone would win. Preserve
    # stronger upgrades, ties, and the original score multiset for Advisor.
    scores = [row["score"] for row in rows]
    if scores[speed] != max(scores) or scores.count(scores[speed]) != 1:
        return rows
    result = list(rows)
    reason = (f"Global area +{global_card.delta} pts vs speed +{local_card.delta} pts only for {rows[speed]['target']} outside the target build")
    result[area] = dict(rows[area], score=scores[speed], why=reason)
    result[speed] = dict(rows[speed], score=scores[area])
    return result
