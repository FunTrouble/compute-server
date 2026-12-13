# Инфраструктура: VirtualBox, SSH, Docker, PostgreSQL и workers

**Состояние на 13.12.2026:** среда разработки, два worker-экземпляра через Compose и проверка heartbeat/stalled recovery реализованы в рамках этапа 3. **Этапы:** 0–3, расширенные отказные проверки — 6.

## Целевая среда

- Разработка: Windows 11, существующая VM `U_bunt` в VirtualBox, Ubuntu 24.04.3 LTS, VS Code Remote – SSH и Codex.
- Проект и Git находятся **в файловой системе Ubuntu**, `/home/nastya/projects/compute-server`. Docker Engine работает внутри Ubuntu; Docker Desktop не используется.
- VM: 2 vCPU, 4 ГБ RAM, диск 30 ГБ (около 19 ГБ свободно на момент первоначальной проверки, 17 ГБ после загрузки согласованных Docker-образов). Ресурсы пока не меняем, поскольку VM также используется для университетского курса; контролируем использование памяти и диска.
- NAT: SSH с Windows на `127.0.0.1:2222` → `10.0.2.15:22` гостя. `ssh.socket` прослушивает порт 22; VM должна быть запущена для работы VS Code.
- Проверенные версии: Docker Engine 29.10.1, Docker Compose v5.8.1. Доступ к Docker daemon из рабочего окружения проверен без `sudo`.
- Репозиторий GitHub публичный; публичная видимость согласована вместо первоначально запланированной приватной. Реальные `.env`, пароли, ключи и приватные ключи не добавлять в Git.
- Для этапа 1 согласованы Python 3.12.16 и Python-пакеты Django 5.2.19, Procrastinate 3.12.0 и psycopg 3.3.9. Установка в чистом контейнере, `pip check`, импорты и повторная установка подтверждены; зависимости приложения записаны в [`requirements.in`](../requirements.in), а результат установки — в [`requirements.txt`](../requirements.txt).
- Согласован образ PostgreSQL `postgres:17.12-bookworm`; PostgreSQL 17.12 запущен в Compose, прошёл healthcheck и принимает соединения приложения.
- Базовый образ приложения `python:3.12.16-slim-bookworm` также успешно загружен. После загрузки образов свободно 17 ГБ.

**Порядок работы:** команды Docker выполняются из корня репозитория в Ubuntu; зависимости приложения устанавливаются только при сборке Docker-образа.

## Сервисы Docker Compose

| Сервис | Назначение | Условия |
|---|---|---|
| `web` | Django HTML + JSON API | на старте разработки публикация порта только на `127.0.0.1` внутри Ubuntu; доступ из Windows через локальный SSH-туннель/VS Code port forwarding; `DEBUG` только для локального режима |
| `db` | PostgreSQL, хранение приложения и внутренней очереди | постоянный volume; наружу порт не публикуется |
| `worker` | отдельный Procrastinate worker | запускается с `concurrency=1`; для этапа 3 масштабируется до 2 экземпляров через Compose; обслуживает `default` |

`Procrastinate` — не отдельный контейнер/сервер очереди; использует PostgreSQL. Redis и брокер сообщений не нужны для согласованного стека.

**Важный порядок старта:** readiness-check PostgreSQL → выполнение миграций **один раз** → запуск web/worker. Обычный порядок старта контейнеров без healthcheck не гарантирует готовности БД.

## Переменные окружения и данные

- `.env.example` содержит имена переменных и безопасные заглушки; `.env` исключён из Git.
- Каркас Django получает настройки из `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST` и `POSTGRES_PORT`; эти имена и безопасные заглушки записаны в `.env.example`.
- Базовые параметры: подключение к БД, секретный ключ Django, режим отладки, допустимые хосты, лимит задач и будущие настройки workers.
- Docker volume PostgreSQL сохраняет БД при обычном перезапуске/пересоздании контейнера, **но не является резервной копией**.
- В этапе 6 — тест резервного копирования и восстановления БД; автоматическое расписание backup можно определить позднее.
- Во время разработки Django может запускаться в контейнере с dev-сервером **только локально**; для интернета понадобится отдельная production-конфигурация, HTTPS и сервер приложений, не `runserver`.

## Несколько workers

Один экземпляр worker обрабатывает одну пользовательскую задачу одновременно (`concurrency=1`). Для проверки двух экземпляров используется Docker Compose без изменения Python-кода:

```bash
docker compose up -d --scale worker=2
docker compose ps
```

Каждый экземпляр обслуживает `default`. Контейнеры не получают Docker socket. Специализированные очереди/несколько хостов — после MVP.

Heartbeat Procrastinate 3.12.0 обновляется каждые 10 секунд, стандартный timeout stalled worker — 30 секунд. Команда `recover_stalled_tasks` запускается только после внешнего подтверждения смерти worker и переводит потерянную работу в `interrupted` без автоматического повтора; отсутствие heartbeat и большая длительность расчёта сами по себе не являются основанием.

**Не обещаем:** что два workers гарантированно используют только два ядра или что отдельный C++ модуль не создаст больше потоков. Подбор CPU/RAM-лимитов — после сведений о ресурсах ПК.

## Проверки

- [x] Ubuntu в VirtualBox, SSH, VS Code Remote – SSH, Docker Engine и Compose проверены; `hello-world` успешно выполнен (этап 0).
- [x] Git в Ubuntu настроен, SSH-аутентификация GitHub успешна, репозиторий клонирован (этап 0).
- [x] Первый коммит, `push/pull` (этап 0).
- [x] Ручная проверка видимости репозитория подтверждает публичный GitHub-репозиторий (этап 0).
- [x] Проверка Codex в удалённой среде VS Code Remote – SSH (этап 0).
- [x] Выбрать и зафиксировать версии Python 3.12.16, Django 5.2.19, PostgreSQL 17.12, Procrastinate 3.12.0 и psycopg 3.3.9; Python-пакеты проверены установкой и импортом, образ PostgreSQL загружен (подэтап 1.1).
- [x] `web`, `db`, `worker` собираются и запускаются из репозитория (этап 1).
- [x] Healthcheck БД, миграции, фоновое тестовое задание проходят (этап 1).
- [x] Данные переживают штатный перезапуск и пересоздание контейнеров без удаления volume (этап 1).
- [x] Два workers независимо обрабатывают две тестовые задачи одновременно (этап 3).
- [x] Сценарий аварийного завершения worker и возврат корректных состояний проверены (этап 3; расширенные проверки остаются этапом 6).
- [ ] Резервная копия PostgreSQL восстанавливается в тестовом окружении (этап 6).

Проверенная схема этапа 1: `db` использует именованный volume `compute-server-postgres-data` и не публикует порт; `migrate` запускается после `db` healthcheck и завершается до `web`/`worker`; оба сервиса приложения используют образ `compute-server-app:local`; Django публикует `127.0.0.1:8000:8000`.

## Справка

- [Docker Engine: Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
- [VS Code Remote – SSH](https://code.visualstudio.com/docs/remote/ssh)
- [VirtualBox: Networking](https://docs.oracle.com/en/virtualization/virtualbox/7.2/user/networkingdetails.html)
- [Docker Compose](https://docs.docker.com/compose/)
- [Django deployment checklist](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/)
- [Procrastinate + Django](https://procrastinate.readthedocs.io/en/stable/howto/django.html)

**Связи:** [общая архитектура](../ARCHITECTURE.md) · [PLAN.md](../PLAN.md) · [computations](../backend/computations/COMPUTATIONS.md).
