# Локальный запуск ШBot через Docker Compose

Для разработки и проверки используйте `deploy/docker-compose.local.yaml`, а не серверный Compose. Локальный стек не запускает Grafana, OpenSearch и другие компоненты мониторинга. Python на хосте не нужен.

Ниже команды PowerShell из корня репозитория. На Linux/macOS вместо переменной `$compose` можно каждый раз указывать `--env-file deploy/.env.local -f deploy/docker-compose.local.yaml`.

## 1. Настройки

Установите Docker с Compose v2 (на Windows — Docker Desktop с Linux containers). Проверьте, что запущен Docker Engine:

```powershell
docker version
docker compose version
```

Создайте локальный файл окружения:

```powershell
if (-not (Test-Path deploy/.env.local)) {
    Copy-Item deploy/.env.local.example deploy/.env.local
}
notepad deploy/.env.local
```

| Переменная | Что указать |
| --- | --- |
| `DB_PASSWORD` | Пароль локального PostgreSQL |
| `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD` | Учётная запись оператора MinIO |
| `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` | Отдельная учётная запись приложения |
| `TELEGRAM_BOT_TOKEN` | Токен тестового бота от [BotFather](https://t.me/BotFather) |
| `DOSSIER_EDITOR_URL` | HTTPS-адрес `/app/dossier`, если нужен вход в Mini App из Telegram |
| `WORLD_MAP_ENABLED`, `WORLD_MAP_3D_ENABLED` | Флаги карты и её 3D-режима; по умолчанию `1` |

Не используйте токен работающего production-бота. Два polling-процесса с одинаковым токеном конфликтуют. Файл окружения с секретами не коммитьте.

```powershell
$compose = @('--env-file', 'deploy/.env.local', '-f', 'deploy/docker-compose.local.yaml')
docker compose @compose config --quiet
```

В новой сессии PowerShell заново задайте `$compose`.

## 2. База, хранилище и миграции

```powershell
docker compose @compose --profile bot build bot minio minio-init
docker compose @compose --profile tools up -d database minio minio-init migrator
docker compose @compose ps -a
docker compose @compose logs --tail=100 minio-init migrator
```

При первом запуске MinIO собирается из исходников, поэтому сборке нужен доступ в интернет. `database` и `minio` должны работать и быть healthy; `minio-init` и `migrator` — завершиться с кодом 0. `minio-init` подготавливает закрытый бакет `shinobi-dossiers` и учётную запись приложения. Миграции создают схему и предусмотренные ими начальные данные, но не импортируют досье игроков.

## 3. Первый суперадминистратор

После успешных миграций выполните команду, подставив числовой Telegram ID нужного аккаунта (не username):

```powershell
docker compose @compose --profile bot run --rm --no-deps bot sw-bot bootstrap-superadmin --telegram-id 123456789
```

Команда работает с локальной БД и использует `CONFIG_PATH` из Compose. Повторный запуск для того же пользователя не создаёт дубликат аккаунта. Роль сама по себе не снимает блокировку.

## 4. Бот и Mini App

```powershell
docker compose @compose --profile bot up -d bot
docker compose @compose logs --tail=100 bot
```

Откройте личный чат с ботом и отправьте `/start`. У суперадминистратора доступно администрирование даже без собственного персонажа. Команды `/ping` и `/ping_db` проверяют работу бота и подключение к БД.

Если нужен веб-интерфейс:

```powershell
docker compose @compose --profile bot --profile editor up -d bot editor
```

| Сервис | Адрес с хоста |
| --- | --- |
| PostgreSQL | `127.0.0.1:55447`, база `sw_db`, пользователь `postgres` |
| MinIO API | `127.0.0.1:19000` |
| MinIO Console | `http://127.0.0.1:19001` |
| HTTP API | `http://127.0.0.1:58080` |

Проверка API: `http://127.0.0.1:58080/health_check/ping` и `/health_check/ping_db`. Атлас можно открыть по `/app/map`, если он включён.

Для входа в защищённый кабинет обычного HTTP-адреса недостаточно: нужен публичный HTTPS reverse proxy или туннель к порту 58080, настроенный URL `/app/dossier` и запуск из Telegram. API и бот должны использовать один токен. После правки `.env.local` пересоздайте затронутые контейнеры.

## 5. Проверка сценария

С другого Telegram-аккаунта отправьте анкету и пост о происхождении. Одобрите заявку, загрузите небольшое текстовое досье, проверьте распознанные данные и отправьте его на рассмотрение. После одобрения проверьте карточку персонажа, отправку поста и изменение досье. Для кабинета игрока потребуется SHINOBIPASS или соответствующая административная роль.

## Остановка и диагностика

```powershell
docker compose @compose ps -a
docker compose @compose logs -f --tail=100 bot editor
docker compose @compose --profile bot --profile editor --profile tools down
```

Обычный `down` сохраняет именованные тома `postgres-data` и `minio-data` проекта `sw-local`. Не используйте `down -v`, если хотите сохранить данные. Если меняли пароль уже инициализированного PostgreSQL, одного изменения переменной недостаточно — нужно изменить пароль роли в самой БД.

Профиль `tools` содержит также сервис `catalog`, но его текущая команда `sw-catalog-import` не зарегистрирована в `pyproject.toml`. До исправления Compose используйте только явно выбранные сервисы, а не запуск всего профиля `tools`.
