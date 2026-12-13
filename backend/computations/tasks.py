"""Procrastinate jobs for infrastructure and user computations."""

import logging

from procrastinate.contrib.django import app

from .dispatcher import dispatch_task


logger = logging.getLogger(__name__)


@app.task(queue="default", retry=False)
def square(value: int) -> dict[str, int]:
    """Return the square of an integer and log the result in the worker."""

    result = value * value
    logger.info("test_square completed: value=%s square=%s", value, result)
    return {"value": value, "square": result}


@app.task(queue="default", retry=False, pass_context=True)
def process_task(context, task_id: str) -> None:
    """Execute a user Task; the queue payload contains only its UUID."""

    dispatch_task(task_id, queue_job_id=context.job.id)
