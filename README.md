# Многопользовательское вычислительное веб-приложение

**Состояние на 16.12.2026:** автоматизированная часть этапа 9 проверена поверх этапов 0–8. Полный контейнерный набор — 90 тестов, `OK`; выполнены миграции, Docker build, live HTTP и проверки статических ресурсов. GUI-приёмка в Windows-браузере остаётся ручной и не считается выполненной по HTTP/статической проверке. Реальная SMTP-доставка не является локальным блокером.

## Назначение

Веб-приложение для постановки CPU-bound вычислений в очередь, выполнения несколькими worker-процессами, наблюдения за прогрессом и сохранения результатов. Настя сможет подключать новые Python/C++ вычислительные модули. В первом MVP используется **тестовый Python-модуль**, а не расчёт МКЭ.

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

Известные ограничения среды: VM также используется для университетского курса, поэтому её ресурсы пока не увеличиваются. `square` и `progress_test` сохранены; дополнительно доступны `factorial`, `prime_check` и `sierpinski` с progress/checkpoint/resume. Искусственная задержка доступна только у технического `progress_test`.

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

Для запуска двух независимых workers с одной задачей на экземпляр:

```bash
docker compose up -d --scale worker=2
docker compose ps
```

Docker socket в контейнеры не передаётся. Не удаляйте `postgres_data`: он хранит историю пользователей приложения и очередь.

Для локального MVP сервис `web` запускает Django `runserver --insecure`: это позволяет обслуживать статические файлы при фактическом `DEBUG=False`. Сетевой bind остаётся ограничен `127.0.0.1:8000`; этот режим не предназначен для production.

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

## JSON API этапов 2–3.1

API использует стандартную Django-сессию и требует активную учётную запись; CSRF для POST остаётся включённым. Маршруты регистрации и auth: `/accounts/register/`, `/accounts/login/`, POST-only `/accounts/logout/`. Минимальные auth-шаблоны готовы, полный интерфейс задач остаётся этапом 5.

Поддержанные типы вычислений — `square`, `progress_test`, `factorial` (`n=0..1000`), `prime_check` (`number=0..10^12`) и `sierpinski` (`depth=0..20`). Поле `step_duration_ms=0..10000` сохраняется в API для обратной совместимости; пользовательская форма показывает его только для технического `progress_test`, а новые задачи остальных типов получают `step_duration_ms=0`. В POST можно добавить `"name": <string>`, `"time_limit_seconds": <positive integer|null>` и `"frame_interval": <positive integer>`; отсутствие полей сохраняет старую семантику:

В браузерной форме демонстрационная задержка необязательна: пустое поле передаётся как `0`. Для прямого API сохраняется строгий формат параметров вычислителя — `step_duration_ms` должен быть целым числом от 0 до 10000.

```json
POST /api/tasks/
{"task_type":"square","parameters":{"value":11},"time_limit_seconds":30}
```

Успешный ответ — `201` и `{"id":"<uuid>","status":"queued"}`. Worker получает только UUID, сохраняет `{"value":11,"square":121}`, после чего GET возвращает полную запись задачи пользователя приложения. Доступны `GET /api/tasks/` и `GET /api/tasks/<uuid>/`; поле `can_resume` вычисляется сервером по совместимости checkpoint.

Список содержит только задачи текущего пользователя. Чужая или неизвестная UUID возвращает `404`, анонимный запрос — `401`. Некорректный JSON, неизвестный `task_type`, неправильные параметры и budget/frame interval возвращают `400`. GET задачи содержит `name`, `progress`, `partial_result`, `checkpoint`, `checkpoint_updated_at`, `frame_interval`, `frame_count`, `time_limit_seconds`, `overtake_count`, `parent_task`, `resumed_tasks`, `can_resume` и `resume_reason`; история сообщений доступна через `GET /api/tasks/<uuid>/messages/`, история кадров — через `GET /api/tasks/<uuid>/frames/` и отдельный `GET /api/tasks/<uuid>/frames/<id>/`, а результат скачивается через `GET /api/tasks/<uuid>/result/` как JSON-файл без преобразования чисел в JavaScript. Кадры ограничены `MAX_TASK_FRAMES` и `MAX_TASK_FRAME_BYTES`; заполненная история не прерывает вычисление, а финальный кадр сохраняется в пределах лимита. Ожидающую задачу можно отменить через `POST /api/tasks/<uuid>/cancel/`; гонка с worker возвращает `409`. Resume выполняется через `POST /api/tasks/<uuid>/resume/` с необязательным новым budget или `null`, без передачи checkpoint пользователем. Terminal Task можно удалить через `POST /api/tasks/<uuid>/delete/`; queued/running задачи не удаляются, а исходная задача с продолжениями возвращает `409`. При лимите API возвращает `429` с кодом `user_limit` или `global_limit`.

