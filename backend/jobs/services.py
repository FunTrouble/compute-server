from __future__ import annotations

import json
from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from computations.registry import get_computation
from .models import Task, TaskAdmissionLock, TaskFrame, TaskMessage
from .queue import cancel_process_task, defer_process_task, finish_process_task


class TaskCreationError(Exception):
    """The task and its queue job could not be created atomically."""


class TaskLimitExceeded(TaskCreationError):
    """The global or per-user unfinished task limit was reached."""

    def __init__(self, message: str, *, scope: str):
        super().__init__(message)
        self.scope = scope


class TaskCancellationError(Exception):
    """A queued task could not be cancelled."""


class TaskResumeError(Exception):
    """A task cannot be resumed from its saved computation state."""


class TaskDeletionError(Exception):
    """A task cannot be deleted under the lifecycle or ownership contract."""


UNFINISHED_STATUSES = (Task.Status.QUEUED, Task.Status.RUNNING)


UNSET = object()


def resume_unavailable_reason(task: Task) -> str | None:
    """Return a user-facing reason when a terminal task cannot be resumed."""

    if task.status not in Task.RESUMABLE_STATUSES:
        return None
    computation = get_computation(task.task_type)
    if computation is None:
        return "Продолжение недоступно: вычислитель больше не зарегистрирован."
    if not computation.supports_resume:
        return "Продолжение недоступно: этот вычислитель не сохраняет состояния для продолжения."
    if task.module_version != computation.version:
        return "Продолжение недоступно: версия вычислителя изменилась."
    if task.checkpoint is None:
        return "Продолжение недоступно: совместимого сохранённого состояния нет."
    if computation.validate_checkpoint is None:
        return "Продолжение недоступно: вычислитель не умеет проверять сохранённое состояние."
    try:
        computation.validate_checkpoint(task.parameters, task.checkpoint)
    except ValueError:
        return "Продолжение недоступно: сохранённое состояние больше не совместимо с параметрами."
    return None


