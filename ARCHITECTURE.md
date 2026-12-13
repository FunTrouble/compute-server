# Архитектура и межмодульные связи

**Статус:** проектная схема, версия 3.4 от 13.12.2026; этапы 1–3 реализованы в MVP и проверены в контейнерах.

## 1. Принцип

**Модульный монолит:** Django обрабатывает браузерные страницы, JSON API и права доступа, но **не** выполняет CPU-bound расчёты внутри HTTP-запроса. Отдельные процессы Procrastinate worker получают задания через таблицы очереди в PostgreSQL. Свои модели предметных данных и внутренние задания Procrastinate не смешиваем.

```mermaid
flowchart TB
    A[Браузер пользователя A] -->|HTTP/JSON, HTML| WEB[Django: UI + API]
    B[Браузер пользователя B] -->|HTTP/JSON, HTML| WEB
    WEB <-->|users / sessions / Task / TaskMessage| DB[(PostgreSQL)]
    WEB -->|создать внутренний job| Q[Procrastinate: очередь в PostgreSQL]
    Q --> W1[Worker 1]
    Q --> W2[Worker 2]
    W1 --> DISP[Dispatcher / реестр]
    W2 --> DISP
    DISP --> M[Python или C++ вычислитель]
    W1 -->|статус, сообщения, результат| DB
    W2 -->|статус, сообщения, результат| DB
```

Это **логическая** схема: очередь — таблицы в PostgreSQL, а не дополнительный отдельный контейнер. Compose масштабирует worker до двух экземпляров, каждый с `concurrency=1`. Все первоначально размещаются на одном ПК.

## 2. Границы и ответственность

| Область | За что отвечает | Документ |
|---|---|---|
| `accounts` | учётные записи, сессии, роли, проверка принадлежности запросов | [accounts/ACCOUNTS.md](backend/accounts/ACCOUNTS.md) |
| `jobs` | `Task`, HTTP API задач, статусы, лимиты, промежуточные сообщения, результаты | [jobs/JOBS.md](backend/jobs/JOBS.md) |
| `computations` | диспетчеризация по `task_type`, контракты вычислителей и worker-адаптер | [computations/COMPUTATIONS.md](backend/computations/COMPUTATIONS.md) |
| `ui` | страницы, формы, `fetch`, polling, отображение | [ui/UI.md](backend/ui/UI.md) |
| `infrastructure` | Docker/VirtualBox, SSH, PostgreSQL, конфигурация сервиса и работников | [infrastructure/INFRASTRUCTURE.md](infrastructure/INFRASTRUCTURE.md) |

Глобальная конфигурация Django (`backend/config`) — технический код, а не отдельный бизнес-модуль. Новые документы нужны только по мере роста сложности.

## 3. Сквозной информационный путь (2 пользователя × 2 задачи)

1. A и B входят через Django-сессии; каждый отправляет два `POST /api/tasks/` с типом и JSON-параметрами.
2. Django идентифицирует владельца, проверяет права, схему входных данных и глобальный/пользовательский лимит.
3. Для каждой пользовательской задачи генерируется UUID `Task.id`; Django сохраняет её параметры и создаёт внутренний Procrastinate job, которому передаёт `task_id`.
4. **Требуемое свойство:** сохранение обеих записей атомарно. Перед созданием Task берётся `SELECT FOR UPDATE` на singleton `TaskAdmissionLock`, затем Task и job создаются в одной транзакции PostgreSQL.
5. После подтверждения записи API возвращает `Task.id`. Worker может начать выполнение ещё до доставки HTTP-ответа.
6. Свободные workers получают jobs; каждый обслуживает одну задачу одновременно. Порядок старта четырёх заданий **не гарантирован**.
7. Worker читает `Task`, через реестр выбирает обработчик. Во время работы обновляет прогресс и добавляет `TaskMessage`; по завершении сохраняет результат или ошибку.
8. Открытая страница раз в ~2 секунды опрашивает Django. Тот читает PostgreSQL, проверяет права и возвращает состояние/новые сообщения. Worker **не отправляет** сообщения прямо в браузер.
9. Закрытие страницы не прекращает вычисление. История задач принадлежит аккаунту (`Task.owner_id`), а не браузерной сессии.

## 4. Глобальные инварианты

