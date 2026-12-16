# Архитектура compute-server

**Состояние на 16.12.2026:** автоматизированная часть этапа 9 проверена поверх реализованных этапов 0–8; ручная GUI-приёмка остаётся открытой. Это модульный монолит Django + PostgreSQL + Procrastinate; UI не меняет очередь.

```mermaid
flowchart LR
    Browser -->|JSON + session/CSRF| Web[Django web]
    Web -->|Task + process_task, одна транзакция| DB[(PostgreSQL)]
    Worker1[Procrastinate worker 1] -->|атомарное reservation| DB
    Worker2[Procrastinate worker 2] -->|атомарное reservation| DB
    Worker1 -->|dispatcher/reporter + frames| Compute1[registered computation]
    Worker2 -->|dispatcher/reporter + frames| Compute2[registered computation]
```

PostgreSQL хранит и предметные таблицы, и внутреннюю очередь Worker запускается с `concurrency=1`; Compose может масштабировать один и тот же worker до двух экземпляров.

## Границы модулей

| Модуль | Ответственность |
|---|---|
| `accounts` | `User`, сессии, регистрация, роли Groups/Permissions и ограниченный Django Admin |
| `jobs` | Task, TaskMessage, лимиты, scheduler, lifecycle, API, recovery |
| `computations` | registry, reporter, dispatcher, тестовые вычислители |
| `ui` | будущие templates, forms, polling; worker/DB напрямую недоступны |
| `infrastructure` | Docker/VM/PostgreSQL/worker lifecycle |

## Поток задачи и B1

1. POST проверяет JSON, владельца/сессию, task type и необязательный положительный `time_limit_seconds`.
2. `transaction.atomic()` блокирует singleton `TaskAdmissionLock`, проверяет global 20/per-user 5, создаёт `Task` и Procrastinate `process_task` с одним UUID, записывает `queue_job_id` и commit-ит обе записи.
3. `PriorityJobManager.fetch_job()` блокирует ту же строку, выбирает и резервирует согласованную пару Task/job. При выборе Task сразу становится `running`; `started_at` — момент reservation.
4. Dispatcher атомарно получает одно execution-разрешение через `Task.execution_claimed_at`, затем выбирает registry computation. Reporter пишет progress/message/partial result/checkpoint и ограниченную историю `TaskFrame` только при `running`; terminal update условен.
5. Результат завершает Task в `completed`; ошибка — `failed`; отмена — `cancelled`; подтверждённая потеря — `interrupted`; исчерпанный budget — `timed_out`.

## Планирование и конкурентность

Procrastinate 3.12.0 static priority не даёт строгого ограничения обгонов, поэтому его `fetch_job` заменён у приложения на `PriorityJobManager`. В одной транзакции и на одном соединении сначала выполняется отдельная команда `SELECT ... FOR UPDATE` для scheduler/admission row, затем SQL-reservation. Это важно для нового `READ COMMITTED` snapshot после ожидания общей блокировки:

- выбирает только queued `Task` + todo `process_task`, где `Task.queue_job_id` совпадает с job;
- при наличии `overtake_count >= MAX_OVERTAKES` выбирает самую раннюю защищённую задачу;
- иначе сортирует budget (меньше раньше, `null` после budget), `created_at`, UUID;
- увеличивает каждый счётчик более ранней доступной задачи, которую обошёл выбранный кандидат;
- атомарно обновляет Task в running и queue job в doing.

Общий lock сериализует решения, поэтому второй worker не может совершить шестой обгон по устаревшему счётчику. Стандартный `super().fetch_job()` не используется для `process_task`; штатная SQL-функция Procrastinate вызывается только для инфраструктурных jobs, если прикладных jobs нет. Отмена берёт lock перед проверкой и отменой todo job. Scheduler не создаёт вторую очередь и не меняет архитектурный B1.

## Аутентификация, RBAC и границы владельца

