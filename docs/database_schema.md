# Схема базы данных Shinobi Way

## 1. Назначение и границы

PostgreSQL хранит состояние игроков, персонажей и деревень, заявки, черновики и метаданные вложений. Содержимое загруженных файлов хранится в закрытом бакете MinIO.

Прикладные таблицы распределены по пяти PostgreSQL-схемам.

| Схема | Что хранится |
|---|---|
| `auth` | Telegram-пользователи, суперадминистраторы и администраторы деревень |
| `shinobi` | Персонажи, справочники развития, техники, посты, команды, миссии и бои |
| `inventory` | Каталог предметов, экземпляры предметов и их индивидуальные модификации |
| `villages` | Деревни, здания, текущая осведомлённость, статистика миссий и бюджет |
| `workflow` | Заголовки заявок, типизированные детали и заранее утверждаемые последствия |

В PostgreSQL нет универсального RBAC и RLS. Прикладные политики определяют доступ по данным БД:

1. любой незаблокированный `auth.telegram_users` — игрок;
2. запись в `auth.village_admins` — администратор указанной деревни;
3. роль проверяющего анкет даёт доступ к очереди регистрации;
4. `auth.telegram_users.is_superadmin = true` — суперадминистратор.

Блокировка пользователя запрещает игровые операции при любой роли. Владение персонажем проверяется отдельно от административных прав. Разделы о применении заявок описывают контракт хранения и транзакций.

Суррогатные первичные ключи в игровых таблицах обычно используют `bigint` с `identity`. В таблицах связей встречаются составные ключи. Для временных отметок используется `timestamptz`, для дробных игровых величин — `numeric`, для целых сумм в рё — `bigint`. Типизированные столбцы и PostgreSQL enum задают основные игровые ограничения. JSONB используется, например, в черновиках, снимках досье и свойствах модификаций.

## 2. Связи между схемами

```mermaid
flowchart LR
    auth[auth<br/>пользователи и администраторы]
    shinobi[shinobi<br/>персонажи и игровые итоги]
    inventory[inventory<br/>имущество персонажей]
    villages[villages<br/>деревни и бюджет]
    workflow[workflow<br/>заявки и последствия]

    auth --> shinobi
    auth --> villages
    villages --> shinobi
    shinobi --> inventory
    auth --> workflow
    shinobi --> workflow
    inventory --> workflow
    villages --> workflow
    workflow -->|source_request_id| shinobi
    workflow -->|source_request_id / request_id| inventory
    workflow -->|source_request_id / request_id| villages
```

`source_request_id` в итоговых доменных записях отвечает на простой вопрос: «какой заявкой создан этот итог». Это не универсальный аудит и не история всех изменений.

## 3. Схема `auth`

```mermaid
erDiagram
    TELEGRAM_USERS ||--o{ CHARACTERS : owns
    TELEGRAM_USERS ||--o{ VILLAGE_ADMINS : administers
    VILLAGES ||--o{ VILLAGE_ADMINS : has

    TELEGRAM_USERS {
        bigint user_id PK
        bigint telegram_id UK
        string username
        string first_name
        string last_name
        boolean is_blocked
        boolean is_superadmin
    }
    VILLAGE_ADMINS {
        bigint user_id PK,FK
        bigint village_id PK,FK
        timestamptz assigned_at
    }
```

### `auth.telegram_users`

Одна строка на Telegram-аккаунт. `telegram_id` уникален. `is_blocked` запрещает игровые действия на прикладном уровне. `is_superadmin` даёт доступ ко всем деревням и глобальным каталогам. Username и отображаемое имя могут меняться и не используются как ключи.

### `auth.village_admins`

Связь многие-ко-многим между пользователями и деревнями. Составной первичный ключ `(user_id, village_id)` не позволяет назначить одну и ту же роль дважды. Один пользователь может администрировать несколько деревень.

## 4. Схема `shinobi`