## Email и восстановление доступа

Регистрация принимает необязательный email и отправляет приветственное письмо только с логином; пароль по почте не передаётся. Сброс пароля реализован стандартными Django views, ссылка действительна один час, наличие аккаунта через форму не раскрывается. При пустом `EMAIL_HOST` используется тестовый backend Django (`mail.outbox`), поэтому реальная доставка не заявляется. SMTP настраивается переменными `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL` и `DEFAULT_FROM_EMAIL` из `.env`.

Лимиты задаются в `.env`: `MAX_UNFINISHED_TASKS=20`, `MAX_UNFINISHED_TASKS_PER_USER=5`, `MAX_OVERTAKES=5`. Учитываются только `queued` и `running`; проверка, создание Task и постановка Procrastinate job сериализуются singleton-lock PostgreSQL в одной транзакции. При выборе worker сначала отдельной командой получает scheduler-lock, затем на том же соединении атомарно выбирает Task, меняет счётчики и резервирует queue job; штатный fallback не может обойти этот scheduler для `process_task`.

Для адресного восстановления после **подтверждённой** аварии worker:

```bash
docker compose run --rm web python backend/manage.py recover_stalled_tasks \
  --confirm-worker-failure --worker-id <dead-worker-id> \
  --seconds-since-heartbeat 30
# либо явно потерянная job:
docker compose run --rm web python backend/manage.py recover_stalled_tasks \
  --confirm-worker-failure --job-id <lost-job-id>
```

Отсутствие heartbeat без подтверждения не является основанием для прерывания. Долгий расчёт с budget останавливается управляемым дочерним процессом; точность до миллисекунды не обещается. Автоматический повтор не выполняется.

Проверки этапов 2–3.1 выполняются в отдельной тестовой БД:

```bash
docker compose run --rm web python backend/manage.py test jobs -v 2 --noinput
docker compose run --rm web python backend/manage.py test accounts jobs ui -v 1 --noinput
docker compose run --rm web python backend/manage.py makemigrations --check --dry-run
docker compose run --rm web python backend/manage.py check
```

Результат сохранён после `docker compose down && docker compose up -d`; постоянный volume не удаляется.

## Backup и восстановление PostgreSQL (этап 6)

Backup выполняется штатным `pg_dump` внутри контейнера `db` в custom-формате. Файл сохраняется только во временном каталоге за пределами репозитория и не должен добавляться в Git:

```bash
backup_dir="$(mktemp -d)"
backup_file="$backup_dir/compute-server-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose exec -T db sh -c \
  'pg_dump --format=custom --no-owner --no-acl -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  > "$backup_file"
```

Восстановление проверяется только в отдельной временной базе; `POSTGRES_DB` рабочей базы не используется как цель `pg_restore`:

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

Сравнивать нужно не только количество строк, но и выбранные учётные записи пользователей приложения, задачи, результаты, сообщения, checkpoints и записи `procrastinate_jobs`. Удаление временной БД в этой процедуре безопасно: постоянный `postgres_data` и рабочая БД не затрагиваются.

Проверка этапа 6: custom dump размером 102484 байта восстановлен в отдельную БД; counts до и после совпали (`25|82|281|88`), checkpoint interrupted-задачи сохранился.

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

Подпапки `backend/...` содержат документацию модулей и исходный код. Браузерный UI реализован в Django-приложении [`backend/ui`](backend/ui) с общими шаблонами, CSS и JavaScript; worker и PostgreSQL браузеру не доступны.

## Регистрация и доступ (этап 4)

Регистрация принимает `username`, пароль и подтверждение пароля, а также необязательный `email`. Используются `UserCreationForm`, стандартные валидаторы паролей и уникальность `username`; email не подтверждается, восстановление пароля по email не реализовано. Новый пользователь получает только группу `User`, `is_staff=False` и `is_superuser=False`.

| Роль | Доступ |
|---|---|
| Guest | публичные маршруты; нет задач и вычислений |
| User | собственные задачи, сообщения, cancel и resume |
| Admin | те же задачи только у себя плюс управление обычными пользователями в Django Admin |

Все API задач проверяют активность сессии и владельца. Django Admin не даёт обычному Admin менять себя или технического superuser-а, назначать произвольные permissions, управлять паролем superuser-а или удалять пользователей. Технический superuser создаётся стандартной командой:

