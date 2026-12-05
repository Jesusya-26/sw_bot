# Shinobi Way

Shinobi Way — Telegram-бот и Mini App для ролевой игры.

Игроки регистрируются, загружают досье, отправляют игровые посты и заявки.
В Mini App доступны личный кабинет, карта мира, справочники и рабочее место
администратора. Telegram-бот и HTTP API работают отдельными процессами и
используют общие прикладные сервисы.

## С чего начать

Выберите сценарий:

- [Игрок или администратор](docs/bot-guide.md) — меню бота, досье, посты,
  заявки, деревни и права.
- [Первый локальный запуск](docs/first-launch.md) — Docker Compose на Windows.
- [Разработка](docs/development.md) — окружение, миграции и проверки.
- [Серверное развёртывание](deploy/README.md) — Linux, мониторинг, логи и
  обновление Compose-стека.

Для понимания устройства проекта:

- [Архитектура](docs/architecture.md) — границы компонентов, доступ и
  транзакции.
- [Схема данных](docs/database_schema.md) — PostgreSQL-схемы и заявки.

## Запуск из исходников

Нужны Python 3.11 или 3.12, Poetry 2.2, PostgreSQL и MinIO. Команды выполняются
из корня репозитория.

## Установка и запуск

Для запуска из исходников нужны Python 3.11 или 3.12, Poetry 2.2, PostgreSQL и MinIO.
Команды выполняются из корня репозитория.

```shell
poetry install --all-extras --with dev
poetry run sw-api config-example --config_path config.example.api.yaml
poetry run sw-bot config-example --config_path config.example.bot.yaml
```

Скопируйте `config.example.api.yaml` в `config.yaml`, а `config.example.bot.yaml` —
в `config.bot.yaml`. Укажите подключение к PostgreSQL и параметры закрытого
бакета MinIO в обоих файлах. Секреты можно передать через `!env(NAME)`.
Для бота и проверки сессий Mini App задайте один и тот же
`TELEGRAM_BOT_TOKEN` в окружении обоих процессов.

Примените миграции и запустите нужный интерфейс:

```shell
poetry run alembic -c alembic.ini -x config_path=config.yaml upgrade head
poetry run sw-api launch --config_path config.yaml
poetry run sw-bot launch --config_path config.bot.yaml
```

Команды API и Telegram запускаются в отдельных терминалах.

Для установки только одного интерфейса доступны `poetry install -E api` и
`poetry install -E bot`.