```mermaid
erDiagram
    TELEGRAM_USERS ||--o{ CHARACTERS : owns
    VILLAGES ||--o{ CHARACTERS : home
    RANKS ||--o{ CHARACTERS : rank
    CLANS ||--o{ CHARACTERS : clan
    CHARACTERS ||--o{ CHARACTER_STATS : has
    STAT_TYPES ||--o{ CHARACTER_STATS : defines
    CHARACTERS ||--o{ CHARACTER_CLASSES : has
    CLASSES ||--o{ CHARACTER_CLASSES : defines
    CHARACTERS ||--o{ CHARACTER_ELEMENTS : has
    ELEMENTS ||--o{ CHARACTER_ELEMENTS : defines
    CHARACTERS ||--o{ CHARACTER_FEATURES : has
    CHARACTERS ||--|| CHARACTER_WALLETS : owns
    CHARACTERS ||--o{ CHARACTER_REPUTATIONS : has
    VILLAGES ||--o{ CHARACTER_REPUTATIONS : measures
    CHARACTERS ||--o{ CHARACTER_COMBAT_TECHNIQUES : knows
    COMBAT_TECHNIQUES ||--o{ CHARACTER_COMBAT_TECHNIQUES : catalog
    CHARACTERS ||--o{ CHARACTER_SOCIAL_TECHNIQUES : knows
    SOCIAL_TECHNIQUES ||--o{ CHARACTER_SOCIAL_TECHNIQUES : catalog
```

### Справочники

| Таблица | Содержимое |
|---|---|
| `ranks` | Код, отображаемое название, порядок и короткое описание ранга |
| `clans` | Название и описание клана; деревня может быть `NULL` для независимого клана |
| `classes` | Небольшой каталог классов персонажа |
| `elements` | Стихии и тип элемента: простая чакра, Инь, Ян, базовая стихия или кеккей генкай |
| `stat_types` | Код, название, тип и порядок вывода характеристики |

Справочники содержат только данные, нужные для карточки и проверок ссылочной целостности. Правила получения рангов, классов и стихий в них не записываются.

### Профиль и развитие персонажа

| Таблица | Как хранится |
|---|---|
| `characters` | Владелец, имя, возраст, рост, вес, деревня, ранг, клан, статус, активность, биография и заметка |
| `character_stats` | Одна строка на пару персонаж–характеристика; отдельно `base_value`, `bonus_value`, `temporary_value` |
| `character_classes` | Выданные классы; отдельный ID позволяет хранить факт и дату получения |
| `character_elements` | Выданные стихии, способ выдачи и дата |
| `character_reputations` | Текущее числовое отношение конкретной деревни к персонажу |
| `character_features` | Особенности, травмы, печати, проклятия, благословения и титулы; снятая особенность остаётся с `is_active = false` |
| `character_wallets` | Один текущий баланс рё на персонажа |
| `character_battle_statistics` | Текущие счётчики побед, поражений и ничьих |
| `character_mission_statistics` | Текущие успехи и провалы по рангу миссии |

Пользователь может иметь несколько персонажей. Частичный уникальный индекс `characters_one_active_per_user_idx` применяется только к строкам с `is_active = true`, поэтому активным может быть не более одного персонажа пользователя.

В досье приложение вычисляет итоговое значение характеристики из базового значения, постоянного и временного бонусов и модификаторов экипировки.

### Техники

| Таблица | Как хранится |
|---|---|
| `combat_techniques` | Название, ранг, тип, чакра активации и поддержания, требуемый контроль, описание и персонаж-автор |
| `social_techniques` | Уникальное название, категория, признак базовой техники и описание |
| `character_combat_techniques` | Связь персонажа с каталогом, состояние изучения и число тренировочных постов |
| `character_social_techniques` | Связь персонажа с одной канонической записью каталога |

Формул и версий техник нет. Различия текста одной социальной техники в досье не создают новую сущность.

### Посты, команды, миссии и бои

```mermaid
erDiagram
    CHARACTERS ||--o{ CHARACTER_POSTS : writes
    VILLAGES ||--o{ TEAMS : owns
    TEAMS ||--o{ TEAM_MEMBERS : includes
    CHARACTERS ||--o{ TEAM_MEMBERS : joins
    VILLAGES ||--o{ MISSIONS : assigns
    MISSIONS ||--o{ MISSION_PARTICIPANTS : includes
    CHARACTERS ||--o{ MISSION_PARTICIPANTS : performs
    BATTLES ||--o{ BATTLE_PARTICIPANTS : includes
    CHARACTERS ||--o{ BATTLE_PARTICIPANTS : fights
```

