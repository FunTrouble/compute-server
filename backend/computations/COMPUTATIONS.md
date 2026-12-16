# Модуль `computations`: реестр и dispatcher

**Состояние на 16.12.2026:** этапы 7–8 проверены; автоматизированные UX-изменения этапа 9 сохраняют API-контракт. `square` и `progress_test` сохранены для обратной совместимости, доступны `factorial`, `prime_check`, `sierpinski`, TaskFrame reporter и Canvas-контракт.

## Ответственность

- реестр типизированных вычислителей и версия модуля;
- проверка JSON-параметров и checkpoint;
- единый dispatcher, вызываемый Procrastinate job `process_task` по UUID;
- `ComputationReporter` для прогресса, сообщений и последнего состояния;
- управляемое выполнение задач с бюджетом и корректное завершение child process.
- передачу и ограниченное сохранение кадров эволюции, включая timeout-child.

**Не отвечает:** за владельца, лимиты, HTTP и переходы Task — это [jobs](../jobs/JOBS.md).

## Контракт вычислителя

Регистрация описывает `version`, `validate(parameters)`, `run(parameters, reporter, checkpoint)`, `supports_resume` и, для resume, `validate_checkpoint(parameters, checkpoint)`. Все входы, события и результат должны быть JSON-совместимыми.

```python
reporter.report(
    progress=step_percent,
    message="Completed step 2/10.",
    partial_result={"completed_steps": 2},
    checkpoint={"version": "1.0", "step": 2},
    frame={"step": 2, "value": "..."},
    frame_step=2,
)
```

`progress`/`message` можно передавать без state. Каждый успешный event атомарно заменяет `partial_result` и `checkpoint` Task; `checkpoint_updated_at` обновляется при checkpoint. Reporter возвращает `False`, если Task уже terminal (или была подтверждённо прервана); вычислитель не должен считать такое событие успешным. Worker отдельно сохраняет историю `TaskMessage`.

`frame` — отдельное JSON-состояние для истории `TaskFrame`; `frame_step` — номер алгоритмического шага. Reporter применяет `Task.frame_interval`, лимит `MAX_TASK_FRAMES` и лимит UTF-8 JSON `MAX_TASK_FRAME_BYTES`; event с `progress=100` сохраняет итоговый кадр даже при некратном интервале. Заполнение лимита пропускает обычные новые кадры и не прерывает вычислитель, резервируя место для финального кадра в пределах существующего лимита. В bounded child кадр проходит через pipe как сериализованное событие, затем сохраняется родительским reporter.

Checkpoint — собственный формат зарегистрированного модуля, а не универсальный снимок Python-процесса. Resume допустим только после проверки версии, структуры и значений модулем. Один процент прогресса сам по себе не является восстановимым состоянием.

## Зарегистрированные тестовые вычислители

- `square`, версия `1.0`: `{"value": integer}` → квадрат; сохранён для обратной совместимости, resume не поддерживает.
- `progress_test`, версия `1.0`: `{"steps": 1..100, "step_duration_ms": 0..10000, "fail_at": integer|null}`. Каждый шаг сообщает progress/message, пишет `{version, step}` checkpoint и `{completed_steps}` partial result; `fail_at` воспроизводимо проверяет ошибку. При resume продолжает с `step + 1`, поэтому итог совпадает с непрерывным запуском.
- `factorial`, версия `1.0`: `{"n": 0..1000, "step_duration_ms": 0..10000}`. Результат и состояние хранятся десятичными строками, поэтому большие целые не теряются в JSON/JavaScript; resume продолжает с точного значения checkpoint. В новой пользовательской форме задержка не показывается и передаётся как 0.
- `prime_check`, версия `1.0`: `{"number": 0..10^12, "step_duration_ms": 0..10000}`. Делители проверяются последовательно от 2 до `isqrt(number)`, а найденный делитель завершает задачу досрочно. В новой пользовательской форме задержка не показывается и передаётся как 0.
- `sierpinski`, версия `1.0`: `{"depth": 0..20, "step_duration_ms": 0..10000}`. Каждый уровень — кадр и checkpoint; кадр содержит только `version`, `depth`, `level`, а Canvas восстанавливает геометрию локально и прекращает рекурсию на субпиксельном уровне. В новой пользовательской форме задержка не показывается и передаётся как 0.

`step_duration_ms` у `factorial`, `prime_check` и `sierpinski` не удаляется из валидаторов: это сохраняет старые API-задачи и совместимость их checkpoint. Новые задачи через UI используют нулевую задержку; искусственная задержка остаётся пользовательской настройкой только `progress_test`.

## Dispatcher и timeout

Обычная задача выполняется в worker-потоке. Для `time_limit_seconds` dispatcher запускает тот же зарегистрированный обработчик в отдельном дочернем процессе, принимает только сериализованные reporter events ограниченными batches и сравнивает monotonic deadline. Результат оценивается по monotonic timestamp самого child, поэтому задержка чтения pipe не превращает завершение до deadline в timeout, а результат после deadline остаётся timeout. При timeout процесс завершается через управляемую остановку, затем `kill` как fallback; `prctl(PR_SET_PDEATHSIG)` защищает дочерний процесс от переживания аварийного worker. Worker делает join/close до освобождения queue slot; после этого Task переводится в `timed_out`, а внутренняя queue job корректно завершается без retry.

Измеряемая граница остановки включает частоту polling, ограничение batches, задержку PostgreSQL/процесса и принудительный fallback; точность до миллисекунды не обещается. Уже сохранённый checkpoint не переписывается специальным событием timeout. Поздние events безопасны: jobs-адаптер проверяет `status=running`.

## Procrastinate

Для sierpinski вычислитель создаёт кадры уровней 0..depth; при frame_interval больше 1 сохраняются кратные интервалу уровни и обязательный итоговый уровень depth. Уровень 0 — исходный сплошной треугольник, а Canvas восстанавливает геометрию по компактному полю level.

`computations.tasks.process_task` получает UUID и внутренний Procrastinate context с подтверждённым queue job id; dispatcher атомарно выдаёт право выполнения только одному вызову через `Task.execution_claimed_at` и не запускает повторно уже claimed `running` Task. Планировщик переопределяет `JobManager.fetch_job()` с PostgreSQL-атомарным резервированием; отдельной очереди нет. `square` infrastructure job остаётся обычной Procrastinate job.

## Критерии готовности

- [x] Реестр выбирает модуль по `task_type` и сохраняет `module_version`.
- [x] `ComputationReporter` атомарно записывает progress, messages, partial result и checkpoint только для running Task.
- [x] `square` совместим со старым контрактом.
- [x] `progress_test` воспроизводимо проверяет успех, ошибку, timeout и resume.
- [x] `factorial`, `prime_check` и `sierpinski` проверяют границы, progress, partial result, checkpoint/resume и задержку.
- [x] Кадры проходят через обычный и bounded-child reporter, сохраняются после завершения и защищены API владельца.
- [x] Timeout не оставляет фонового child process и не запускает retry.

**Связи:** [jobs](../jobs/JOBS.md) · [infrastructure](../../infrastructure/INFRASTRUCTURE.md) · [общая архитектура](../../ARCHITECTURE.md).
