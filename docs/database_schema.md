# Модель данных ШBot

PostgreSQL хранит утверждённое игровое состояние, справочники, заявки, черновики и служебные записи. Файлы хранятся в MinIO; статический релиз карты — в пакете приложения. Эта страница описывает назначение схем и основные связи, а не дублирует DDL.

Источники истины:

- [`database/models/`](../src/sw_bot/database/models/) — зарегистрированные SQLAlchemy-модели и поля;
- [`database/migrations/`](../src/sw_bot/database/migrations/) — реальный DDL, ограничения, триггеры, представления и seed;
- [`modules/`](../src/sw_bot/modules/) — доступные операции, права, проверки и применение изменений.

Для точного состава рабочей БД проверяйте её текущую ревизию Alembic: модель в коде не гарантирует, что сервер уже обновлён.

## Схемы и связи

```mermaid
flowchart TD
    A[auth: пользователи и права] --> S[shinobi: персонажи и игровое состояние]
    V[villages: деревни и здания] --> S
    S --> I[inventory: предметы персонажей]
    A --> W[workflow: заявки и черновики]
    S --> W
    W --> M[MinIO: содержимое файлов]
```

Стрелки показывают основные зависимости предметных областей, а не полный список внешних ключей.

### auth

| Таблицы | Назначение |
| --- | --- |
| `telegram_users`, `village_admins` | Связь с Telegram ID, блокировка, роли и назначения по деревням |
| `shinobipass_memberships`, `shinobipass_actions`, `shinobipass_content` | Срок доступа, история действий и содержимое SHINOBIPASS |

Telegram ID не равен внутреннему `user_id`. Прикладной доступ строится по актуальным назначениям, а не по данным клиентского интерфейса.

### shinobi

| Таблицы | Назначение |
| --- | --- |
| `ranks`, `clans`, `classes`, `elements`, `stat_types`, `feature_definitions` | Справочники рангов, происхождений, классов, стихий, характеристик и особенностей |
| `characters` | Персонаж, владелец, профиль, статус и принадлежность |
| `character_stats`, `character_classes`, `character_elements` | Характеристики и развитие персонажа |
| `character_reputations`, `character_features` | Отношения с деревнями и особенности |
| `combat_techniques`, `social_techniques`, `character_combat_techniques`, `character_social_techniques` | Каталоги и принадлежность техник персонажу |
| `character_posts`, `teams`, `team_members` | Игровые публикации и команды |
| `missions`, `mission_participants`, `character_mission_statistics` | Миссии, участники и статистика |
| `battles`, `battle_participants`, `character_battle_statistics` | Результаты боёв и статистика |
| `character_wallets`, `wallet_transactions` | Остатки рё и журнал операций |
| `dossier_appearances`, `character_models`, `character_model_uploads`, `character_model_upload_parts` | Оформление, 3D-модель и состояние её загрузки |

Характеристики имеют базовую, бонусную и временную составляющие. При формировании досье учитываются предусмотренные механикой эффекты, поэтому не следует считать простую сумму колонок полной заменой прикладного чтения. Старое представление `shinobi.character_stat_totals_v` удалено миграцией `8f9a12c3d4e5`.

`character_wallets` содержит баланс при себе (`balance_ryo`) и в хранилище (`storage_balance_ryo`). Перенос между ними сохраняет общую сумму, создаёт запись `wallet_transactions` и использует ключ операции для защиты от повторного выполнения. Для изменения денег используйте предусмотренные операции, а не независимый UPDATE двух остатков.

### inventory

| Таблицы | Назначение |
| --- | --- |
| `item_templates`, `inventory_items`, `item_modifications` | Общий шаблон, конкретный предмет и его модификации |
| `container_profiles`, `puppet_component_profiles` | Профили контейнеров и компонентов марионеток |
| `instance_sealing_profiles`, `item_mount_hosts`, `item_mount_installations` | Возможности экземпляра, запечатывание и установки |
| `sealed_items`, `sealed_techniques`, `contained_characters`, `character_remains` | Специальные виды содержимого |
| `puppet_assemblies`, `puppet_parts`, `puppet_installations`, `puppet_chakra_cores` | Сборка марионеток, детали, установки и ядра |
| `dossier_puppets`, `dossier_puppet_modules` | Представление марионеток в досье |
| `integrity_state` | Служебное состояние целостности инвентаря |

