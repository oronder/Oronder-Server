from functools import cache

from discord import Embed

import dnd
from utils import getLogger, join_list

logger = getLogger(__name__)


@cache
def ensure_loaded():
    """Load the 5e data this module exposes. Called on first use, not at
    import, so importing it for lvl_to_xp/get_lvl, which are plain tables never needs the data.
    """
    global quick_rules, sage_advice_compendium, actions, senses, conditions

    quick_rules = dnd.load_json("generated/bookref-quick")

    book = dnd.load_json("book/book-sac")
    # Newer book data wraps the contents as {"bookData": [{"data": [...]}]};
    # older data has {"data": [...]} at the top.
    if "data" not in book:
        book = book["bookData"][0]
    sage_advice_compendium = {
        k["name"]: k["entries"]
        for i in book["data"][0]["entries"][2]["entries"][2:]
        for j in i["entries"]
        for k in j["entries"]
    }
    actions = {action["name"]: action for action in dnd.load_json("actions")["action"]}

    senses = dnd.load_json("senses")["sense"]
    conditions = dnd.load_json("conditionsdiseases")


def __getattr__(name):
    """Load on first attribute access instead of at import."""
    if name in {
        "quick_rules",
        "sage_advice_compendium",
        "actions",
        "senses",
        "conditions",
    }:
        ensure_loaded()
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def generate_rule_embed(rule: str):
    ensure_loaded()
    rule = rule.rstrip("...")

    title = None
    fields = []
    footer = None
    if rule.startswith("SAC: "):
        title, ruling = next(
            (dnd.strip_template(k), v)
            for (k, v) in sage_advice_compendium.items()
            if dnd.strip_template(k).startswith(rule[len("SAC: ") :])
        )
        fields = dnd.handle_description_entries(None, ruling, name="")
        footer = "Sage Advice Compendium"

    elif rule.startswith("Property: "):
        prop = next(
            j
            for i in dnd.base_table["itemProperty"]
            if "entries" in i
            for j in i["entries"]
            if j["name"] == rule[len("Property: ") :]
        )
        title = prop["name"]
        fields = dnd.handle_description_entries(None, prop["entries"], name="")
        footer = "Property"

    elif rule.startswith("Action: "):
        title = rule.split(": ")[-1]
        description = actions[title]
        times = [
            t
            if isinstance(t, str)
            else dnd.capitalize_title(
                f"{t['number']} {t['unit'].replace('bonus', 'bonus action')}"
            )
            for t in description.get("time", ["—"])
        ]
        fields = [
            ("Time", join_list(times, "/"), False),
            *dnd.handle_description_entries(
                None, description["entries"], name="Description"
            ),
        ]
        footer = (
            f"Action | {description['source']} {description.get('page', '')}".rstrip()
        )

    elif rule.startswith("Sense: "):
        sense = next(s for s in senses if s["name"] == rule[len("Sense: ") :])
        title = sense["name"]
        fields = dnd.handle_description_entries(None, sense["entries"], name="")
        footer = f"Sense | {sense['source']} {sense.get('page', '')}".rstrip()

    elif any(rule.startswith(a) for a in {"Condition: ", "Status: ", "Disease: "}):
        key_left = rule.split(": ")[0].lower()
        key_right = rule.split(": ")[-1]
        condition = next(s for s in conditions[key_left] if s["name"] == key_right)
        title = condition["name"]
        fields = dnd.handle_description_entries(None, condition["entries"], name="")
        footer = f"Sense | {condition['source']} {condition.get('page', '')}".rstrip()

    elif rule.startswith("Movement: "):
        move = next(
            m
            for m in [
                *quick_rules["data"]["bookref-quick"][4]["entries"][2]["entries"],
                *quick_rules["data"]["bookref-quick"][4]["entries"][:2],
            ]
            if isinstance(m, dict) and m["name"] == rule[len("Movement: ") :]
        )
        title = move["name"]
        fields = dnd.handle_description_entries(None, move["entries"], name="")
        footer = f"Sense | {move['source']} {move.get('page', '')}".rstrip()

    if not title or not len(fields) or not footer:
        return logger.err_msg(f"Rule {rule} not found.")

    embed = Embed(title=title)
    for n, v, i in fields:
        embed.add_field(name=n, value=v, inline=i)
    embed.set_footer(text=footer)
    return {"embed": embed}


lvl_to_xp = {
    1: 0,
    2: 300,
    3: 900,
    4: 2700,
    5: 6500,
    6: 14000,
    7: 23000,
    8: 34000,
    9: 48000,
    10: 64000,
    11: 85000,
    12: 100000,
    13: 120000,
    14: 140000,
    15: 165000,
    16: 195000,
    17: 225000,
    18: 265000,
    19: 305000,
    20: 355000,
}


def get_lvl(xp: int):
    return next(lvl for lvl in reversed(range(1, 21)) if xp >= lvl_to_xp[lvl])


# Past level 20 there are no more levels; under the 2024 "Bonus Feats at
# Level 20" option a character gains a feat for every 30,000 XP above 355,000.
BONUS_FEAT_XP = 30000


def bonus_feats(xp: int) -> int:
    """Bonus feats earned past level 20."""
    return max(0, (xp - lvl_to_xp[20]) // BONUS_FEAT_XP)


def next_advancement_xp(xp: int) -> int:
    """The XP total at which the character next gains something: the next
    level, or past level 20 the next bonus feat."""
    lvl = get_lvl(xp)
    if lvl < 20:
        return lvl_to_xp[lvl + 1]
    return lvl_to_xp[20] + BONUS_FEAT_XP * (bonus_feats(xp) + 1)


def advancement_lines(before: dict[str, int], after: dict[str, int]) -> list[str]:
    """What each character gained going from one XP total to another, one
    line per gain, keyed by character name. Characters who gained nothing
    get no line."""
    lines = []
    for name, xp in after.items():
        old_xp = before[name]
        old_lvl, lvl = get_lvl(old_xp), get_lvl(xp)
        if lvl > old_lvl:
            lines.append(f"**{name}**: {old_lvl} -> {lvl}")
        feats = bonus_feats(xp)
        gained = feats - bonus_feats(old_xp)
        if gained > 0:
            what = "a Bonus Feat" if gained == 1 else f"{gained} Bonus Feats"
            lines.append(f"**{name}**: gains {what} ({feats} past level 20)")
    return lines
