from __future__ import annotations

from typing import Any, LiteralString

import psycopg.rows
from procrastinate.contrib.django.django_connector import (
    DjangoConnector,
    wrap_exceptions,
)
from procrastinate.manager import JobManager

from computations.tasks import process_task


class AtomicDjangoConnector(DjangoConnector):
    """Django connector variant that supports Procrastinate's documented external connection.

    Procrastinate's stock DjangoConnector deliberately rejects external connections,
    although JobDeferrer supports them for connectors that implement the method. This
    small adapter retains Django's JSON/error handling and executes the queue INSERT
    on the caller's psycopg connection.
    """

    @wrap_exceptions()
    def execute_query_all_with_connection(
        self,
        external_connection: Any,
        query: LiteralString,
        **arguments: Any,
    ) -> list[dict[str, Any]]:
        with external_connection.cursor(row_factory=psycopg.rows.dict_row) as cursor:
            cursor.execute(query, self._wrap_json(arguments))
            return cursor.fetchall()


def defer_process_task(*, task_id: str, connection: Any) -> int:
    """Insert a process job using the caller's transaction and return its ID."""

    deferrer = process_task.configure()
    job = deferrer.make_new_job(task_id=task_id)
    manager = JobManager(connector=AtomicDjangoConnector())
    created_job = manager.defer_job(job=job, connection=connection)
    assert created_job.id is not None
    return created_job.id
