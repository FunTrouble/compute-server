# Многопользовательское вычислительное веб-приложение

**Состояние на 13.12.2026:** этапы 0–2 завершены по подтверждённым критериям. Этап 2 добавляет пользовательскую `Task`, JSON API, реестр вычислений, worker-dispatcher и атомарную постановку job. Исторический первый коммит этапа 0 — `54c75ae37e5abb6f72dfe71d64099ba50e42cb39`.

## Назначение

Веб-приложение для постановки CPU-bound вычислений в очередь, выполнения несколькими worker-процессами, наблюдения за прогрессом и сохранения результатов. Разработчик сможет подключать новые Python/C++ вычислительные модули. В первом MVP используется **тестовый Python-модуль**, а не расчёт МКЭ.

**Основной стек:** Django 5.2 LTS, PostgreSQL, Procrastinate, Django Templates + JavaScript `fetch()`, Docker Compose. Windows 11 / VirtualBox / Ubuntu 24.04 / VS Code Remote – SSH; публичный репозиторий GitHub. Redis, Celery, React и HTMX на данном этапе не используются.

## Текущая среда разработки

- Хост: Windows 11; VM: VirtualBox `U_bunt`; ОС: Ubuntu 24.04.3 LTS.
- Ресурсы VM: 2 vCPU, 4 ГБ RAM, диск 30 ГБ. После загрузки согласованных Docker-образов свободно 17 ГБ. Ресурсы пока не увеличиваем, поскольку VM также используется для университетского курса.
- Сеть: NAT, SSH-проброс `127.0.0.1:2222` → `10.0.2.15:22`.
- Проект и Git находятся в Ubuntu: `/home/nastya/projects/compute-server`.
- Установлены Docker Engine 29.10.1 и Docker Compose v5.8.1; запуск `hello-world` успешно проверен.
- Образы `python:3.12.16-slim-bookworm` и `postgres:17.12-bookworm` успешно загружены.
- Рабочий вариант — VirtualBox и Docker Engine внутри Ubuntu.

## Фактический статус этапа 0

- В исторической записи проверки этапа 0 указан первый коммит проекта — `54c75ae37e5abb6f72dfe71d64099ba50e42cb39`.
- В момент исторической проверки этапа 0 создание первого коммита, а также `git push` и `git pull` были подтверждены.
- Ручная проверка видимости GitHub завершена: репозиторий публичный. Это согласованное изменение первоначального требования о приватной видимости.
- Согласованные зависимости из [`requirements.in`](requirements.in) установлены в чистом контейнере; [`requirements.txt`](requirements.txt) воспроизводимо устанавливается, `pip check` и импорты Django, Procrastinate и psycopg успешны.
- Созданы минимальный проект `backend/config`, приложение `backend/accounts`, модель `accounts.User` и первая миграция; контейнерные проверки Django завершились без замечаний.

Известные ограничения среды: VM также используется для университетского курса, поэтому её ресурсы пока не увеличиваются. Реализован только тестовый вычислитель квадрата; RBAC, UI, лимиты, прогресс и настоящие вычислительные модули относятся к следующим этапам.

## Запуск локальной инфраструктуры этапа 1

`.env` создан для локальной среды и исключён из Git. Для нового checkout его можно создать из шаблона:

```bash
cp .env.example .env
```

Команды выполняются из корня репозитория в Ubuntu:

```bash
docker compose build
docker compose up -d
docker compose ps
curl --fail http://127.0.0.1:8000/health/
```

Сервис `migrate` — отдельный одноразовый шаг: он ждёт healthcheck PostgreSQL и применяет Django- и Procrastinate-миграции до запуска `web` и `worker`. При необходимости его можно вызвать явно:

```bash
docker compose run --rm migrate
```

Постановка и проверка тестовой фоновой job:

```bash
docker compose exec web python backend/manage.py enqueue_test 12
docker compose logs -f worker
docker compose exec db psql -U compute_server -d compute_server \
  -c "SELECT id, queue_name, task_name, status, attempts, args FROM procrastinate_jobs ORDER BY id;"
```

Ожидаемый результат для job: очередь `default`, `task_name=computations.tasks.square`, `status=succeeded`, `attempts=1`; результат квадрата выводится в лог worker. PostgreSQL публикуется только внутри Compose-сети, а Django — только на `127.0.0.1:8000` Ubuntu.