| Таблица | Как хранится |
|---|---|
| `character_posts` | Один персонаж-владелец, `solo/co_role`, URL, дата публикации, статус и решение проверяющего |
| `teams` | Деревня, название, специализация и состояние команды |
| `team_members` | Участник, его роль и дата вступления |
| `missions` | Итоговая карточка: деревня, ранг, тип, описание, URL, статус, результат, суммарная награда и даты |
| `mission_participants` | Итог каждого персонажа, роль, награда и заметка |
| `battles` | Итоговая карточка: судья, URL, статус, краткое резюме и дата |
| `battle_participants` | Сторона и итог каждого участника |

Раунды, ходы и скрытые судейские решения не сохраняются.

## 5. Схема `inventory`

```mermaid
erDiagram
    CHARACTERS ||--o{ INVENTORY_ITEMS : owns
    ITEM_TEMPLATES ||--o{ INVENTORY_ITEMS : instantiates
    INVENTORY_ITEMS ||--o{ INVENTORY_ITEMS : contains
    INVENTORY_ITEMS ||--o{ ITEM_MODIFICATIONS : modified_by
    CHARACTERS ||--o{ ITEM_MODIFICATIONS : authored

    ITEM_TEMPLATES {
        bigint item_template_id PK
        string name
        enum category
        numeric weight
        bigint price_ryo
        numeric pack_size
        boolean is_container
        numeric capacity
    }
    INVENTORY_ITEMS {
        bigint inventory_item_id PK
        bigint character_id FK
        bigint parent_item_id FK
        enum location
        numeric quantity
        enum condition
        numeric durability
    }
```

### `inventory.item_templates`

Каталог видов предметов: стабильный `code`, название, категория, вес одной единицы, цена, размер пачки, признак стека, признак контейнера, вместимость, описание и активность записи. Шаблон не является владением.

### `inventory.inventory_items`

Предмет или стек у конкретного персонажа. `quantity` задаёт количество единиц шаблона, `location` — место хранения (`carried`, `equipped` или `storage`), а `parent_item_id` связывает вложенный предмет с контейнером. `equipment_slot` можно указать для экипированного предмета верхнего уровня. Экипировка без указанного слота также допустима.

Составной внешний ключ `(character_id, parent_item_id)` гарантирует, что родитель принадлежит тому же персонажу. Триггер дополнительно запрещает:

- помещать предмет внутрь самого себя или создавать цикл любой глубины;
- помещать предмет в шаблон без `is_container`;
- количество неравное единице у нестакаемого предмета;
- количество неравное единице у индивидуально модифицированного предмета.

### `inventory.item_modifications`

Индивидуальная модификация конкретного экземпляра: тип, название, описание, автор и опциональные редкие свойства в `properties`. Модификация возможна только у предмета с количеством `1`.

Перемещение между `carried`, `storage`, экипировкой и контейнерами не требует заявки, пока не меняются владелец и состав имущества.

## 6. Схема `villages`

```mermaid
erDiagram
    VILLAGES ||--o{ VILLAGE_AWARENESS : source
    VILLAGES ||--o{ VILLAGE_AWARENESS : target
    VILLAGES ||--o{ VILLAGE_MISSION_STATISTICS : summarizes
    VILLAGES ||--o{ VILLAGE_BUILDINGS : owns
    BUILDING_TYPES ||--o{ VILLAGE_BUILDINGS : classifies
    VILLAGES ||--o{ VILLAGE_BUDGET_TRANSACTIONS : has
    REQUESTS ||--o{ VILLAGE_BUDGET_TRANSACTIONS : approves
    TELEGRAM_USERS ||--o{ VILLAGE_BUDGET_TRANSACTIONS : executes
```

| Таблица | Как хранится |
|---|---|
| `villages` | Код, короткое и полное имя, описание, статус и текущий бюджет |
| `village_awareness` | Направленная пара источник–цель и текущее значение; A→B не равно B→A |
| `village_mission_statistics` | Текущие успехи/провалы деревни по рангу миссии |
| `building_types` | Небольшой справочник типов зданий |
| `village_buildings` | Деревня, тип, имя, описание, статус и последнее посещение |
| `village_budget_transactions` | Неизменяемые подписанные операции бюджета |

Отдельных экономических настроек, периодов дохода и журнала посещений нет. История посещений при необходимости читается из одобренных заявок `building`; в здании хранится только `last_visited_at`.

### Бюджет

Каждая бюджетная операция содержит `amount_ryo`, `balance_before_ryo`, `balance_after_ryo`, категорию, описание, заявку, исполнителя и дату. Положительная сумма пополняет бюджет, отрицательная списывает.

При `INSERT` триггер `villages.apply_budget_transaction`:

1. блокирует строку деревни `FOR UPDATE`;
2. берёт фактический текущий бюджет;
3. рассчитывает остаток до и после;
4. запрещает отрицательный остаток;
5. записывает оба остатка в транзакцию;
6. обновляет `villages.budget_ryo` в той же транзакции.

Прямой `UPDATE villages.villages SET budget_ryo = ...` блокируется. Уже созданную транзакцию нельзя изменить или удалить; исправление — новая операция с обратным знаком. Благодаря блокировке конкурентные операции одной деревни сериализуются, а разные деревни не блокируют друг друга.

## 7. Схема `workflow`

### Общий заголовок

`workflow.requests` хранит:

- `request_type` — тип события из PostgreSQL enum;
- `status` — `pending`, `approved`, `rejected` или `cancelled`;
- отправителя;
- необязательных персонажа и деревню, определяющих предмет и очередь заявки;
- ссылку на внешний материал и комментарий отправителя;
- проверяющего, комментарий решения и время решения.

После создания заголовок, detail-строки и эффекты нельзя редактировать. Разрешён только один переход из `pending` в финальный статус. Финальную заявку нельзя изменить или удалить. Для исправления отклонённой заявки создаётся новая.

Прямое действие администратора должно записываться тем же способом: в одной транзакции создаются pending-заголовок, детали и последствия, выполняется проверка/применение и заявка сразу финализируется как `approved`.

```mermaid
erDiagram
    REQUESTS ||--o| CHARACTER_PROFILE_REQUEST_DETAILS : character_profile
    REQUESTS ||--o| POST_REQUEST_DETAILS : post
    REQUESTS ||--o| COMBAT_TECHNIQUE_REQUEST_DETAILS : combat_technique
    REQUESTS ||--o| SOCIAL_TECHNIQUE_REQUEST_DETAILS : social_technique
    REQUESTS ||--o| INVENTORY_REQUEST_DETAILS : inventory
    REQUESTS ||--o{ INVENTORY_REQUEST_ITEMS : items
    REQUESTS ||--o| MISSION_REQUEST_DETAILS : mission
    REQUESTS ||--o{ MISSION_REQUEST_PARTICIPANTS : participants
    REQUESTS ||--o| BATTLE_REQUEST_DETAILS : battle
    REQUESTS ||--o{ BATTLE_REQUEST_PARTICIPANTS : participants
    REQUESTS ||--o| TEAM_REQUEST_DETAILS : team
    REQUESTS ||--o{ TEAM_REQUEST_MEMBERS : members
    REQUESTS ||--o| BUILDING_REQUEST_DETAILS : building
    REQUESTS ||--o{ REQUEST_STAT_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_WALLET_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_REPUTATION_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_CLASS_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_ELEMENT_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_FEATURE_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_TECHNIQUE_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_VILLAGE_BUDGET_EFFECTS : effects
    REQUESTS ||--o{ REQUEST_AWARENESS_EFFECTS : effects
```

### Detail-таблицы

| Таблица | Назначение |
|---|---|
| `character_profile_request_details` | Операция и предлагаемый итоговый профиль персонажа типизированными полями |
| `post_request_details` | Персонаж, `solo/co_role`, URL, дата и комментарий |
| `combat_technique_request_details` | Изучение, создание, правка каталога, удаление или прогресс боевой техники |
| `social_technique_request_details` | Выдача, удаление или создание записи ограниченного каталога |
| `inventory_request_details` | Вид операции и исходный/целевой персонажи |
| `inventory_request_items` | Шаблон либо существующий экземпляр, количество, цена и индивидуальные параметры |
| `mission_request_details` | Создание, завершение или отмена миссии и её итоговая карточка |
| `mission_request_participants` | Участники, роли, результаты и индивидуальные награды |
| `battle_request_details` | Итог боя, URL, дата, деревня и судья |
| `battle_request_participants` | Стороны и индивидуальные результаты |
| `team_request_details` | Создание/изменение/расформирование команды |
| `team_request_members` | Добавление, удаление или изменение роли участников |
| `building_request_details` | Создание, изменение, посещение, статус или архивирование здания |

У типов `village_budget`, `village_awareness` и `manual_adjustment` отдельной detail-таблицы нет: их содержание полностью выражается типизированными эффектами. Для `manual_adjustment` обязателен комментарий с причиной.

### Таблицы последствий

