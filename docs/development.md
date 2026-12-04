# Разработка Shinobi Way

## Локальное окружение

Используйте Python 3.11 или 3.12 и Poetry 2.2. Установка и создание рабочих конфигураций описаны
в [README](../README.md#установка-и-запуск). Команды ниже выполняются из корня репозитория.
Исходники используют `src` layout, поэтому перед запуском установите проект.

Для прямого запуска ASGI установите `CONFIG_PATH` с путём к конфигурации API, затем выполните:

```shell
poetry run uvicorn sw_bot.interfaces.http.factory:create_app --factory --host 0.0.0.0 --port 8080
```

## Миграции

SQLAlchemy-модели находятся в `src/sw_bot/database/models`, миграции — в
`src/sw_bot/database/migrations`. Ревизии и шаблон Alembic включаются в Python-пакет.
Миграции читают только раздел `db` конфигурации и не зависят от интерфейса.

```shell
poetry run alembic -c alembic.ini -x config_path=config.yaml upgrade head
poetry run alembic -c alembic.ini -x config_path=config.yaml check
```

Без `-x config_path` используется `CONFIG_PATH`, затем `config.yaml` рядом с `alembic.ini`.
Для подготовки новой ревизии после изменения моделей:

```shell
poetry run alembic -c alembic.ini -x config_path=config.yaml revision --autogenerate
```

Проверьте сгенерированную ревизию перед применением: SQL-триггеры, представления и начальные данные
задаются в миграциях явно.

## Проверки

```shell
poetry check --lock
poetry run isort --check-only src/sw_bot tests
poetry run black --check src/sw_bot tests
poetry run pylint --persistent=n src/sw_bot
poetry run python -m unittest discover -s tests -t . -v
poetry build
```

Makefile содержит сокращения этих команд. CI выполняет проверки и сборку на Python 3.11 и 3.12.
Тесты проверяют границы зависимостей, импорт без конфигурации, повторное создание приложений
и диспетчеров, освобождение ресурсов, commit/rollback и контракт моделей.

## Проверки на PostgreSQL

Укажите параметры одноразовой БД в отдельном YAML-файле, примените миграции и передайте тестам DSN
к той же БД.

```powershell
poetry run alembic -c alembic.ini -x config_path=config.test.yaml upgrade head
poetry run alembic -c alembic.ini -x config_path=config.test.yaml check
$env:SW_INVENTORY_TEST_URL = "postgresql://user:password@127.0.0.1:5432/disposable_database"
poetry run python -m unittest tests.db.test_schema_cleanup_postgres tests.db.test_canonical_inventory_postgres -v
```

Остальные модули в `tests/db` указывают свои переменные для подключения и требования к тестовой БД.

Фикстура `tests/fixtures/dossiers/kubi_beniko.json` используется для загрузки и обратного чтения
профиля, характеристик, классов, стихий, репутации, статистики, особенностей и вложенного инвентаря.
Она не входит в production seed.

Для проверки отката начальной миграции на этой же одноразовой БД:

```shell
poetry run alembic -c alembic.ini -x config_path=config.test.yaml downgrade base
```

Эта команда удаляет все пять игровых схем вместе с данными.
Развёртывание и работа Compose описаны в [руководстве развёртывания](../deploy/README.md).