```bash
docker compose run --rm web python backend/manage.py createsuperuser
```

Результаты проверок RBAC и ограничения описаны в [`backend/accounts/ACCOUNTS.md`](backend/accounts/ACCOUNTS.md).

## Как подключить новый вычислительный модуль

1. Добавьте в `backend/computations/registry.py` функции `validate`, `run` и, если нужен resume, `validate_checkpoint`; зарегистрируйте их в `REGISTRY` с новой версией.
2. При каждом шаге вызывайте `reporter.report()` с progress/message, `partial_result`, module-owned `checkpoint` и, для истории, компактным `frame` и `frame_step`. Не смешивайте checkpoint (resume), partial result (последний оперативный результат) и TaskFrame (история визуализации).
3. Проверьте JSON-совместимость, границы параметров, размер кадра и поведение в обычном и bounded-child выполнении. Для Canvas храните минимальное детерминированное состояние и восстанавливайте геометрию в JavaScript.
4. Добавьте поля в `TaskCreateForm`, JSON-сборку `task_create.js`, отображение страницы и тесты API/прав/границ; при изменении модели создайте Django migration.
5. Обновите [`backend/computations/COMPUTATIONS.md`](backend/computations/COMPUTATIONS.md), [`backend/jobs/JOBS.md`](backend/jobs/JOBS.md), [`backend/ui/UI.md`](backend/ui/UI.md), [`ARCHITECTURE.md`](ARCHITECTURE.md) и [`PLAN.md`](PLAN.md). Очередь, dispatcher и owner-checks менять не требуется.

## Браузерный интерфейс (этапы 5 и 7)

Маршруты интерфейса: `/accounts/register/`, `/accounts/login/`, `/tasks/`, `/tasks/new/` и `/tasks/<uuid>/`. Страница задачи обновляет detail и историю сообщений примерно каждые 2 секунды, показывает отдельно progress алгоритма и расход временного бюджета, поддерживает отмену queued-задачи, resume только при серверном `can_resume` и удаление terminal Task после подтверждения. Polling прекращается для всех terminal statuses, включая `timed_out`; появившаяся после timeout кнопка resume не требует reload.

При запуске Compose `web` слушает только `127.0.0.1:8000` внутри Ubuntu. Из Windows через существующий NAT SSH-проброс откройте PowerShell и оставьте запущенным:

```powershell
ssh -N -L 8000:127.0.0.1:8000 -p 2222 nastya@127.0.0.1
```

Затем откройте в браузере Windows: <http://127.0.0.1:8000/>. Имя учётной записи Ubuntu `nastya` предполагает существующую запись из пути проекта; при другом имени замените его в SSH-команде. Терминал с `ssh -N` должен оставаться открытым.

## Границы MVP

**В MVP (этапы 0–8):** регистрация по логину/паролю, User/Admin, смена и сброс пароля, необязательный email, Django Admin, единый русскоязычный интерфейс, двухшаговое создание пяти вычислителей, именованные задачи, личный кабинет с фильтрами и лимитами, очередь, 2 workers, строгий budget scheduler с защитой от голодания, progress/сообщения, partial result/checkpoint/resume, timeout, TaskFrame API, Canvas-просмотр истории, точная загрузка JSON, отмена *ожидающей* задачи, удаление terminal задач с защитой parent_task, адресное recovery без автоматического перезапуска, тесты.

**После MVP:** публичные готовые результаты и доступ Guest по секретному коду, публикация в интернете и HTTPS, принудительная отмена выполняющегося вычисления, реальные модули МКЭ, графики/видео/большие файлы, специализация работников и распределение по разным хостам.

Этап 3.1 является частью согласованного MVP. За его пределами остаются публичные production-функции, реальные МКЭ-вычислители, большие файлы/графики и расширенная политика CPU/RAM.

Этап 8 реализует пользовательский интерфейс и UX; финальная подготовка демонстрации относится к этапу 9.

## Этап 9: демонстрация и ручная приёмка

### Короткий демонстрационный сценарий