| Таблица | Последствие |
|---|---|
| `request_stat_effects` | Дельта базового, бонусного или временного компонента характеристики |
| `request_wallet_effects` | Изменение кошелька персонажа на подписанную сумму |
| `request_reputation_effects` | Изменение репутации персонажа в деревне |
| `request_class_effects` | Добавление или снятие класса |
| `request_element_effects` | Добавление или снятие стихии |
| `request_feature_effects` | Добавление, изменение или снятие особенности/травмы |
| `request_technique_effects` | Выдача, снятие или тренировочный прогресс боевой/социальной техники |
| `request_village_budget_effects` | Подписанная бюджетная операция с категорией и описанием |
| `request_awareness_effects` | Дельта направленной осведомлённости |

Эффект — не запись аудита. Это заранее видимый результат, который администратор рассматривает вместе с событием.

### Матрица заявок

| `request_type` | Обязательная detail-часть | Типичные эффекты | Изменяемые доменные таблицы |
|---|---|---|---|
| `character_profile` | `character_profile_request_details` | классы, стихии, стартовые статы | `characters`, при необходимости таблицы развития |
| `post` | `post_request_details` | статы, кошелёк, репутация, прогресс техники | `character_posts` и таблицы соответствующих эффектов |
| `combat_technique` | `combat_technique_request_details` | техника/прогресс | каталог и `character_combat_techniques` |
| `social_technique` | `social_technique_request_details` | выдача/снятие | каталог и `character_social_techniques` |
| `inventory` | `inventory_request_details` + минимум один item | кошелёк, бюджет деревни | `inventory_items`, `item_modifications`, кошелёк, бюджет |
| `mission` | `mission_request_details` + участники при наличии | кошелёк, репутация, особенности, статы, бюджет, осведомлённость | `missions`, участники и агрегаты персонажа/деревни |
| `battle` | `battle_request_details` + участники | особенности/травмы, кошелёк, репутация | `battles`, участники и `character_battle_statistics` |
| `team` | `team_request_details` + изменяемые участники | обычно нет | `teams`, `team_members` |
| `building` | `building_request_details` | бюджет при строительстве/ремонте | `village_buildings`, возможно бюджет |
| `village_budget` | минимум один бюджетный эффект | бюджет | `village_budget_transactions`, `villages.budget_ryo` |
| `village_awareness` | минимум один эффект осведомлённости | осведомлённость | `village_awareness` |
| `manual_adjustment` | комментарий + минимум один эффект | любой типизированный эффект | только таблицы перечисленных эффектов |

## 8. Примеры заявок

Ниже показана логическая форма одной транзакции создания и требуемый результат одобрения. Это примеры контракта будущего сервиса, а не публичный API.

### Пост

```text
requests(type=post, subject_character_id=42, subject_village_id=1, external_url=...)
post_request_details(character_id=42, post_type=solo, url=..., posted_at=...)
request_stat_effects(character_id=42, stat=charisma, component=base, delta=1)
request_technique_effects(character_id=42, combat_technique_id=17, action=progress, training_posts_delta=1)
```

После одобрения создаётся `character_posts`, увеличивается нужный компонент стата и прогресс техники.

### Авторская боевая техника

```text
requests(type=combat_technique, subject_character_id=42, subject_village_id=1)
combat_technique_request_details(
  operation=create, character_id=42, name=..., rank=B, technique_type=defense,
  activation_chakra_cost=20, maintenance_chakra_cost=5,
  chakra_control_required=3, description=..., author_character_id=42
)
```

Одобрение создаёт одну запись каталога и связь с персонажем. Формула и версия не создаются.

### Покупка

```text
requests(type=inventory, subject_character_id=42, subject_village_id=1, external_url=...)
inventory_request_details(operation=purchase, target_character_id=42)
inventory_request_items(item_template_id=9, quantity=3, unit_price_ryo=100)
request_wallet_effects(character_id=42, amount_ryo=-300)
request_village_budget_effects(village_id=1, amount_ryo=300, category=purchase, description=...)
```

Одобрение атомарно создаёт имущество, списывает кошелёк и добавляет бюджетную транзакцию.

### Завершение миссии

