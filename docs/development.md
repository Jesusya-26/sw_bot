# Разработка ШBot

## Окружение

Требуются Python 3.11–3.12 и Poetry 2.4.1 (версия в CI). Все команды, если не указано иное, выполняются из корня репозитория.

```sh
poetry install --all-extras --with dev
poetry run sw-api config-example --config_path config.yaml
poetry run sw-bot config-example --config_path config.bot.yaml
```

Не перезаписывайте уже настроенные YAML-файлы генератором примеров. Заполните разделы `db` и `storage` в обеих конфигурациях, а для бота — также `bot`. Секреты можно задавать через строки `!env(NAME)`. API использует `TELEGRAM_BOT_TOKEN` из окружения для проверки Telegram-сессий; он должен совпадать с токеном бота.

PostgreSQL и MinIO удобно поднять через локальный Compose ([инструкция](first-launch.md)). Если Python работает на хосте, используйте адреса хоста, а не имена контейнеров: PostgreSQL `127.0.0.1:55447`, MinIO `127.0.0.1:19000`. Файл `deploy/configs/local.host.yaml` служит примером для запуска бота с хоста; для API нужна конфигурация с разделом `api`.

При загрузке секретов для запуска с хоста переменные должны быть доступны самому Python-процессу; параметр Compose `--env-file` не экспортирует их в отдельный терминал.

## Запуск процессов

```sh
poetry run alembic -c alembic.ini -x config_path=config.yaml upgrade head
poetry run sw-api launch --config_path config.yaml
```

В другом терминале:

```sh
poetry run sw-bot launch --config_path config.bot.yaml
```

Для запуска API напрямую через Uvicorn задайте `CONFIG_PATH=config.yaml` в окружении и выполните:

```sh
poetry run uvicorn sw_bot.interfaces.http.factory:create_app --factory --host 127.0.0.1 --port 8080
```

Отдельный frontend-процесс не нужен: статические файлы находятся в `src/sw_bot/interfaces/http/web/`. Swagger доступен по `/api/docs`, OpenAPI — по `/api/openapi`. Маршруты Mini App намеренно исключены из публичной схемы OpenAPI; их контракт следует проверять по HTTP-роутерам и вызывающему JS.

## Служебные команды

| Команда | Назначение |
| --- | --- |
| `sw-api config-example`, `sw-api launch` | Генерация конфигурации и запуск HTTP |
| `sw-bot config-example`, `sw-bot launch` | Генерация конфигурации и polling |
| `sw-bot bootstrap-superadmin --telegram-id ID` | Выдача начальной роли в БД |
| `sw-storage-migrate --help` | Миграция файлового хранилища |
| `sw-villages-import --help` | Импорт данных деревень из Telegram-экспорта с предпросмотром |
| `sw-world-map-publish --help` | Подготовка релиза атласа из JSON редактора |

Запускайте команды через `poetry run`. Для импорта деревень сначала получите план и проверьте его; `--apply` требует сохранённый план с ожидаемым состоянием. Не применяйте импорт к рабочей базе без резервной копии. Каталоги также имеют административные HTTP-интерфейсы; отдельная команда `sw-catalog-import` сейчас в entry points отсутствует.

## Миграции

Модели находятся в `src/sw_bot/database/models/`, ревизии — в `src/sw_bot/database/migrations/versions/`. Alembic читает раздел `db`; путь задаётся через `-x config_path=...`, затем `CONFIG_PATH`, затем `config.yaml` рядом с `alembic.ini`.

```sh
poetry run alembic -c alembic.ini -x config_path=config.yaml current
poetry run alembic -c alembic.ini -x config_path=config.yaml heads
poetry run alembic -c alembic.ini -x config_path=config.yaml revision --autogenerate
poetry run alembic -c alembic.ini -x config_path=config.yaml upgrade head
poetry run alembic -c alembic.ini -x config_path=config.yaml check
```

Проверяйте автогенерацию вручную: триггеры, SQL-функции, представления и seed-данные задаются отдельно. `alembic check` не заменяет проверку этих объектов. Не изменяйте уже применённую ревизию для исправления рабочей базы.

## Проверки

```sh
poetry check --lock
poetry run isort --check-only src/sw_bot tests
poetry run black --check src/sw_bot tests
poetry run pylint --persistent=n --fail-under=9.9 --fail-on=F,E src/sw_bot
poetry run python -m unittest discover -s tests -t . -v
poetry build
```

На системах с Make доступны `make format`, `make check`, `make test`, `make build`. CI в `.github/workflows/ci.yaml` выполняет проверки и сборку для поддерживаемых версий Python.

Тесты разделены по областям: `tests/business` — игровые сценарии, `tests/db` — ограничения и миграции, `tests/telegram` — диалоги и кнопки, `tests/runtime` — запуск и HTTP, `tests/architecture` — зависимости, `tests/ui` — браузерные сценарии и геометрия интерфейса. Для PostgreSQL-тестов используйте отдельную одноразовую БД. Например, в PowerShell:

```powershell
poetry run alembic -c alembic.ini -x config_path=config.test.yaml upgrade head
$env:SW_INVENTORY_TEST_URL = 'postgresql://user:password@127.0.0.1:5432/disposable_database'
poetry run python -m unittest tests.db.test_schema_cleanup_postgres tests.db.test_canonical_inventory_postgres -v
```

У остальных PostgreSQL-тестов могут быть свои переменные и требования. Пропущенный тест не считается проверенным. `downgrade base` удаляет игровые схемы и данные — используйте только в одноразовой БД.

При изменении сценария проверяйте не только результат сервиса, но и доступ, повторную отправку, конфликт изменений, отказ и отображение в обоих интерфейсах, где сценарий доступен. Тексты интерфейса редактируются по [отдельной инструкции](../src/sw_bot/messages/EDITING.md).