## JSON API этапа 2

Регистрация и login endpoints появятся на этапе 4. Пока API использует стандартную Django-сессию; в автоматизированных проверках пользователь создаётся через ORM и авторизуется `Client.force_login()`. CSRF для POST остаётся включённым.

Поддержанный тип вычисления — `square`, параметры — объект ровно вида `{"value": <integer>}`:

```json
POST /api/tasks/
{"task_type":"square","parameters":{"value":11}}
```

Успешный ответ — `201` и `{"id":"<uuid>","status":"queued"}`. Worker получает только UUID, сохраняет `{"value":11,"square":121}`, после чего GET возвращает полную пользовательскую запись. Доступны `GET /api/tasks/` и `GET /api/tasks/<uuid>/`.

Список содержит только задачи текущего пользователя. Чужая или неизвестная UUID возвращает `404`, анонимный запрос — `401`. Некорректный JSON, неизвестный `task_type` и неправильные параметры возвращают `400`.

Проверки этапа 2 выполняются в отдельной тестовой БД:

```bash
docker compose run --rm web python backend/manage.py test jobs -v 2
docker compose run --rm web python backend/manage.py makemigrations --check --dry-run
docker compose run --rm web python backend/manage.py check
```

Результат сохранён после `docker compose down && docker compose up -d`; постоянный volume не удаляется.

## Куда смотреть

| Задача | Документ |
|---|---|
| Общая схема, связи модулей, глобальные правила | [ARCHITECTURE.md](ARCHITECTURE.md) |
| Этапы 0–6, приёмка, приоритеты, **фактический статус** | [PLAN.md](PLAN.md) |
| Регистрация, сессии, RBAC, Django Admin | [backend/accounts/ACCOUNTS.md](backend/accounts/ACCOUNTS.md) |
| `Task`, HTTP API, очередь, лимиты, прогресс, результаты | [backend/jobs/JOBS.md](backend/jobs/JOBS.md) |
| Реестр обработчиков, dispatcher, Python/C++ адаптеры | [backend/computations/COMPUTATIONS.md](backend/computations/COMPUTATIONS.md) |
| Страницы, формы, JSON, polling, CSRF | [backend/ui/UI.md](backend/ui/UI.md) |
| VirtualBox, SSH, Docker Compose, PostgreSQL, workers, секреты | [infrastructure/INFRASTRUCTURE.md](infrastructure/INFRASTRUCTURE.md) |

Подпапки `backend/...` содержат документацию модулей и постепенно создаваемый исходный код. Минимальный каркас Django и приложение `accounts` созданы на подэтапе 1.2; техническая тестовая job этапа 1 находится в `backend/computations/tasks.py`. `ui` — логическая область; выделять её в отдельное Django-приложение необязательно.

## Границы MVP

**В MVP (этапы 0–6):** регистрация по логину/паролю, User/Admin, Django Admin, создание приватных задач через JSON API и браузер, очередь, 2 workers на проверке, лимит 20 незавершённых задач, лимит на пользователя (число ещё не установлено), прогресс и история сообщений, JSON/простая таблица, отмена *ожидающей* задачи, восстановление после отказа worker без автоматического перезапуска, тесты.

**После MVP:** публичные готовые результаты и доступ Guest по секретному коду, публикация в интернете и HTTPS, принудительная отмена выполняющегося вычисления, реальные модули МКЭ, графики/видео/большие файлы, специализация работников и распределение по разным хостам.

Первоначальное ТЗ включает некоторые из этих будущих возможностей; «не входит в MVP» не означает «требование отменено».

## Как передавать контекст в новый чат

1. Передать `ARCHITECTURE.md` (глобальные ограничения) и соответствующий модульный `.md` (локальные контракты).
2. Добавить только нужные файлы кода и фрагмент текущего этапа из `PLAN.md`.
3. Если меняется внешний контракт модуля — сначала обновить **его** `.md`-файл, затем при необходимости краткую ссылку/связь в `ARCHITECTURE.md`.
4. После проверки этапа обновить фактический статус в `PLAN.md` и сделать коммит.

**Источник истины:** подробное описание принадлежит модулю. Общий документ не дублирует поля моделей и каждый API-маршрут. Не считать будущий план работающей реализацией.