```text
requests(type=mission, subject_village_id=1, external_url=...)
mission_request_details(operation=complete, mission_id=21, rank=C, result=success, ...)
mission_request_participants(character_id=42, result=success, reward_ryo=500)
mission_request_participants(character_id=57, result=success, reward_ryo=500)
request_wallet_effects(character_id=42, amount_ryo=500)
request_wallet_effects(character_id=57, amount_ryo=500)
request_reputation_effects(character_id=42, village_id=1, delta=2)
request_village_budget_effects(village_id=1, amount_ryo=-1000, category=mission_expense, description=...)
request_awareness_effects(source_village_id=1, target_village_id=3, delta=1)
```

Карточка миссии, участники, оба набора статистики и все награды применяются или откатываются вместе.

### Бой

```text
requests(type=battle, subject_village_id=1, external_url=...)
battle_request_details(judge_user_id=7, happened_at=..., status=completed, summary=...)
battle_request_participants(character_id=42, side=A, result=win)
battle_request_participants(character_id=57, side=B, result=loss)
request_feature_effects(character_id=57, action=add, feature_type=injury, name=..., description=...)
```

После одобрения создаётся итог боя, обновляется статистика участников и добавляется травма.

### Прямая бюджетная корректировка администратора

```text
requests(type=village_budget, subject_village_id=1, submitter_user_id=7, status initially pending)
request_village_budget_effects(
  village_id=1, amount_ryo=-250, category=admin_adjustment,
  description='Исправление ошибочного начисления заявки 315'
)
```

Обработчик должен применить эффект и в той же транзакции поставить `approved`. В бюджетной транзакции сохраняются `request_id=...` и `created_by=7`.

## 9. Одобрение и конкурентный доступ

Сервис одобрения должен выполнять операцию в одной транзакции:

```sql
BEGIN;

SELECT *
FROM workflow.requests
WHERE request_id = :request_id
FOR UPDATE;

-- 1. Убедиться, что status = 'pending'.
-- 2. Повторно проверить полномочия reviewer и все detail/effect-строки.
-- 3. Применить detail-часть и эффекты к доменным таблицам.
-- 4. Бюджетные эффекты вставить в villages.village_budget_transactions.
-- 5. Только после успеха финализировать заявку:
UPDATE workflow.requests
SET status = 'approved',
    reviewer_user_id = :reviewer_user_id,
    decision_comment = :decision_comment,
    decided_at = now()
WHERE request_id = :request_id;

COMMIT;
```

`FOR UPDATE` не даёт двум администраторам одобрить одну заявку. Если любой эффект нарушает ограничение, вся транзакция откатывается и заявка остаётся `pending`. Проверка роли администратора и последовательное применение бизнес-события принадлежат прикладному сервису.

Текущий триггер `workflow.guard_request_child` проверяет статус заголовка без его блокировки.
Поэтому добавление detail/effect-строк тоже должно сначала брать `FOR UPDATE` на заголовке и
повторно проверять `pending`. Без общего протокола блокировок схема допускает гонку между
добавлением эффекта и финализацией заявки. Существующие триггеры запрещают изменение и удаление
уже записанных деталей и эффектов, но не заменяют эту синхронизацию.

При отклонении доменные изменения не выполняются; под блокировкой заполняются `rejected`, проверяющий, комментарий и время. Отмена аналогична, но может не иметь проверяющего.

## 10. Основные запросы вывода

### Активная карточка персонажа

```sql
SELECT c.character_id,
       c.name,
       c.age,
       c.height_cm,
       c.weight_kg,
       v.name AS village,
       r.name AS rank,
       cl.name AS clan,
       w.balance_ryo,
       bs.wins,
       bs.losses,
       bs.draws
FROM shinobi.characters c
LEFT JOIN villages.villages v ON v.village_id = c.village_id
LEFT JOIN shinobi.ranks r ON r.rank_id = c.rank_id
LEFT JOIN shinobi.clans cl ON cl.clan_id = c.clan_id
LEFT JOIN shinobi.character_wallets w ON w.character_id = c.character_id
LEFT JOIN shinobi.character_battle_statistics bs ON bs.character_id = c.character_id
WHERE c.user_id = :user_id AND c.is_active;
```

Записанные значения характеристик можно получить в порядке справочника:

```sql
SELECT st.code, st.name, st.kind,
       s.base_value, s.bonus_value, s.temporary_value
FROM shinobi.character_stats s
JOIN shinobi.stat_types st ON st.stat_type_id = s.stat_type_id
WHERE s.character_id = :character_id
ORDER BY st.sort_order;
```

### Техники персонажа

