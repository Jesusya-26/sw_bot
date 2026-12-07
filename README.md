<h1 align="center">ШBot</h1>

<p align="center">
  <strong>Приложение текстовой ролевой игры Shinobi Way</strong><br>
  Telegram-бот · Mini App · Игровое администрирование
</p>

<p align="center">
  <a href="https://github.com/Jesusya-26/sw_bot/actions/workflows/ci.yaml"><img alt="CI" src="https://github.com/Jesusya-26/sw_bot/actions/workflows/ci.yaml/badge.svg?branch=main"></a>
  <img alt="Python 3.11–3.12" src="https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="PostgreSQL 17" src="https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square&logo=docker&logoColor=white">
</p>

<p align="center">
  <a href="docs/bot-guide.md">Руководство</a> ·
  <a href="docs/first-launch.md">Локальный запуск</a> ·
  <a href="docs/architecture.md">Архитектура</a> ·
  <a href="deploy/README.md">Развёртывание</a>
</p>

ШBot объединяет Telegram-бота и веб-приложение для Shinobi Way — текстовой ролевой игры по вселенной Naruto. Игроки ведут досье персонажей, отправляют игровые посты и заявки, а администрация рассматривает их и обновляет игровое состояние. Приложение также предоставляет справочники, личный кабинет и интерактивный атлас мира.

## Возможности

- **Досье:** регистрация персонажа, импорт существующего досье, характеристики, развитие, особенности, техники, инвентарь, кошелёк и статистика.
- **Игровые действия:** отправка постов, изменения досье, заявки на авторские техники и предметы, участие в миссиях.
- **Администрирование:** рассмотрение заявок, начисления, управление персонажами, справочниками, миссиями, деревнями и правами пользователей.
- **Mini App:** личный кабинет с SHINOBIPASS, оформление и экспорт досье, галерея, 3D-модели персонажей, административное рабочее место.
- **Атлас:** общая карта мира, планы деревень и размещение зданий с учётом прав просмотра.

Игровые решения остаются за ведущими и администрацией. ШBot хранит результаты и проверяет допустимость операций.

## Запуск

Для первого знакомства с проектом достаточно Docker и Docker Compose. [Локальный запуск](docs/first-launch.md) поднимает PostgreSQL, MinIO, бота и при необходимости Mini App без серверного мониторинга.

Для работы над кодом нужны Python 3.11 или 3.12 и Poetry 2.4.1 (версия в CI). Установка зависимостей:

```sh
poetry install --all-extras --with dev
```

Настройка подключения, миграции и запуск процессов описаны в [руководстве разработчика](docs/development.md). Для постоянной установки на Linux используйте [инструкцию по развёртыванию](deploy/README.md).

## Документация

| Документ | Содержание |
| --- | --- |
| [Руководство пользователя](docs/bot-guide.md) | Регистрация, досье, заявки, Mini App и работа администрации |
| [Локальный запуск](docs/first-launch.md) | Docker Compose, тестовый бот, первый администратор |
| [Разработка](docs/development.md) | Окружение, CLI, миграции, проверки |
| [Развёртывание](deploy/README.md) | Серверный стек, HTTPS, данные, мониторинг |
| [Архитектура](docs/architecture.md) | Процессы, прикладные модули, доступ, транзакции |
| [База данных](docs/database_schema.md) | Схемы PostgreSQL, связи, источники истины |
| [Редактирование текстов](src/sw_bot/messages/EDITING.md) | Сообщения и кнопки интерфейса |

## Стек

Python, aiogram, FastAPI, SQLAlchemy, Alembic, PostgreSQL 17 и MinIO. Веб-интерфейс обслуживается самим API: HTML, CSS и JavaScript находятся в Python-пакете. Для серверной установки предусмотрены Prometheus, Grafana, OpenTelemetry, Jaeger и OpenSearch.
