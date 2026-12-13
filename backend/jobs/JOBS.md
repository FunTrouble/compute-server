# Модуль `jobs`: Task, планировщик и JSON API

**Состояние на 13.12.2026:** этапы 2–3.1 реализованы и проверены в контейнерах. Регистрация/RBAC — этап 4, браузерные страницы — этап 5. Интеграционные backup-проверки — этап 6.

## Ответственность

- предметная модель `Task`, история `TaskMessage` и API задач;
- атомарная связь Task с внутренней job Procrastinate (B1);
- лимиты незавершённых задач 20 глобально / 5 на пользователя;
- атомарное планирование и резервирование queued job;
- состояние прогресса, результата, checkpoint и timeout.

## Модель Task

| Поле | Семантика |
|---|---|
| `id` | публичный UUID |
| `owner`, `task_type`, `module_version`, `parameters` | владелец, версия вычислителя и входные JSON-данные |
| `status` | `queued`, `running`, `completed`, `failed`, `cancelled`, `interrupted`, `timed_out` |
| `progress` | nullable целое 0..100 |
| `result`, `error` | конечный JSON-результат или ограниченный текст ошибки |
| `partial_result` | последний промежуточный JSON-результат |
| `checkpoint` | последнее JSON-состояние, согласованное вычислителем для resume |
| `checkpoint_updated_at` | время последней записи checkpoint |
| `time_limit_seconds` | nullable положительное целое; `null` означает отсутствие бюджета |
| `overtake_count` | число атомарно зафиксированных обгонов, начальное значение 0 |
| `parent_task` | необязательная ссылка на предыдущую Task при resume |
| `queue_job_id` | технический `bigint` Procrastinate, не публичный ForeignKey |
| `execution_claimed_at` | nullable время атомарной выдачи dispatcher права на выполнение |

`TaskMessage` хранит историю сообщений отдельно (`id`, `task_id`, `created_at`, `text`, `progress`). История не заменяется при обновлении checkpoint. Новая запись состояния заменяет предыдущую; истории checkpoints нет.

## Временной бюджет и жизненный цикл

`time_limit_seconds` — выделенный бюджет выполнения, а не оценка длительности. Очередь не расходует бюджет. Отсчёт начинается в момент атомарного резервирования queue job и Task scheduler-ом. Контроль elapsed time использует монотонные часы worker; миллисекундная точность и отсутствие задержки наблюдения не обещаются.

При обычном исходе `running -> completed`; вычислительная ошибка даёт `failed`, отмена queued job — `cancelled`, подтверждённая потеря worker — `interrupted`, исчерпание бюджета — `timed_out`. Для ограниченной задачи worker запускает зарегистрированный обработчик в управляемом дочернем процессе, принимает события reporter и при deadline сначала использует управляемую остановку, затем `terminate/kill` как fallback. После остановки дочерний процесс закрывается и worker возвращается к очереди. В PostgreSQL сохраняется последнее уже успешное состояние, `finished_at` фиксируется, автоматического повтора нет.

Доменный `Task.status=timed_out` означает результат вычисления для пользователя. Внутренняя Procrastinate job после корректной обработки dispatcher завершается как `succeeded`, потому что queue job не должна повторяться: это два разных состояния.

После terminal status условные обновления `status=running` отклоняют поздние progress, message, result и checkpoint. При `failed`, `interrupted` или аварийном завершении уже записанное промежуточное состояние сохраняется.

## Строгий планировщик

Статический `priority` Procrastinate 3.12.0 не обеспечивает требуемую гарантию. `PriorityJobManager.fetch_job()` сохраняет PostgreSQL/Procrastinate и выполняет атомарный SQL-reservation:

1. отдельной SQL-командой блокирует общую строку `TaskAdmissionLock` (`SELECT FOR UPDATE`) в транзакции worker; это намеренно обновляет `READ COMMITTED` snapshot после ожидания блокировки;
2. на том же PostgreSQL-соединении и в той же транзакции рассматривает только согласованные пары `Task.queue_job_id` ↔ `procrastinate_jobs.id` со статусами `queued`/`todo`;
3. если есть задача с `overtake_count >= MAX_OVERTAKES`, выбирает самую раннюю такую задачу;
4. иначе выбирает заданный меньший бюджет, затем больший бюджет, затем задачи без бюджета; внутри одинакового приоритета — `created_at`, затем UUID;
5. обгоном считается выбор более поздней доступной задачи, пока более ранняя доступная задача остаётся queued/todo; счётчик каждой обойдённой задачи увеличивается в том же SQL-резервировании;
6. после выбора Task переводится в `running`, `started_at` ставится при резервировании, queue job — в `doing`.