1. В Ubuntu убедиться, что `db` healthy, `web` и два `worker` запущены; из Windows оставить SSH-туннель `ssh -N -L 8000:127.0.0.1:8000 -p 2222 <ubuntu-user>@127.0.0.1` и открыть <http://127.0.0.1:8000/>.
2. Зарегистрировать пользователя с необязательным email, войти и открыть «Новая задача».
3. Выбрать `prime_check`: поле «Проверяемое число» должно быть видно, задержки в пользовательской форме нет; указать `13` и имя `Проверка простоты`, дождаться `Завершена` и человекочитаемого вывода «Число 13 — простое».
4. Создать `factorial` с именем и большим `n` (например, `25`), показать точное равенство `25! = ...`, сообщения и технический блок «Показать JSON», затем скачать JSON; повторить расчёт и убедиться, что параметры и имя предзаполнены.
5. Создать `sierpinski` с глубиной 20, открыть Canvas, проверить текущий уровень и количество треугольников, дождаться кадров, выбрать предыдущий/следующий кадр и перезагрузить страницу: история должна восстановиться, а выбор кадра не должен ставить новую задачу.
6. На странице аккаунта выполнить смену пароля с пробелами по краям, выйти и войти с тем же паролем; затем открыть password reset. В локальном MVP письмо проверяется через locmem backend, SMTP-доставка не требуется.

### Перечень GUI-тестов

| Проверка | Ожидаемый результат |
|---|---|
| Guest открывает `/` | Перенаправление на login; приватные задачи не видны |
| Регистрация/login/logout | Русские формы, CSRF, POST-only logout, возврат на список задач |
| Выбор каждого из пяти вычислителей | На шаге параметров виден только выбранный блок; `prime_check` показывает свои поля |
| Человекочитаемые результаты | Квадрат показывает равенство, факториал — `n! = значение`, простота — заключение и делитель, progress — шаги и состояние, Sierpinski — Canvas, уровень, число треугольников и историю кадров |
| Технические сведения и ID | Все JSON-поля находятся в одном «Показать JSON»; UUID отсутствует в заголовке, «Скопировать ID» показывает подтверждение, счётчик обгонов не отображается |
| Пустая демонстрационная задержка | Задача успешно выполняется без ошибки валидации |
| Повтор расчёта | Имя, параметры, budget и frame interval предзаполнены прежними значениями |
| Polling и временная потеря соединения | Ошибка отображается, polling продолжает попытки; после возврата сети появляется сообщение о восстановлении |
| Progress/checkpoint/resume/timeout | Состояния и шкалы различаются; resume доступен только при совместимом checkpoint |
| Resume после timeout | Polling без перезагрузки показывает кнопку, новый budget или отсутствие ограничения; новая задача содержит связь с исходной |
| Удаление задач | Корзина доступна только для terminal Task; подтверждение, CSRF, каскад истории и запрет удаления parent с продолжениями |
| Cancel queued | Ожидающая задача становится `cancelled`; выполняющаяся задача не обещает принудительную отмену |
| Search/status filter/download | Список фильтруется по имени и статусу; JSON скачивается без потери больших целых |
| Password change/reset | Пробелы в пароле сохраняются; известный и неизвестный email дают одинаковое завершение reset-flow |
| Loader ожидания | При коротком запросе анимация появляется только после 300 мс; при очереди и выполнении видна отдельно от реального progress, не блокирует кнопки и исчезает после успеха или ошибки |
| Стиль ползунка кадров | Ползунок выровнен по ширине изображения; тонкая дорожка и компактный бегунок используют цвета интерфейса, под ползунком виден уровень из максимальной глубины, клавиатурный focus сохраняется |
| Sierpinski Canvas | При interval 1 доступны уровни 0..n; при большем interval доступны все сохранённые кадры и итоговый уровень, крайние позиции и кнопки работают, Canvas листается локально, последний кадр восстанавливается после reload |

Вручную Настя уже подтвердила вычислительные модули, скачивание результатов, историю, фильтры, ограничение времени и оформление ползунка. Проверки Codex включают серверные тесты, HTML/JS-контракты и live HTTP. Визуальное появление resume без reload, подтверждение корзины и адаптивность новых элементов должна отдельно проверить Настя в Windows-браузере; HTTP и Django-тесты не закрывают этот ручной критерий.

## Как передавать контекст в новый чат

1. Передать `ARCHITECTURE.md` (глобальные ограничения) и соответствующий модульный `.md` (локальные контракты).
2. Добавить только нужные файлы кода и фрагмент текущего этапа из `PLAN.md`.
3. Если меняется внешний контракт модуля — сначала обновить **его** `.md`-файл, затем при необходимости краткую ссылку/связь в `ARCHITECTURE.md`.
4. После проверки этапа обновить фактический статус в `PLAN.md` и сделать коммит.

**Источник истины:** подробное описание принадлежит модулю. Общий документ не дублирует поля моделей и каждый API-маршрут. Не считать будущий план работающей реализацией.
