"""Serve the real Mini App with disposable data and local test sessions."""

import asyncio
import os
import sys
import time
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import sqlalchemy as sa
import uvicorn
from PIL import Image, ImageOps

from sw_bot.bootstrap.services import create_services
from sw_bot.config import SWAPIConfig
from sw_bot.database import models as db
from sw_bot.interfaces.http.factory import create_app
from sw_bot.interfaces.http.web_session import issue_session
from sw_bot.modules.shinobipass.access import utcnow
from tests.business.documents import MemoryDocumentStore
from tests.business.storage import SqlManager
from tests.business.test_character_models import glb
from tests.business.test_dossier_exports import ExportMemoryCache

SECRET = "local-mini-app-layout-tests"
USERS = {"player": 801, "unsubscribed": 802, "admin": 803, "village-admin": 804, "empty": 805}


def seed(manager, *, decimal_examples=False):
    with manager.engine.begin() as connection:

        def add(model, **values):
            connection.execute(sa.insert(model).values(**values))

        for role, user_id in USERS.items():
            add(
                db.TelegramUser,
                user_id=user_id,
                telegram_id=user_id,
                username=role.replace("-", "_"),
                first_name="Александр",
                is_superadmin=role == "admin",
            )
        for user_id in (801, 805):
            add(db.ShinobipassMembership, user_id=user_id, expires_at=utcnow() + timedelta(days=30))
        add(
            db.Village,
            village_id=1,
            code="konoha",
            name="Коноха",
            full_name="Конохагакуре",
            buildings_enabled=True,
            budget_enabled=True,
            budget_ryo=73525,
            leader_name="Глава Северного округа",
        )
        for village_id, code, name in [(2, "iwa", "Ива"), (3, "suna", "Суна"), (4, "shigakure", "Шигакуре")]:
            add(db.Village, village_id=village_id, code=code, name=name)
        add(db.Rank, rank_id=1, code="chunin", name="Чунин", sort_order=1)
        add(db.Clan, clan_id=1, name="Хаяси", village_id=1)
        add(
            db.Character,
            character_id=41,
            user_id=801,
            name="Хаяси Мидори",
            age=21,
            height_cm=168,
            weight_kg=55.246 if decimal_examples else 55,
            village_id=1,
            clan_id=1,
            rank_id=1,
            status="active",
            questionnaire_url="https://example.test/character",
            origin_post_urls=["https://example.test/origin"],
        )
        add(db.Character, character_id=42, user_id=802, name="Юки Сай", village_id=2, status="active")
        add(db.Character, character_id=43, user_id=803, name="Старший шиноби", village_id=1, status="active")
        add(db.Character, character_id=44, user_id=804, name="Кадзэ Хару", village_id=1, status="active")
        add(db.VillageAdmin, user_id=804, village_id=1)
        for stat_id, code, name, kind in [
            (7, "chakra", "Чакра", "talent"),
            (8, "agility", "Ловкость", "talent"),
            (9, "ninjutsu", "Ниндзюцу", "skill"),
            (10, "yang_control", "Контроль Ян", "chakra_control"),
        ]:
            add(db.StatType, stat_type_id=stat_id, code=code, name=name, kind=kind, sort_order=stat_id)
            add(
                db.CharacterStat,
                character_id=41,
                stat_type_id=stat_id,
                base_value=60,
                bonus_value=3.246 if decimal_examples else 3,
            )
        add(db.CharacterWallet, character_id=41, balance_ryo=153200)
        add(
            db.ItemTemplate,
            item_template_id=4,
            code="kunai",
            name="Аэродинамический кунай",
            category="weapon",
            **({"weight": 1.246, "price_ryo": 170} if decimal_examples else {}),
        )
        add(
            db.ItemTemplate,
            item_template_id=5,
            code="bag",
            name="Походная сумка разведчика",
            is_container=True,
            capacity=50,
            weight=1,
        )
        add(
            db.ItemTemplate,
            item_template_id=6,
            code="armor",
            name="Тяжёлый доспех",
            is_wearable=True,
            equipped_stat_modifiers={"agility": -5},
        )
        add(db.ItemTemplate, item_template_id=7, code="scroll", name="Большой свиток", weight=1)
        add(db.InventoryItem, character_id=41, inventory_item_id=1, item_template_id=5, location="carried", quantity=1)
        add(db.InventoryItem, character_id=41, inventory_item_id=2, item_template_id=4, parent_item_id=1, quantity=10)
        add(db.InventoryItem, character_id=41, inventory_item_id=3, item_template_id=6, location="equipped", quantity=1)
        add(db.InventoryItem, character_id=41, inventory_item_id=4, item_template_id=7, location="storage", quantity=1)
        add(db.InventoryItem, character_id=41, inventory_item_id=5, item_template_id=4, location="carried", quantity=1)
        if decimal_examples:
            add(db.ItemTemplate, item_template_id=8, code="thread", name="Нить с малым остатком", weight=1)
            add(
                db.InventoryItem,
                character_id=41,
                inventory_item_id=6,
                item_template_id=8,
                location="carried",
                quantity=0.024,
            )
        add(
            db.ItemModification,
            inventory_item_id=5,
            modification_type="poison",
            name="Снотворное",
            description="Нанесено на предмет.",
        )
        add(
            db.CombatTechnique,
            combat_technique_id=51,
            name="Присутствие Пустоты",
            rank="B",
            technique_type="support",
            technique_subtype="concealment",
            chakra_control_stat_id=10,
            access_reviewed=True,
        )
        add(
            db.CombatTechnique,
            combat_technique_id=52,
            name="Запечатывание вспомогательных техник",
            rank="B" if decimal_examples else "C",
            access_reviewed=True,
        )
        add(db.CombatTechnique, combat_technique_id=53, name="Закрытая техника", rank="D", access_reviewed=False)
        add(db.CharacterCombatTechnique, character_id=41, combat_technique_id=51, status="known")
        add(
            db.SealedTechnique,
            container_item_id=4,
            technique_id=51,
            sealing_technique_id=52,
            technique_owner_character_id=42,
            technique_owner_ninjutsu=4,
            sealed_by_character_id=41,
            sealed_by_ninjutsu=3,
            **({"is_artisan_prepared": True} if decimal_examples else {}),
        )
        add(db.SocialTechnique, social_technique_id=35, name="Переговоры", access_reviewed=True)
        add(db.CharacterSocialTechnique, character_id=41, social_technique_id=35, status="known")
        add(
            db.FeatureDefinition,
            definition_id=1,
            feature_type="unique_talent",
            name="Чуткий слух",
            description="Слышит движение в лесу.",
        )
        add(
            db.CharacterFeature,
            character_id=41,
            definition_id=1,
            feature_type="unique_talent",
            name="Чуткий слух",
            description="Слышит движение в лесу.",
        )
        add(
            db.Element,
            element_id=34,
            code="byakugan",
            name="Бьякуган",
            kind="kekkei_genkai",
            is_dojutsu=True,
            stages=[{"code": "one", "name": "Первая стадия", "description": "Первый уровень восприятия."}],
        )
        add(db.CharacterElement, character_id=41, element_id=34, stage_code="one")
        add(db.BuildingType, building_type_id=81, code="entertainment", name="Развлекательное")
        add(db.BuildingType, building_type_id=82, code="operational", name="Оперативное")
        add(
            db.VillageBuilding,
            village_building_id=71,
            village_id=1,
            building_type_id=81,
            name="Чайный сад и зимняя сцена у старых ворот",
            description="Открытая площадка у реки.",
            status="active",
            map_x=3,
            map_y=7,
        )
        add(
            db.VillageBuilding,
            village_building_id=72,
            village_id=1,
            building_type_id=82,
            name="Пункт разведки",
            status="active",
        )
        add(
            db.VillageBuilding,
            village_building_id=73,
            village_id=1,
            building_type_id=81,
            name="Сад тишины",
            description="Тихий внутренний двор с деревянными галереями. При входе посетители оставляют обувь.",
            effect="Здесь проходят открытые встречи команды и занятия между миссиями.",
            status="active",
        )
        add(
            db.VillageDocument,
            village_document_id=41,
            village_id=1,
            import_key="public",
            kind="document",
            title="Правила поселения",
            body="Публичные правила деревни.",
            is_private=False,
        )
        add(
            db.VillageDocument,
            village_document_id=42,
            village_id=1,
            import_key="organization",
            kind="organization",
            title="Совет северного округа",
            body="Организация отвечает за снабжение и охрану дальних поселений.",
            is_private=True,
        )
        add(db.OrganizationMember, village_document_id=42, character_id=44, role="Связной")
        add(db.VillageMissionStatistic, village_id=1, mission_rank="D", success_count=9, failure_count=1)
        add(db.Team, team_id=9, village_id=1, name="Седьмой отряд", status="active")
        add(db.TeamMember, team_id=9, character_id=41, role="Лидер")
        add(db.TeamMember, team_id=9, character_id=44, role="Напарник")
        add(db.CharacterBattleStatistic, character_id=41, wins=4, losses=1, draws=0)
        add(db.CharacterMissionStatistic, character_id=41, mission_rank="D", success_count=3, failure_count=0)
        add(db.CharacterReputation, character_id=41, village_id=1, value=12)