Обычные инфраструктурные jobs, например `square.defer()`, при отсутствии доступного `process_task` выбираются штатной SQL-функцией Procrastinate в том же соединении. `PriorityJobManager` не вызывает `super().fetch_job()`, поэтому пользовательская job не может обойти планировщик; второй независимой очереди нет. Отмена сначала берёт тот же scheduler lock, отменяет только `todo`, затем переводит Task в `cancelled`; гонка с reservation даёт `409`.

Dispatcher принимает `running` Task только вместе с queue job id, который был атомарно зарезервирован этим worker и находится в состоянии `doing`. Повторный вызов без этого подтверждения или с другой job ничего не запускает.

`execution_claimed_at` устанавливается только первым корректным вызовом dispatcher. Старые записи после миграции получают `null`; recovery не сбрасывает уже установленное значение и не выдаёт новое право выполнения. Resume создаёт новую Task с собственным `null`-разрешением.

## API

| Метод | URL | Назначение |
|---|---|---|
| `POST` | `/api/tasks/` | создать Task; тело `task_type`, `parameters`, необязательный `time_limit_seconds` |
| `GET` | `/api/tasks/` | список задач текущего пользователя |
| `GET` | `/api/tasks/<uuid>/` | полная собственная Task, включая progress, state и `overtake_count` |
| `GET` | `/api/tasks/<uuid>/messages/` | история сообщений владельца |
| `POST` | `/api/tasks/<uuid>/cancel/` | отменить только queued Task |
| `POST` | `/api/tasks/<uuid>/resume/` | создать новую Task из совместимого checkpoint; тело может содержать новый budget |

Старый POST без `time_limit_seconds` эквивалентен `null`. Значение бюджета должно быть положительным целым или `null`; boolean, строка и 0 отклоняются с `400`. Лимиты возвращают `429`, чужая/неизвестная UUID — `404`, анонимный запрос — `401`. Resume не принимает `task_type`, `parameters` или checkpoint от пользователя: они берутся из родителя после проверки владельца, terminal status, версии и validator-а вычислителя. `square` resume не поддерживает.

## B1 и лимиты

В одной `transaction.atomic()` с singleton-lock проверяются 20/5, создаются Task и Procrastinate job только с UUID и сохраняется `queue_job_id`. Внешний psycopg connection передаётся локальному адаптеру `JobManager.defer_job(..., connection=...)`; rollback и невидимость незакоммиченных записей второму соединению проверены PostgreSQL-тестами.

## Recovery

Отсутствие heartbeat само по себе не доказывает остановку вычислительного процесса. `recover_stalled_tasks` требует явного `--confirm-worker-failure` и ровно один режим: `--worker-id <id>` для подтверждённо отказавшего worker либо один/несколько `--job-id <id>` для явно потерянных jobs. Внутри транзакции проверяются `Task.queue_job_id`, `task_name`, `doing`, `worker_id`; в обоих режимах повторно проверяется, что heartbeat отсутствует или остаётся устаревшим. Обычные `todo` jobs, живой worker и чужая queue job не восстанавливаются. Состояние checkpoint не удаляется.

## Критерии готовности

- [x] B1, лимиты 20/5, отмена queued и старые API сохранены.
- [x] Приоритет, FIFO, защита от голодания, максимум пяти обгонов и конкурентное резервирование проверены отдельными PostgreSQL-соединениями.
- [x] Прогресс, сообщения, partial result и checkpoint не записываются после terminal status.
- [x] Timeout останавливает вычислитель, освобождает worker и сохраняет последнее состояние.
- [x] Resume создаёт независимую Task и совпадающий с непрерывным запуском результат для `progress_test`.
- [x] Recovery адресный и не удаляет промежуточное состояние.

**Связи:** [общая архитектура](../../ARCHITECTURE.md) · [computations](../computations/COMPUTATIONS.md) · [infrastructure](../../infrastructure/INFRASTRUCTURE.md) · [UI](../ui/UI.md).