def validate_time_limit(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("time_limit_seconds must be a positive integer or null.")
    return value


def validate_frame_interval(value: Any) -> int:
    if value is None:
        return settings.DEFAULT_TASK_FRAME_INTERVAL
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("frame_interval must be a positive integer.")
    if value > settings.MAX_TASK_FRAME_INTERVAL:
        raise ValueError(
            "frame_interval must not exceed "
            f"{settings.MAX_TASK_FRAME_INTERVAL}."
        )
    return value


def _validate_json_value(value: Any, field_name: str) -> None:
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must contain JSON-compatible data.") from exc


def create_task(
    *,
    owner: Any,
    name: str = "",
    task_type: str,
    parameters: dict[str, Any],
    time_limit_seconds: int | None = None,
    parent_task: Task | None = None,
    checkpoint: Any = None,
    partial_result: Any = None,
    checkpoint_updated_at=None,
    frame_interval: int | None = None,
) -> Task:
    """Create a Task and its Procrastinate job in one PostgreSQL transaction.

    Procrastinate 3.12 documents ``connection=`` for atomic deferral. Passing
    Django's underlying psycopg connection makes the queue INSERT participate
    in the same transaction as the ORM INSERT.
    """

    computation = get_computation(task_type)
    if computation is None:
        raise TaskCreationError("Unknown task type.")
    try:
        if not isinstance(name, str) or len(name) > 200:
            raise ValueError("name must be a string of no more than 200 characters.")
        time_limit_seconds = validate_time_limit(time_limit_seconds)
        _validate_json_value(parameters, "parameters")
        _validate_json_value(checkpoint, "checkpoint")
        _validate_json_value(partial_result, "partial_result")
        frame_interval = validate_frame_interval(frame_interval)
    except ValueError as exc:
        raise TaskCreationError(str(exc)) from exc

    with transaction.atomic():
        # This singleton row is the serialization point for all admissions. A
        # count without this lock is racy when two HTTP requests run together.
        # The migration seeds this row in production. ``flush`` removes data
        # from test databases, so keep the fallback idempotent as well.
        TaskAdmissionLock.objects.get_or_create(pk=1)
        TaskAdmissionLock.objects.select_for_update().get(pk=1)
        unfinished = Task.objects.filter(status__in=UNFINISHED_STATUSES)
        if unfinished.count() >= settings.MAX_UNFINISHED_TASKS:
            raise TaskLimitExceeded(
                f"The global limit of {settings.MAX_UNFINISHED_TASKS} unfinished tasks "
                "has been reached.",
                scope="global",
            )
        if unfinished.filter(owner=owner).count() >= settings.MAX_UNFINISHED_TASKS_PER_USER:
            raise TaskLimitExceeded(
                "The per-user limit of "
                f"{settings.MAX_UNFINISHED_TASKS_PER_USER} unfinished tasks has been "
                "reached.",
                scope="user",
            )

        task = Task.objects.create(
            owner=owner,
            name=name.strip(),
            task_type=task_type,
            module_version=computation.version,
            parameters=parameters,
            time_limit_seconds=time_limit_seconds,
            parent_task=parent_task,
            checkpoint=checkpoint,
            partial_result=partial_result,
            checkpoint_updated_at=checkpoint_updated_at,
            frame_interval=frame_interval,
        )

        connection.ensure_connection()
        raw_connection = connection.connection
        if raw_connection is None:  # pragma: no cover - ensure_connection guarantees it
            raise TaskCreationError("Database connection is unavailable.")

        try:
            queue_job_id = defer_process_task(
                task_id=str(task.id),
                connection=raw_connection,
            )
        except Exception as exc:
            raise TaskCreationError("Queue job could not be created.") from exc
        task.queue_job_id = queue_job_id
        task.save(update_fields=("queue_job_id",))

    return task


def claim_task_for_execution(task_id: str, queue_job_id: int | None = None) -> Task | None:
    """Claim a task exactly once, accepting only a matching queue reservation.

    The normal worker path changes both Task and its Procrastinate job to
    ``running``/``doing`` in the scheduler transaction.  A direct dispatcher
    call may still claim a queued Task for tests and recovery helpers, but it
    must never re-enter an already running computation.  The worker context
    supplies the reserved queue job id so a duplicate dispatch cannot reuse a
    merely matching Task UUID.
    """

    with transaction.atomic():
        task = Task.objects.select_for_update().filter(id=task_id).first()
        if task is None:
            return None
        if task.status == Task.Status.QUEUED:
            if queue_job_id is not None:
                # A Procrastinate job with a queue id must have been reserved
                # by PriorityJobManager before dispatch.  Do not silently
                # turn a stale or mismatched reservation into execution.
                return None
            claimed_at = timezone.now()
            task.status = Task.Status.RUNNING
            task.started_at = timezone.now()
            task.execution_claimed_at = claimed_at
            task.save(update_fields=("status", "started_at", "execution_claimed_at"))
            return task
        if task.status != Task.Status.RUNNING or queue_job_id is None:
            return None
        if task.queue_job_id != queue_job_id:
            return None
        connection.ensure_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT status FROM procrastinate_jobs WHERE id = %s FOR SHARE",
                [queue_job_id],
            )
            queue_row = cursor.fetchone()
        if queue_row is None or queue_row[0] != "doing":
            return None
        claimed_at = timezone.now()
        updated = Task.objects.filter(
            id=task.id,
            status=Task.Status.RUNNING,
            queue_job_id=queue_job_id,
            execution_claimed_at__isnull=True,
        ).update(execution_claimed_at=claimed_at)
        if not updated:
            return None
        task.execution_claimed_at = claimed_at
        return task