Регистрация и login используют стандартные Django `UserCreationForm`, `AuthenticationForm`, `LoginView` и `LogoutView`; сессия хранится стандартным middleware. `/accounts/logout/` принимает только POST с CSRF. Новый пользователь получает группу `User`; роль `Admin` назначается только ограниченной формой Django Admin и синхронизируется с `is_staff`. Технический superuser создаётся только `createsuperuser`.

`Guest` не имеет доступа к приватному API. Все маршруты задач требуют активную сессию и после этого фильтруют данные по `Task.owner`; `Admin` не получает обход владельца. Django Admin скрывает superuser-ов от обычного Admin, исключает произвольные permissions и Group admin, запрещает изменение собственной записи и удаление пользователей.

## Состояние и timeout

`Task.partial_result` и `Task.checkpoint` — последнее JSON-состояние без истории; `checkpoint_updated_at` отражает успешную запись; `parent_task` связывает только новую задачу resume с родителем и использует `PROTECT`, поэтому родитель не удаляется автоматически при наличии продолжений. Checkpoint принадлежит вычислителю, проверяется его version/validator и не принимается от пользователя приложения.

`TaskFrame` — отдельная сохраняемая история кадров (`task`, `step`, `saved_at`, `data`) для просмотра эволюции. Количество, размер JSON и интервал кадров ограничиваются настройками; кадры не заменяют partial result и checkpoint и не удаляются при terminal status. Заполнение лимита истории не прерывает математическое вычисление; событие с progress 100 резервирует место для итогового кадра даже при некратном интервале. API кадров повторно проверяет владельца задачи.

Бюджет расходуется с reservation и контролируется monotonic clock. Ограниченная задача исполняется в дочернем процессе, который получает `PR_SET_PDEATHSIG`; worker принимает events и завершает child на deadline. Timeout сохраняет последнее уже committed состояние, ставит `finished_at`, освобождает worker, не создаёт retry и не оставляет дочерний процесс. Внутренний Procrastinate job после корректного dispatcher return — `succeeded`, а Task пользователя приложения — `timed_out`; эти статусы не обязаны совпадать.

Точность остановки ограничена polling, ограниченным размером batches IPC, PostgreSQL и планированием ОС; SLA до миллисекунды не заявляется. Worker дожидается завершения/принудительно завершает child до освобождения queue slot. Recovery сохраняет `execution_claimed_at` и не выдаёт повторное execution-разрешение. Отсутствие heartbeat не считается доказательством отказа: recovery требует `--confirm-worker-failure` и адресный `--worker-id` либо `--job-id`, проверяет job/Task/worker и не удаляет checkpoint.

## Следующие этапы

- Этап 4 завершён: registration, login/logout, роли и Django Admin проверены; серверная проверка владельца и активной учётной записи сохраняется.
- Этап 5 реализован: браузерный UI для создания задачи, отображения `queued/running/completed/failed/cancelled/interrupted/timed_out`, progress, сообщений, partial result/checkpoint и кнопки resume только при серверно подтверждённом checkpoint.
- Этап 6 завершён: 58 Django-тестов `OK`, live HTTP, два workers, лимиты, scheduler, restart, recovery и backup/restore проверены; GUI-инструмент остаётся ограничением.
- Этап 7 реализует `factorial`, `prime_check`, `sierpinski`, TaskFrame API и Canvas-просмотр.
- Этап 8 завершает русскоязычный UI, email/password flows, именованные задачи, двухшаговую форму, лимитные сообщения, фильтры, повтор расчёта и скачивание результата; архитектура очереди и вычислителей не меняется.
- Этап 9: автоматизированные проверки, исправления локальных дефектов, resume без reload и безопасное удаление terminal Task выполнены; часть GUI-приёмки вручную подтверждена Настей, визуальная проверка новых resume/delete элементов в Windows-браузере ещё не выполнена.

**Связи:** [jobs](backend/jobs/JOBS.md) · [computations](backend/computations/COMPUTATIONS.md) · [ui](backend/ui/UI.md) · [infrastructure](infrastructure/INFRASTRUCTURE.md).