- `Task.id` — публичный UUID; ID внутреннего задания Procrastinate не служит публичным ID задачи.
- `Task.status` — состояние для пользователя; техническое состояние job используется для исполнения и восстановления. Они **не синхронизируются сами собой**.
- Лимит **20 незавершённых задач** включает ожидание и выполнение, но **не** означает 20 параллельных CPU-расчётов.
- Лимит пользователя — **5** незавершённых задач; оба лимита конфигурируются окружением и учитывают только `queued`/`running`.
- Один worker выполняет одну задачу одновременно; число процессов настраивается через Compose. Это не ограничивает внутренние потоки C++-программы.
- Проверка лимитов при параллельных запросах должна быть атомарной (нужна общая точка блокировки/эквивалентный механизм; `count()` сам по себе небезопасен).
- Терминальные статусы нельзя перезаписывать запоздавшими событиями worker. Не включать автоматические повторы без отдельного решения о семантике повторов.
- Остановка Django **не равна** остановке worker. `interrupted` назначается только после обнаружения отказавшего выполнения, а не по одному факту рестарта `web`.
- Проверки прав выполняются **сервером** на каждом эндпоинте; UUID не является секретом доступа.
- Прогресс и сообщения передаются через единый `ComputationReporter`, сохраняются в PostgreSQL и не изменяются после терминального статуса.

Подробные состояния и поля — в [jobs/JOBS.md](backend/jobs/JOBS.md), интерфейс вычислителя — в [computations/COMPUTATIONS.md](backend/computations/COMPUTATIONS.md).

## 5. Развёртывание и границы среды

Среда разработки: Windows 11 → VirtualBox, VM `U_bunt` → Ubuntu 24.04.3 LTS через VS Code Remote – SSH и Codex. VM имеет 2 vCPU, 4 ГБ RAM и диск 30 ГБ; сеть — NAT с пробросом `127.0.0.1:2222` → `10.0.2.15:22`. Проект находится в `/home/nastya/projects/compute-server`, Docker Engine 29.10.1 и Docker Compose v5.8.1 работают внутри Ubuntu. WSL 2 и Docker Desktop не являются требованиями проекта. Переход с первоначального варианта WSL 2 на VirtualBox не меняет архитектуру приложения.

Начальный Docker Compose: `web`, `db`, `worker`. Постоянное хранилище PostgreSQL. В разработке Django доступен локально, PostgreSQL не публикуется наружу. `SECRET_KEY`, пароли и конфигурация — из окружения, не из Git. В будущем публичное развёртывание требует HTTPS и отдельной проверки безопасности.

Compose добавляет одноразовый сервис `migrate`, который после healthcheck `db` применяет все миграции Django и Procrastinate. `web` и `worker` используют один образ приложения; worker слушает очередь `default`, работает с `concurrency=1`, а обе job (`computations.tasks.square` и пользовательская `computations.tasks.process_task`) объявлены с `retry=False`. Пользовательская job получает только UUID.

Возможность будущей специализации workers **предусмотреть**, но до появления требований достаточно очереди `default`. Два worker-экземпляра запускаются `docker compose up -d --scale worker=2`; Docker socket в контейнеры не монтируется. Детали — [infrastructure/INFRASTRUCTURE.md](infrastructure/INFRASTRUCTURE.md).

## 6. Открытые межмодульные решения

- **B1 подтверждён на PostgreSQL:** `jobs.Task.queue_job_id` хранится как `bigint` через `BigIntegerField(null=True)`, без ForeignKey на внутреннюю модель Procrastinate. Task INSERT, job INSERT и сохранение queue ID выполняются в одной Django-транзакции через локальный адаптер внешнего psycopg connection. Тесты подтвердили commit/rollback, отсутствие осиротевшего Task, невидимость незакоммиченных записей второму соединению и выполнение job после commit. Stock DjangoConnector сам внешний connection отклоняет; это зафиксировано как ограничение версии 3.12.0.
- Recovery после аварийного прерывания worker: management command использует `get_stalled_jobs` Procrastinate 3.12.0 только после явного подтверждения отказа; job становится `failed`, Task — `interrupted`, повторов нет.
- HTTP-сообщения и история сообщений закреплены в `jobs/JOBS.md`; UI/polling остаётся этапом 5.
- Долгосрочно: гостевые ссылки, большие результаты, лимиты RAM/CPU и версии вычислительных модулей.

## 7. Справочные первоисточники

- [Django 5.2](https://docs.djangoproject.com/en/5.2/)
- [Django: custom user model](https://docs.djangoproject.com/en/5.2/topics/auth/customizing/)
- [Procrastinate: Django](https://procrastinate.readthedocs.io/en/stable/howto/django.html)
- [Procrastinate: external connection](https://procrastinate.readthedocs.io/en/stable/howto/production/external_connection.html)
- [Docker Compose](https://docs.docker.com/compose/)

Версии пакетов и реально доступные API проверяем при реализации, а не объявляем подтверждёнными заранее.