```sql
SELECT 'combat' AS kind, ct.name, ct.rank::text AS rank,
       cct.status::text AS learning_status, cct.training_posts, ct.description
FROM shinobi.character_combat_techniques cct
JOIN shinobi.combat_techniques ct USING (combat_technique_id)
WHERE cct.character_id = :character_id
UNION ALL
SELECT 'social', st.name, NULL, NULL, NULL, st.description
FROM shinobi.character_social_techniques cst
JOIN shinobi.social_techniques st USING (social_technique_id)
WHERE cst.character_id = :character_id
ORDER BY kind, name;
```

### Инвентарь деревом

```sql
WITH RECURSIVE item_tree AS (
    SELECT i.*, 0 AS depth, ARRAY[i.inventory_item_id] AS path
    FROM inventory.inventory_items i
    WHERE i.character_id = :character_id AND i.parent_item_id IS NULL
  UNION ALL
    SELECT child.*, parent.depth + 1, parent.path || child.inventory_item_id
    FROM inventory.inventory_items child
    JOIN item_tree parent ON parent.inventory_item_id = child.parent_item_id
)
SELECT repeat('  ', depth) || COALESCE(custom_name, t.name) AS display_name,
       item_tree.quantity, item_tree.location, item_tree.equipment_slot,
       t.weight * item_tree.quantity AS own_weight,
       item_tree.path
FROM item_tree
JOIN inventory.item_templates t USING (item_template_id)
ORDER BY path;
```

### Статистика миссий персонажа

```sql
SELECT mission_rank, success_count, failure_count
FROM shinobi.character_mission_statistics
WHERE character_id = :character_id
ORDER BY array_position(ARRAY['D','C','B','A','S']::text[], mission_rank::text);
```

### Карточка деревни

```sql
SELECT v.village_id, v.name, v.full_name, v.description, v.status, v.budget_ryo,
       COALESCE(jsonb_agg(
           jsonb_build_object(
               'name', b.name,
               'type', bt.name,
               'status', b.status,
               'last_visited_at', b.last_visited_at
           ) ORDER BY b.name
       ) FILTER (WHERE b.village_building_id IS NOT NULL), '[]') AS buildings
FROM villages.villages v
LEFT JOIN villages.village_buildings b ON b.village_id = v.village_id
LEFT JOIN villages.building_types bt ON bt.building_type_id = b.building_type_id
WHERE v.village_id = :village_id
GROUP BY v.village_id;
```

Осведомлённость и статистика миссий читаются из `village_awareness` и `village_mission_statistics`; бюджетная история — из `village_budget_transactions ORDER BY created_at DESC, village_budget_transaction_id DESC`.

### Очередь администратора деревни

```sql
SELECT r.request_id, r.request_type, r.subject_character_id,
       c.name AS character_name, r.external_url, r.submitter_comment, r.submitted_at
FROM workflow.requests r
LEFT JOIN shinobi.characters c ON c.character_id = r.subject_character_id
WHERE r.status = 'pending'
  AND EXISTS (
      SELECT 1
      FROM auth.telegram_users u
      WHERE u.user_id = :reviewer_user_id
        AND NOT u.is_blocked
        AND (
            u.is_superadmin
            OR EXISTS (
                SELECT 1
                FROM auth.village_admins va
                WHERE va.user_id = u.user_id
                  AND va.village_id = r.subject_village_id
            )
        )
  )
ORDER BY r.submitted_at, r.request_id;
```

Перед одобрением сервис должен повторить эту проверку внутри транзакции. Суперадминистратор может рассматривать глобальные заявки без `subject_village_id`; деревенский администратор — только очередь своей деревни. Блокировка запрещает рассмотрение заявок в обеих областях.

## 11. Начальные данные

Init-миграция детерминированно создаёт:

- деревни Коноха, Ива и Суна;
- ранги, классы, стихии и типы характеристик;
- типы зданий;
- ограниченный каталог социальных техник.

Боевые техники, предметы, статьи и правила в начальные данные не входят.

## 12. Миграция и контроль целостности

Init-миграция создаёт схемы, enum-типы, таблицы, внешние ключи, индексы, представление, триггеры и seed в одном upgrade. `downgrade` удаляет все пять схем вместе с данными через `DROP SCHEMA ... CASCADE`.

Команды миграций, проверки на одноразовой PostgreSQL-БД и интеграционные фикстуры описаны
в [руководстве разработчика](development.md). Границы Python-пакетов и владение транзакциями —
в [архитектуре](architecture.md).
