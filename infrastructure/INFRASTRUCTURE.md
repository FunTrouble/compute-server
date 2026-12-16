# Инфраструктура: VirtualBox, SSH, Docker, PostgreSQL и workers

**Состояние на 16.12.2026:** автоматизированная часть этапа 9 проверена в Ubuntu VM; новых сервисов и изменений схемы нет. Docker Engine 29.10.1 и Compose v5.8.1 доступны; `db` healthy, `web` и два workers запускаются. Используются VirtualBox `U_bunt`, Ubuntu 24.04.3 LTS, 2 vCPU, около 4 ГБ RAM, Python 3.12.16, Django 5.2.19, PostgreSQL 17.12, Procrastinate 3.12.0 и psycopg 3.3.9.

## Compose

| Сервис | Назначение |
|---|---|
| `db` | PostgreSQL и таблицы приложения/Procrastinate; постоянный `postgres_data`, порт наружу не публикуется |
| `migrate` | одноразовые Django/Procrastinate migrations после healthcheck |
| `web` | локальный Django API/health и staticfiles через `runserver --insecure`; `127.0.0.1:8000` |
| `worker` | Procrastinate worker `default`, `concurrency=1`; можно масштабировать до 2 |

Procrastinate не требует Redis или отдельного queue service. Планировщик этапа 3.1 — переопределённый `JobManager` внутри worker: отдельная команда получает scheduler lock, затем на том же PostgreSQL-соединении в одной reservation-транзакции читаются и резервируются jobs; второй очереди нет. `MAX_OVERTAKES=5` настраивается через `.env` вместе с лимитами 20/5.

Для истории кадров используются `MAX_TASK_FRAMES=1000`, `MAX_TASK_FRAME_BYTES=262144`, `DEFAULT_TASK_FRAME_INTERVAL=1` и `MAX_TASK_FRAME_INTERVAL=1000`. Эти ограничения применяются приложением, не требуют отдельного сервиса и не меняют планировщик.

Email не добавляет сервисов: при пустом `EMAIL_HOST` Django использует locmem backend для локальной демонстрации; при заданном SMTP реквизиты читаются из `.env`. Реальная доставка в локальной проверке не заявляется.

```bash
docker compose build --pull=false
docker compose up -d --scale worker=2
docker compose ps
curl --fail http://127.0.0.1:8000/health/
```

`web` использует `runserver --insecure`, потому что локальный MVP работает с `DEBUG=False`, но должен отдавать CSS, JavaScript и favicon для ручной демонстрации. Это не меняет сетевой bind и не является production-конфигурацией.

Не удалять `postgres_data`: volume сохраняет Task, checkpoints, TaskFrame и queue history пользователей приложения, но сам backup не заменяет.

## Worker, timeout и процессы

Обычная задача выполняется одним worker slot. Задача с `time_limit_seconds` запускает зарегистрированный обработчик в управляемом дочернем процессе. Parent контролирует deadline через monotonic clock, принимает reporter events и при исчерпании бюджета завершает child; `PR_SET_PDEATHSIG` дополнительно прекращает child при аварийной смерти worker. Join/close выполняются до возврата queue slot. Точность остановки ограничена IPC, polling и планированием Linux; точность до миллисекунды не заявляется.

`Task.status=timed_out` — доменный статус. После корректного возврата dispatcher внутренняя Procrastinate job получает `succeeded` и не retry-ится. Уже сохранённый checkpoint остаётся в PostgreSQL. Отказ worker — отдельный сценарий: timeout не доказывается одним heartbeat.

## Backup и восстановление PostgreSQL

Backup не заменяется постоянным volume. Сохраняйте custom dump во временном каталоге, не в репозитории:

```bash
backup_dir="$(mktemp -d)"
backup_file="$backup_dir/compute-server-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose exec -T db sh -c \
  'pg_dump --format=custom --no-owner --no-acl -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  > "$backup_file"
```

Проверка восстановления выполняется только в отдельной временной базе:

