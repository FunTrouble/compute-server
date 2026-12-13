from __future__ import annotations

from typing import Any

from django.db import connection, transaction

from computations.registry import get_computation
from .models import Task
from .queue import defer_process_task


class TaskCreationError(Exception):
    """The task and its queue job could not be created atomically."""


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
