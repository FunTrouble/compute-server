"""Minimal computation used to verify the Procrastinate worker."""

import logging

from procrastinate.contrib.django import app


logger = logging.getLogger(__name__)


@app.task(queue="default", retry=False)
def square(value: int) -> dict[str, int]:
    """Return the square of an integer and log the result in the worker."""

    result = value * value
    logger.info("test_square completed: value=%s square=%s", value, result)
    return {"value": value, "square": result}