Экземпляр предмета может отличаться от каталожного шаблона. Инвентарь учитывает расположение, вложенность, вес и вместимость, экипировку, установки и запечатывание. Проверки действуют на структуру целиком: например, нельзя произвольно удалить контейнер с содержимым. Для канонического представления и изменений используйте `modules/inventory/`; не воспроизводите правила обходом только таблицы `inventory_items`.

Триггеры и SQL-функции инвентаря находятся в `database/migrations/inventory_*_sql.py`. Старый `inventory.validate_retirement()` удалён той же ревизией `8f9a12c3d4e5`.

### villages

| Таблицы | Назначение |
| --- | --- |
| `villages`, `building_types`, `village_buildings` | Деревни и сооружения |
| `village_awareness`, `village_mission_statistics` | Направленная осведомлённость и результаты миссий |
| `village_budget_transactions` | Журнал операций казны |
| `building_staff`, `organization_members`, `village_changes`, `village_documents` | Состав, организации, история управления и документы |
| `atlas_building_placements`, `atlas_building_viewers` | Размещение объектов на карте и права видимости |

Сведения A о B не равны сведениям B о A. Наличие здания в БД не гарантирует его отображение каждому игроку: учитываются размещение, права и режим видимости. Файлы геометрии карты хранятся отдельно в релизе атласа.

### workflow

`requests` — общий заголовок заявки. Типизированные таблицы содержат дополнительные сведения о конкретной операции, а таблицы эффектов — предполагаемые последствия.

| Группа | Таблицы |
| --- | --- |
| Регистрация и профиль | `character_registration_request_details`, `character_profile_request_details` |
| Посты и техники | `post_request_details`, `combat_technique_request_details`, `social_technique_request_details` |
| Инвентарь | `inventory_request_details`, `inventory_request_items` |
| Миссии и бои | `mission_request_details`, `mission_request_participants`, `battle_request_details`, `battle_request_participants` |
| Команды и здания | `team_request_details`, `team_request_members`, `building_request_details` |
| Последствия | `request_stat_effects`, `request_statistics_effects`, `request_wallet_effects`, `request_reputation_effects`, `request_class_effects`, `request_element_effects`, `request_feature_effects`, `request_technique_effects`, `request_village_budget_effects`, `request_awareness_effects`, `request_inventory_effects` |
| Черновики и импорт | `workflow_drafts`, `dossier_imports`, `dossier_import_sources`, `dossier_sources`, `approved_dossiers`, `request_payloads` |
| Каталоги | `catalog_changes`, `lineage_catalog_origins`, `catalog_source_documents`, `catalog_entry_origins`, `combat_technique_imports` |
| Доставка и файлы | `notification_outbox`, `attachments` |

Наличие detail-таблицы не означает, что игрок может создать этот тип заявки через меню. Допустимые комбинации и сценарии определяются моделями, миграциями и `modules/workflow/`.

## Пример жизненного цикла заявки

Игрок отправляет ссылку на пост. Сервис проверяет владельца, текущего персонажа и повторную отправку; сохраняет заявку и детали поста. Администратор проверяет область доступа и задаёт поддерживаемые эффекты. При одобрении workflow блокирует необходимые записи, проверяет состояние и применяет изменения; события доставки сохраняются в outbox. Telegram-воркер доставляет уведомления отдельно от пользовательского запроса.

Не используйте статус заявки как замену игровому состоянию: ожидающие или отклонённые изменения не должны появляться в утверждённом досье. Для проверки итогового результата используйте прикладные запросы персонажа.

## Диагностика

В `psql` можно безопасно изучить фактическую схему без изменения данных:

```sql
SELECT table_schema, table_name
FROM information_schema.tables
WHERE table_schema IN ('auth', 'shinobi', 'inventory', 'villages', 'workflow')
ORDER BY table_schema, table_name;

SELECT version_num FROM alembic_version;
```

Для полного описания ограничений и функций снимите schema-only дамп той базы, которую исследуете, без публикации секретов:

```sh
pg_dump --schema-only --no-owner --no-privileges -d sw_db > schema.sql
```

Параметры подключения задайте отдельно. Такой дамп не заменяет миграции. Не изменяйте напрямую роли, эффекты, остатки кошелька и структуру вложенного инвентаря на рабочей БД без согласованной миграции или штатного сценария.

См. [разработку](development.md) и [резервное копирование](../deploy/README.md#данные-и-резервное-копирование).
