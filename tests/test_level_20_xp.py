"""XP past level 20: the 2024 "Bonus Feats at Level 20" option, one feat per
30,000 XP above 355,000."""

import pytest

from dnd.rules import advancement_lines, bonus_feats, next_advancement_xp
from models.actor import Xp


@pytest.mark.parametrize(
    "xp, feats",
    [(0, 0), (355_000, 0), (384_999, 0), (385_000, 1), (415_000, 2), (444_999, 2)],
)
def test_bonus_feats(xp, feats):
    assert bonus_feats(xp) == feats


@pytest.mark.parametrize(
    "xp, target",
    [
        (0, 300),
        (304_999, 305_000),
        (354_999, 355_000),
        (355_000, 385_000),
        (385_000, 415_000),
        (400_000, 415_000),
    ],
)
def test_next_advancement(xp, target):
    assert next_advancement_xp(xp) == target


def test_level_20_sheet_with_null_maximum_validates():
    """dnd5e sends an infinite maximum at level 20, which arrives as null."""
    assert Xp.model_validate({"value": 360_000, "max": None}).max == 385_000
    assert Xp.model_validate({"value": 390_000}).max == 415_000


def test_ordinary_maximum_is_kept():
    assert Xp.model_validate({"value": 100, "max": 300}).max == 300


def test_advancement_lines():
    before = {"Levels": 299, "Nothing": 400, "Feat": 380_000, "Both": 350_000}
    after = {"Levels": 900, "Nothing": 500, "Feat": 386_000, "Both": 420_000}
    assert advancement_lines(before, after) == [
        "**Levels**: 1 -> 3",
        "**Feat**: gains a Bonus Feat (1 past level 20)",
        "**Both**: 19 -> 20",
        "**Both**: gains 2 Bonus Feats (2 past level 20)",
    ]
