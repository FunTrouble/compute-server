from __future__ import annotations

import logging

from .registry import ComputationReporter, get_computation

logger = logging.getLogger(__name__)


def dispatch_task(task_id: str) -> None:
    """Claim, execute and persist one user Task without automatic retries."""

    from jobs.services import claim_task_for_execution, complete_task, fail_task

    task = claim_task_for_execution(task_id)
    if task is None:
        return

    computation = get_computation(task.task_type)
    reporter: ComputationReporter = DatabaseComputationReporter(str(task.id))
    try:
        if computation is None:
            raise ValueError(f"Unknown task type: {task.task_type}")
        result = computation.run(task.parameters, reporter)
    except Exception as exc:  # computation failures become user-visible Task failures
        logger.exception("Task %s failed", task_id)
        fail_task(task_id, str(exc))
        return

    # A recovery command may have marked this execution interrupted. The
    # conditional update makes a late result harmless and preserves history.
    complete_task(task_id, result)


class DatabaseComputationReporter:
    """Persist computation events through the jobs module's single interface."""

    def __init__(self, task_id: str):
        self.task_id = task_id

    def report(self, *, progress: int | None = None, message: str | None = None) -> bool:
        from jobs.services import report_task_event

        return report_task_event(
            task_id=self.task_id,
            progress=progress,
            message=message,
        )