def report_task_event(
    *,
    task_id: str,
    progress: int | None = None,
    message: str | None = None,
    partial_result: Any = UNSET,
    checkpoint: Any = UNSET,
    frame: Any = UNSET,
    frame_step: int | None = None,
) -> bool:
    """Atomically persist the newest computation event while task is running."""

    if progress is not None and not 0 <= progress <= 100:
        raise ValueError("progress must be between 0 and 100")
    if message is not None and not message:
        raise ValueError("message must not be empty")
    if (
        progress is None
        and message is None
        and partial_result is UNSET
        and checkpoint is UNSET
        and frame is UNSET
    ):
        raise ValueError("progress, message, partial_result or checkpoint is required")
    if partial_result is not UNSET:
        _validate_json_value(partial_result, "partial_result")
    if checkpoint is not UNSET:
        _validate_json_value(checkpoint, "checkpoint")
    if frame is not UNSET:
        _validate_json_value(frame, "frame")
        if frame_step is None and isinstance(frame, dict):
            candidate = frame.get("step")
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                frame_step = candidate
        if frame_step is None:
            raise ValueError("frame_step is required for a frame.")
        if isinstance(frame_step, bool) or not isinstance(frame_step, int) or frame_step < 0:
            raise ValueError("frame_step must be a non-negative integer.")
        frame_size = len(json.dumps(frame, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if frame_size > settings.MAX_TASK_FRAME_BYTES:
            raise ValueError(
                f"frame exceeds the {settings.MAX_TASK_FRAME_BYTES}-byte limit."
            )

    with transaction.atomic():
        task = Task.objects.select_for_update().filter(id=task_id).first()
        if task is None or task.status != Task.Status.RUNNING:
            return False
        if progress is not None:
            task.progress = progress
        update_fields = []
        if progress is not None:
            update_fields.append("progress")
        if partial_result is not UNSET:
            task.partial_result = partial_result
            update_fields.append("partial_result")
        if checkpoint is not UNSET:
            task.checkpoint = checkpoint
            task.checkpoint_updated_at = timezone.now()
            update_fields.extend(("checkpoint", "checkpoint_updated_at"))
        if update_fields:
            task.save(update_fields=tuple(update_fields))
        if message is not None:
            TaskMessage.objects.create(
                task=task,
                text=message,
                progress=progress,
            )
        if frame is not UNSET and (
            frame_step % task.frame_interval == 0 or progress == 100
        ):
            frame_query = TaskFrame.objects.filter(task=task, step=frame_step)
            if not frame_query.exists() and task.frames.count() >= settings.MAX_TASK_FRAMES:
                # Computation events must not turn a full visualization history
                # into a failed mathematical computation. Keep the historical
                # direct-call error for non-progress events, while worker events
                # simply skip old frames and reserve one slot for the final one.
                if progress is None:
                    raise ValueError(
                        f"task frame limit of {settings.MAX_TASK_FRAMES} has been reached."
                    )
                if progress == 100:
                    TaskFrame.objects.filter(task=task).order_by("-step", "-id").first().delete()
                else:
                    return True
            TaskFrame.objects.update_or_create(
                task=task,
                step=frame_step,
                defaults={"data": frame},
            )
    return True


def complete_task(task_id: str, result: dict[str, Any]) -> bool:
    """Store a result only if this worker still owns a running task."""

    return bool(
        Task.objects.filter(id=task_id, status=Task.Status.RUNNING).update(
            status=Task.Status.COMPLETED,
            progress=100,
            result=result,
            finished_at=timezone.now(),
        )
    )


def fail_task(task_id: str, error: str) -> bool:
    """Store a computation error without removing prior messages/progress."""

    return bool(
        Task.objects.filter(id=task_id, status=Task.Status.RUNNING).update(
            status=Task.Status.FAILED,
            error=error[:4000],
            finished_at=timezone.now(),
        )
    )


def timeout_task(task_id: str, error: str | None = None) -> bool:
    """Mark a running task timed out without touching its saved state."""

    values = {"status": Task.Status.TIMED_OUT, "finished_at": timezone.now()}
    if error:
        values["error"] = error[:4000]
    return bool(
        Task.objects.filter(id=task_id, status=Task.Status.RUNNING).update(**values)
    )


def interrupt_task(task_id: str, error: str) -> bool:
    """Mark a confirmed lost execution as interrupted, idempotently."""

    with transaction.atomic():
        task = Task.objects.select_for_update().filter(id=task_id).first()
        if task is None or task.status != Task.Status.RUNNING:
            return False
        task.status = Task.Status.INTERRUPTED
        task.error = error[:4000]
        task.finished_at = timezone.now()
        task.save(update_fields=("status", "error", "finished_at"))
    return True


def cancel_queued_task(*, task_id: str, owner: Any) -> Task:
    """Cancel a queued task and its todo job in one database transaction."""

    with transaction.atomic():
        TaskAdmissionLock.objects.get_or_create(pk=1)
        TaskAdmissionLock.objects.select_for_update().get(pk=1)
        task = (
            Task.objects.select_for_update()
            .filter(id=task_id, owner=owner)
            .first()
        )
        if task is None:
            raise TaskCancellationError("Task not found.")
        if task.status != Task.Status.QUEUED:
            raise TaskCancellationError("Only a queued task can be cancelled.")

        connection.ensure_connection()
        raw_connection = connection.connection
        if raw_connection is None:  # pragma: no cover
            raise TaskCancellationError("Database connection is unavailable.")
        try:
            cancelled = cancel_process_task(
                job_id=task.queue_job_id,
                connection=raw_connection,
            )
        except Exception as exc:
            raise TaskCancellationError("Queue job could not be cancelled.") from exc
        if not cancelled:
            # The worker may have fetched the job between the request and this
            # lock. Keeping Task queued would lie about the queue, so report a
            # conflict and let the worker claim it.
            raise TaskCancellationError("Task is already being started.")

        task.status = Task.Status.CANCELLED
        task.finished_at = timezone.now()
        task.save(update_fields=("status", "finished_at"))
        return task


def reconcile_interrupted_task(
    *,
    task_id: str,
    job_id: int,
    error: str,
    expected_worker_id: int | None = None,
    stalled_seconds: float | None = None,
) -> bool:
    """Reconcile a confirmed lost job and preserve a safe Task terminal state.

    A worker can die after Procrastinate changes ``todo`` to ``doing`` but
    before the dispatcher claims the Task. In that narrow window we perform
    the queued -> running -> interrupted transition inside this transaction;
    ordinary queued jobs are never touched because they are not returned by
    ``get_stalled_jobs``.
    """

    with transaction.atomic():
        task = Task.objects.select_for_update().filter(id=task_id).first()
        if task is None:
            return False
        connection.ensure_connection()
        raw_connection = connection.connection
        if raw_connection is None:  # pragma: no cover
            raise TaskCreationError("Database connection is unavailable.")
        with raw_connection.cursor() as cursor:
            cursor.execute(
                "SELECT status, task_name, worker_id "
                "FROM procrastinate_jobs WHERE id = %s FOR UPDATE",
                [job_id],
            )
            queue_row = cursor.fetchone()
        if queue_row is None or task.queue_job_id != job_id:
            return False
        if queue_row[0] != "doing" or queue_row[1] != "computations.tasks.process_task":
            return False
        if expected_worker_id is not None and queue_row[2] != expected_worker_id:
            return False
        if expected_worker_id is not None and stalled_seconds is not None:
            with raw_connection.cursor() as cursor:
                cursor.execute(
                    "SELECT last_heartbeat FROM procrastinate_workers "
                    "WHERE id = %s FOR SHARE",
                    [expected_worker_id],
                )
                worker_row = cursor.fetchone()
            if worker_row is not None:
                cursor_time = timezone.now()
                heartbeat_age = (cursor_time - worker_row[0]).total_seconds()
                if heartbeat_age <= stalled_seconds:
                    return False
        try:
            finish_process_task(job_id=job_id, connection=raw_connection)
        except Exception as exc:
            raise TaskCreationError("Lost queue job could not be reconciled.") from exc
        if task.status in Task.TERMINAL_STATUSES:
            # The subject state is already protected; finish the stale queue
            # row without reopening or rewriting the terminal Task.
            return False
        if task.status == Task.Status.QUEUED:
            task.status = Task.Status.RUNNING
            task.started_at = timezone.now()
            task.save(update_fields=("status", "started_at"))
            # A recovery transition is not an execution claim. Preserve a
            # claim already made by a dispatcher and never create a new one.
        task.status = Task.Status.INTERRUPTED
        task.error = error[:4000]
        task.finished_at = timezone.now()
        task.save(update_fields=("status", "error", "finished_at"))
    return True


def resume_task(*, parent: Task, owner: Any, time_limit_seconds: int | None) -> Task:
    """Create a fresh queued task from a validated, module-owned checkpoint."""

    if parent.owner_id != owner.id:
        raise TaskResumeError("Task not found.")
    if parent.status not in Task.RESUMABLE_STATUSES:
        raise TaskResumeError("Only an unfinished task can be resumed.")
    computation = get_computation(parent.task_type)
    resume_error = resume_unavailable_reason(parent)
    if resume_error:
        raise TaskResumeError(resume_error)
    try:
        computation.validate_checkpoint(parent.parameters, parent.checkpoint)
        time_limit_seconds = validate_time_limit(time_limit_seconds)
        _validate_json_value(parent.checkpoint, "checkpoint")
        _validate_json_value(parent.partial_result, "partial_result")
    except ValueError as exc:
        raise TaskResumeError(str(exc)) from exc

    return create_task(
        owner=owner,
        name=parent.name,
        task_type=parent.task_type,
        parameters=parent.parameters,
        time_limit_seconds=time_limit_seconds,
        parent_task=parent,
        checkpoint=parent.checkpoint,
        partial_result=parent.partial_result,
        checkpoint_updated_at=parent.checkpoint_updated_at or timezone.now(),
        frame_interval=parent.frame_interval,
    )


def delete_task(*, task_id: str, owner: Any) -> None:
    """Delete an owned terminal task while preserving parent_task protection."""

    with transaction.atomic():
        task = (
            Task.objects.select_for_update()
            .filter(id=task_id, owner=owner)
            .first()
        )
        if task is None:
            raise TaskDeletionError("Task not found.")
        if task.status not in Task.TERMINAL_STATUSES:
            raise TaskDeletionError(
                "Удалять можно только задачу, которая уже завершена, прервана, отменена или превысила лимит времени."
            )
        if task.resumed_tasks.exists():
            raise TaskDeletionError(
                "Исходную задачу нельзя удалить: у неё есть продолженные вычисления. "
                "Сначала удалите продолжения."
            )
        try:
            task.delete()
        except ProtectedError as exc:
            raise TaskDeletionError(
                "Исходную задачу нельзя удалить: у неё есть продолженные вычисления. "
                "Сначала удалите продолжения."
            ) from exc