async def seed_services(services):
    await services.character_models.replace(
        telegram_id=803, character_id=41, content=glb(), filename="character.glb", revision=0
    )
    mission = await services.missions.create_mission(
        telegram_id=803,
        village_id=1,
        title="Разведка у границы",
        description="Осмотреть северный маршрут.",
        mission_rank="D",
        max_participants=3,
    )
    await services.missions.assign_participant(
        telegram_id=803,
        mission_id=mission.mission_id,
        character_id=44,
    )
    active_mission = await services.missions.create_mission(
        telegram_id=803,
        village_id=1,
        title="Дежурство у западных ворот",
        description="Проверить пропуска и отчитаться об итогах.",
        mission_rank="D",
        max_participants=2,
    )
    await services.missions.assign_participant(
        telegram_id=803,
        mission_id=active_mission.mission_id,
        character_id=43,
    )
    await services.missions.start_mission(telegram_id=803, mission_id=active_mission.mission_id)
    for kind, title, feature_key in (
        ("exclusive", "Заметки о развитии деревни", None),
        ("early_access", "Новый журнал миссий", "fixture_mission_journal"),
    ):
        await services.shinobipass.content.publish(
            telegram_id=803,
            title=title,
            body="Первый абзац материала.\n\nПодробности доступа и планы на следующие обновления.",
            kind=kind,
            feature_key=feature_key,
            operation_key=f"layout-publication-{kind}",
        )
    request = await services.dossier_changes.submit_change(
        telegram_id=801,
        character_id=41,
        reason="Развитие навыков после миссии",
        effects=[{"kind": "stat", "character_id": 41, "stat_type_id": 7, "delta": "1.246", "component": "base"}],
    )
    portrait = BytesIO()
    Image.new("RGB", (320, 440), "#694f58").save(portrait, format="PNG")
    await services.attachments.upload(
        telegram_id=801,
        target_kind="character",
        target_id=41,
        content=portrait.getvalue(),
        filename="Портрет.png",
        submission_key="layout-portrait",
    )
    asset = Path(__file__).parents[2] / "src/sw_bot/interfaces/http/web/village-landscapes.jpg"
    with Image.open(asset) as scenes:
        half_width, half_height = scenes.width // 2, scenes.height // 2
        for building_id, number, quadrant, size in (
            (71, 1, (1, 0), (760, 420)),
            (71, 2, (0, 0), (440, 640)),
            (72, 1, (1, 1), (640, 420)),
        ):
            left, top = quadrant[0] * half_width, quadrant[1] * half_height
            cut = scenes.crop((left, top, left + half_width, top + half_height))
            illustration = BytesIO()
            ImageOps.fit(cut, size).save(illustration, format="JPEG")
            await services.attachments.upload(
                telegram_id=803,
                target_kind="building",
                target_id=building_id,
                content=illustration.getvalue(),
                filename=f"Вид здания {number}.jpg",
                submission_key=f"layout-building-{building_id}-{number}",
            )
    return {"mission": mission.mission_id, "active_mission": active_mission.mission_id, "request": request.request_id}


def main(port):
    os.environ.update(TELEGRAM_BOT_TOKEN=SECRET, WORLD_MAP_ENABLED="1", WORLD_MAP_3D_ENABLED="1")
    manager = SqlManager()
    try:
        seed(manager, decimal_examples=True)
        services = create_services(manager, documents=MemoryDocumentStore(), export_cache=ExportMemoryCache())
        ids = asyncio.run(seed_services(services))
        app = create_app(SWAPIConfig.get_example())
        app.state.runtime = SimpleNamespace(services=services)
        tokens = {role: issue_session(user, SECRET, now=int(time.time())) for role, user in USERS.items()}
        app.add_api_route("/__ui/fixture", lambda: {"tokens": tokens, **ids}, include_in_schema=False)
        with (
            patch("sw_bot.interfaces.http.player_dossier.deliver_dossier_document", AsyncMock()),
            patch("sw_bot.interfaces.http.dossier_editor.deliver_dossier_document", AsyncMock()),
        ):
            uvicorn.run(app, host="127.0.0.1", port=port, lifespan="off", access_log=False)
    finally:
        manager.engine.dispose()


if __name__ == "__main__":
    main(int(sys.argv[1]))
