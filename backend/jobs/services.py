from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from computations.registry import get_computation
from .models import Task, TaskAdmissionLock, TaskMessage
from .queue import cancel_process_task, defer_process_task, finish_process_task


class TaskCreationError(Exception):
    """The task and its queue job could not be created atomically."""


class TaskLimitExceeded(TaskCreationError):
    """The global or per-user unfinished task limit was reached."""


class TaskCancellationError(Exception):
    """A queued task could not be cancelled."""


UNFINISHED_STATUSES = (Task.Status.QUEUED, Task.Status.RUNNING)


def create_task(*, owner: Any, task_type: str, parameters: dict[str, Any]) -> Task:
    """Create a Task and its Procrastinate job in one PostgreSQL transaction.

    Procrastinate 3.12 documents ``connection=`` for atomic deferral. Passing
    Django's underlying psycopg connection makes the queue INSERT participate
    in the same transaction as the ORM INSERT.
    """

    computation = get_computation(task_type)
    if computation is None:
        raise TaskCreationError("Unknown task type.")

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
                "has been reached."
            )
        if unfinished.filter(owner=owner).count() >= settings.MAX_UNFINISHED_TASKS_PER_USER:
            raise TaskLimitExceeded(
                "The per-user limit of "
                f"{settings.MAX_UNFINISHED_TASKS_PER_USER} unfinished tasks has been "
                "reached."
            )

        task = Task.objects.create(
            owner=owner,
            task_type=task_type,
            module_version=computation.version,
            parameters=parameters,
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


def claim_task_for_execution(task_id: str) -> Task | None:
    """Atomically transition one queued task to running."""

    with transaction.atomic():
        task = Task.objects.select_for_update().filter(id=task_id).first()
        if task is None or task.status != Task.Status.QUEUED:
            return None
        task.status = Task.Status.RUNNING
        task.started_at = timezone.now()
        task.save(update_fields=("status", "started_at"))
        return task


def report_task_event(
    *, task_id: str, progress: int | None = None, message: str | None = None
) -> bool:
    """Persist a progress/message event only while the task is running."""

    if progress is not None and not 0 <= progress <= 100:
        raise ValueError("progress must be between 0 and 100")
    if message is not None and not message:
        raise ValueError("message must not be empty")
    if progress is None and message is None:
        raise ValueError("progress or message is required")

    with transaction.atomic():
        task = Task.objects.select_for_update().filter(id=task_id).first()
        if task is None or task.status != Task.Status.RUNNING:
            return False
        if progress is not None:
            task.progress = progress
            task.save(update_fields=("progress",))
        if message is not None:
            TaskMessage.objects.create(
                task=task,
                text=message,
                progress=progress,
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


def reconcile_interrupted_task(*, task_id: str, job_id: int, error: str) -> bool:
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
        task.status = Task.Status.INTERRUPTED
        task.error = error[:4000]
        task.finished_at = timezone.now()
        task.save(update_fields=("status", "error", "finished_at"))
    return True