```bash
restore_db="compute_server_restore_$(date +%s)"
docker compose exec -T -e RESTORE_DB="$restore_db" db sh -c \
  'createdb -U "$POSTGRES_USER" "$RESTORE_DB"'
docker compose exec -T -e RESTORE_DB="$restore_db" db sh -c \
  'pg_restore --exit-on-error --no-owner --no-acl -U "$POSTGRES_USER" -d "$RESTORE_DB"' \
  < "$backup_file"
docker compose exec -T -e RESTORE_DB="$restore_db" db sh -c \
  'psql -At -U "$POSTGRES_USER" -d "$RESTORE_DB" -c \
   "SELECT (SELECT count(*) FROM accounts_user), (SELECT count(*) FROM jobs_task), (SELECT count(*) FROM jobs_taskmessage), (SELECT count(*) FROM procrastinate_jobs);"'
docker compose exec -T -e RESTORE_DB="$restore_db" db sh -c \
  'dropdb -U "$POSTGRES_USER" "$RESTORE_DB"'
rm -rf "$backup_dir"
```

До удаления временной базы нужно проверить учётные записи пользователей приложения, задачи и их статусы, `result`, `partial_result`, `checkpoint`, TaskFrame, сообщения и записи `procrastinate_jobs`. Команды не выполняются поверх рабочей `POSTGRES_DB`.

## Адресный recovery

Отсутствие heartbeat само по себе не доказывает остановку процесса. После внешнего подтверждения запускайте только адресный режим:

```bash
docker compose run --rm web python backend/manage.py recover_stalled_tasks \
  --confirm-worker-failure --worker-id <dead-worker-id> \
  --seconds-since-heartbeat 30

docker compose run --rm web python backend/manage.py recover_stalled_tasks \
  --confirm-worker-failure --job-id <lost-job-id>
```

Команда не принимает только `--confirm-worker-failure`: должен быть `worker-id` либо явно названный `job-id`. Проверяются `Task.queue_job_id`, `task_name`, `doing`, worker id и свежесть heartbeat в обоих режимах. `todo` jobs, живые workers, чужие job и сохранённые checkpoints не затрагиваются; автоматического повторного выполнения нет.

## Данные и секреты

`.env` исключён из Git и Docker context; безопасные имена переменных находятся в [`.env.example`](../.env.example). Не добавлять пароли/ключи в образ или отчёт. Docker socket контейнерам не передаётся. VM и диск ограничены, глобальная очистка Docker и удаление volume запрещены.

## Проверки

- [x] Docker daemon доступен Насте без `sudo`: Engine 29.10.1, 2 CPU, около 4 ГБ RAM.
- [x] Compose build, healthcheck, migrations, web и worker проходят.
- [x] Два worker с `concurrency=1` выполняют задачи параллельно; reservation scheduler проверен на отдельных PostgreSQL-соединениях.
- [x] Timeout останавливает child и освобождает worker; stale state сохраняется.
- [x] Адресный recovery переводит только подтверждённую Task в `interrupted` без retry.
- [x] Backup/restore PostgreSQL в отдельном окружении: dump восстановлен во временную БД, counts и checkpoint совпали.
- [x] `manage.py check --deploy` и полный набор тестов выполнены. Deploy выдал четыре ожидаемых предупреждения для локального HTTP MVP: HSTS, SSL redirect, secure session cookie и secure CSRF cookie.
- [x] После штатного `docker compose restart db web worker` `/health/` снова вернул `200 ok`, `db` стал healthy, два worker остались запущены; агрегаты данных до/после совпали: `users=9`, `tasks=29`, `messages=105`, `frames=0`, `queue_jobs=44`, активных задач `0`.
- [x] Повторный fault-injection и backup/restore этапа 6 не выполнялись: соответствующие механизмы в этапе 9 не изменялись.
- [x] При `DEBUG=False` после запуска `runserver --insecure` CSS, все JavaScript-файлы UI и favicon доступны через HTTP с `200` и корректными `Content-Type`.

**Связи:** [общая архитектура](../ARCHITECTURE.md) · [jobs](../backend/jobs/JOBS.md) · [computations](../backend/computations/COMPUTATIONS.md).
