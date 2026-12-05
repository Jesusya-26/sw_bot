"""Add selectable special origins to the shared clan catalog."""

import sqlalchemy as sa
from alembic import op

revision = "9bc67c1a08f2"
down_revision = "6c1af30d9e27"
branch_labels = None
depends_on = None

SOURCE = "https://telegra.ph/Urody-i-Ublyudki-klany-11-08"
SOURCE_SHA256 = "89e40f511850a6128629f97d608e3249081595b58b678d958c17b803e2555154"
COMMON_RULE = (
    "Если в обычной деревне раскроют особые способности персонажа, репутация разово падает на три уровня. "
    "Раскрытие определяется в социальном бою. Потерянную репутацию можно восстановить."
)
ROLES = (
    (
        "Кулак Раканкен (Джиробо)",
        1,
        "Тяжеловесный стиль тайдзюцу с уникальными техниками Дотона.",
        "+2 к урону Тайдзюцу, −5 к Ловкости. Мощные удары могут накладывать эффекты через блок или доспех "
        "и добавляют урон сверх базового бонуса стиля. Связанные техники снижают Ловкость во время атаки. "
        "На старте нужен Дотон и класс бойца ближнего боя с уклоном в Тайдзюцу или Стойкость.",
    ),
    (
        "Объединение тел (Сакон и Укон)",
        2,
        "Парная роль с улучшенным геномом Сакона и Укона.",
        "При слиянии берётся большее из двух значений каждой характеристики. Чакра и Стойкость суммируются. "
        "Объединённое тело имеет две головы и вдвое больше конечностей, может скрывать дополнительные части тела "
        "и применять две техники одновременно. Полученные ранения относятся к обоим. "
        "Разъединение в бою даёт −30 к Ловкости, Восприятию и Интеллекту до истечения двух ходов после повторного "
        "слияния. Вне боя слияние и разъединение свободны. Тренировки и звания учитываются отдельно. "
        "Слияние троих и более через клонов запрещено. На старте нужна парная анкета.",
    ),
    (
        "Демоническая флейта (Таюя)",
        1,
        "Звуковое гендзюцу и управление тремя великанами Доки.",
        "+1 к Гендзюцу и артефактная флейта. Великаны поглощают чакру, усиливаются с рангом призывателя "
        "и без мелодии останавливаются. Роль открывает особое парализующее гендзюцу. Звук флейты может заменить "
        "один из триггеров другого гендзюцу. Во время игры доступны только гендзюцу и управление великанами. "
        "Оружие использовать нельзя, поскольку обе руки заняты. Остановка мелодии прекращает её эффекты. "
        "Смена мелодии позволяет переключить гендзюцу на уже захваченной цели. На старте нужен боец дальнего "
        "боя с уклоном в Гендзюцу.",
    ),
    (
        "Шестирукий паук (Кидомару)",
        1,
        "Шесть рук, паучье чутьё и контроль поля с помощью паутины.",
        "+20 к Восприятию, −1 к Тайдзюцу и Кендзюцу. Дополнительные руки позволяют одновременно применять "
        "до трёх техник роли, втрое ускорять печати одной такой техники или метать втрое больше снарядов. "
        "Паутина удерживает, запутывает и отслеживает цели. Золотая паутина подходит для метательного оружия "
        "и брони. На старте техники паутины заменяют стихию. Класс бойца ближнего боя недоступен.",
    ),
)


def _affiliation_constraint(*, roles):
    kinds = "'clan','family','cult','community','none'" + (",'role'" if roles else "")
    op.create_check_constraint(
        "clans_affiliation_kind_valid", "clans", f"affiliation_kind IN ({kinds})", schema="shinobi"
    )


def upgrade():
    op.add_column("clans", sa.Column("role_capacity", sa.Integer()), schema="shinobi")
    op.drop_constraint("clans_affiliation_kind_valid", "clans", schema="shinobi", type_="check")
    _affiliation_constraint(roles=True)
    op.create_check_constraint(
        "clans_role_capacity_valid",
        "clans",
        "role_capacity IS NULL OR (affiliation_kind = 'role' AND role_capacity > 0)",
        schema="shinobi",
    )
    statement = sa.text(
        """
        INSERT INTO shinobi.clans (name, description, bonuses, affiliation_kind, role_capacity, source_url, source_sha256)
        SELECT :name, :description, :bonuses, 'role', :capacity, :source, :sha
        WHERE NOT EXISTS (
            SELECT 1 FROM shinobi.clans WHERE name = :name AND source_url = :source AND village_id IS NULL
        )
        """
    ).bindparams(
        sa.bindparam("name", type_=sa.String(128)),
        sa.bindparam("source", type_=sa.String(1024)),
    )
    connection = op.get_bind()
    for name, capacity, description, rules in ROLES:
        values = {
            "name": name,
            "description": description,
            "capacity": capacity,
            "source": SOURCE,
            "sha": SOURCE_SHA256,
            "bonuses": f"{rules}\n\nЛимит роли: {capacity}.\n\n{COMMON_RULE}",
        }
        connection.execute(statement, values)
        connection.execute(
            sa.text(
                """UPDATE shinobi.clans SET affiliation_kind = 'role', role_capacity = :capacity
               WHERE name = :name AND source_url = :source AND village_id IS NULL AND affiliation_kind = 'community'"""
            ),
            values,
        )


def downgrade():
    # Preserve memberships and technique references if the schema is rolled back.
    op.drop_constraint("clans_role_capacity_valid", "clans", schema="shinobi", type_="check")
    op.execute("UPDATE shinobi.clans SET affiliation_kind = 'community' WHERE affiliation_kind = 'role'")
    op.drop_constraint("clans_affiliation_kind_valid", "clans", schema="shinobi", type_="check")
    _affiliation_constraint(roles=False)
    op.drop_column("clans", "role_capacity", schema="shinobi")
