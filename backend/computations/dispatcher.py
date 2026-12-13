from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from .registry import get_computation

logger = logging.getLogger(__name__)


def dispatch_task(task_id: str) -> None:
    """Load a user Task, execute its registered computation, and persist its outcome."""

    from jobs.models import Task

    try:
        with transaction.atomic():
            task = Task.objects.select_for_update().get(id=task_id)
            if task.status != Task.Status.QUEUED:
                return
            task.status = Task.Status.RUNNING
            task.started_at = timezone.now()
            task.save(update_fields=("status", "started_at"))
    except Task.DoesNotExist:
        logger.error("Cannot dispatch missing Task %s", task_id)
        return

    computation = get_computation(task.task_type)
    try:
        if computation is None:
            raise ValueError(f"Unknown task type: {task.task_type}")
        result = computation.run(task.parameters)
    except Exception as exc:  # computation failures become user-visible Task failures
        logger.exception("Task %s failed", task_id)
        Task.objects.filter(id=task_id, status=Task.Status.RUNNING).update(
            status=Task.Status.FAILED,
            error=str(exc)[:4000],
            finished_at=timezone.now(),
        )
        return

    Task.objects.filter(id=task_id, status=Task.Status.RUNNING).update(
        status=Task.Status.COMPLETED,
        result=result,
        finished_at=timezone.now(),
    )
