"""Reviewed class names and bonuses for one explicitly chosen acquisition."""

import re
import unicodedata
from dataclasses import dataclass

import sqlalchemy as sa

from sw_bot.database.models import ShinobiClass
from sw_bot.messages import text as copy_text


@dataclass(frozen=True)
class ClassBonusRule:
    """Describe a skill increase and its separate chakra-control increase."""

    skill_code: str
    control_code: str | None
    choose_basic_element: bool = False


CLASS_BONUS_RULES = {
    "ranged_fighter_ninjutsu": ClassBonusRule("ninjutsu", None, choose_basic_element=True),
    "ranged_fighter_kenjutsu": ClassBonusRule("kenjutsu", "yang_control"),
    "ranged_fighter_genjutsu": ClassBonusRule("genjutsu", "yin_control"),
    "melee_fighter_taijutsu": ClassBonusRule("taijutsu", "yang_control"),
    "melee_fighter_kenjutsu": ClassBonusRule("kenjutsu", "yang_control"),
    "melee_fighter_endurance": ClassBonusRule("endurance", "simple_chakra_control"),
}

BASIC_ELEMENT_CONTROLS = {
    "fire": "fire_control",
    "water": "water_control",
    "wind": "wind_control",
    "earth": "earth_control",
    "lightning": "lightning_control",
}

CLASS_DEFINITIONS = (
    {
        "code": "medic",
        "name": "Медик",
        "description": "Позволяет изучать и применять лечебные техники, восстанавливать стойкость и лечить ранения.",
    },
    {
        "code": "sensor",
        "name": "Сенсор",
        "description": "Позволяет изучать и применять сенсорные техники: чувствовать чакру и отслеживать её источники.",
    },
    {
        "code": "puppeteer",
        "name": "Кукловод",
        "description": "Позволяет изучать техники кукловода и управлять марионетками с помощью нитей чакры.",
    },
    {
        "code": "ranged_fighter_ninjutsu",
        "name": "Боец дальнего боя (Ниндзюцу)",
        "description": (
            "При каждом получении: +1 к Ниндзюцу и его пределу; +1 к контролю одной выбранной базовой стихии. "
            "Бонусы повторных получений складываются."
        ),
    },
    {
        "code": "ranged_fighter_kenjutsu",
        "name": "Боец дальнего боя (Кендзюцу)",
        "description": (
            "При каждом получении: +1 к Кендзюцу и его пределу; +1 к контролю Ян. "
            "Бонусы повторных получений складываются."
        ),
    },
    {
        "code": "ranged_fighter_genjutsu",
        "name": "Боец дальнего боя (Гендзюцу)",
        "description": (
            "При каждом получении: +1 к Гендзюцу и его пределу; +1 к контролю Инь. "
            "Бонусы повторных получений складываются."
        ),
    },
    {
        "code": "melee_fighter_taijutsu",
        "name": "Боец ближнего боя (Тайдзюцу)",
        "description": (
            "При каждом получении: +1 к Тайдзюцу и его пределу; +1 к контролю Ян. "
            "Бонусы повторных получений складываются."
        ),
    },
    {
        "code": "melee_fighter_kenjutsu",
        "name": "Боец ближнего боя (Кендзюцу)",
        "description": (
            "При каждом получении: +1 к Кендзюцу и его пределу; +1 к контролю Ян. "
            "Бонусы повторных получений складываются."
        ),
    },
    {
        "code": "melee_fighter_endurance",
        "name": "Боец ближнего боя (Стойкость)",
        "description": (
            "При каждом получении: +1 к Стойкости и её пределу; +1 к контролю простой чакры. "
            "Бонусы повторных получений складываются."
        ),
    },
)


def acquisition_bonuses(class_code: str, *, basic_element: str | None = None) -> dict[str, dict[str, int]]:
    """Return independent additive bonuses without changing any character totals."""
    rule = CLASS_BONUS_RULES.get(class_code)
    if rule is None:
        return {}
    if rule.choose_basic_element:
        if basic_element not in BASIC_ELEMENT_CONTROLS:
            raise ValueError(copy_text("catalogs.class_rules.acquisition_bonuses.text_01"))
        control = BASIC_ELEMENT_CONTROLS[basic_element]
    else:
        if basic_element is not None:
            raise ValueError(copy_text("catalogs.class_rules.acquisition_bonuses.text_02"))
        control = rule.control_code
    return {rule.skill_code: {"value": 1, "cap": 1}, control: {"value": 1, "cap": 0}}


def _normalized(reference: str) -> str:
    """Normalize spacing and case while preserving the selected specialization."""
    value = " ".join(unicodedata.normalize("NFC", reference).casefold().split())
    return re.sub(r"\s*([()])\s*", r"\1", value)


def class_reference_codes(reference: str) -> tuple[str, ...]:
    """Keep a family reference ambiguous and accept documented or short aliases."""
    wanted = _normalized(reference)
    families = {
        "ranged_fighter": "боец дальнего боя",
        "melee_fighter": "боец ближнего боя",
    }
    for family, name in families.items():
        if wanted in {family, name}:
            return tuple(code for code in CLASS_BONUS_RULES if code.startswith(f"{family}_"))
    for definition in CLASS_DEFINITIONS:
        if wanted in {definition["code"], _normalized(definition["name"])}:
            return (definition["code"],)
    if wanted == "мастер марионеток":
        return ("puppeteer",)
    short_skills = {"нин": "ninjutsu", "кен": "kenjutsu", "ген": "genjutsu", "тай": "taijutsu"}
    for family, name in families.items():
        for short, skill in short_skills.items():
            code = f"{family}_{skill}"
            if code in CLASS_BONUS_RULES and wanted == f"{name}({short})":
                return (code,)
    return ()


async def lookup_classes(connection, reference: str) -> list[dict]:
    """Find active class choices and retain all specialization candidates."""
    codes = class_reference_codes(reference)
    statement = sa.select(ShinobiClass).where(ShinobiClass.is_active.is_(True)).order_by(ShinobiClass.class_id)
    if codes:
        statement = statement.where(ShinobiClass.code.in_(codes))
    else:
        wanted = _normalized(reference)
        rows = (await connection.execute(statement.limit(10000))).mappings()
        return [dict(row) for row in rows if wanted in {_normalized(row["name"]), _normalized(row["code"])}]
    return [dict(row) for row in (await connection.execute(statement)).mappings()]
