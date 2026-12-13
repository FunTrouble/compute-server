from __future__ import annotations

from typing import Any, LiteralString

import psycopg.rows
from procrastinate import jobs as procrastinate_jobs
from procrastinate import sql as procrastinate_sql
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

    @wrap_exceptions()
    def execute_query_one_with_connection(
        self,
        external_connection: Any,
        query: LiteralString,
        **arguments: Any,
    ) -> dict[str, Any]:
        with external_connection.cursor(row_factory=psycopg.rows.dict_row) as cursor:
            cursor.execute(query, self._wrap_json(arguments))
            return cursor.fetchone()

    @wrap_exceptions()
    def execute_query_with_connection(
        self,
        external_connection: Any,
        query: LiteralString,
        **arguments: Any,
    ) -> None:
        with external_connection.cursor() as cursor:
            cursor.execute(query, self._wrap_json(arguments))


def defer_process_task(*, task_id: str, connection: Any) -> int:
    """Insert a process job using the caller's transaction and return its ID."""

    deferrer = process_task.configure()
    job = deferrer.make_new_job(task_id=task_id)
    manager = JobManager(connector=AtomicDjangoConnector())
    created_job = manager.defer_job(job=job, connection=connection)
    assert created_job.id is not None
    return created_job.id


def cancel_process_task(*, job_id: int | None, connection: Any) -> bool:
    """Cancel only a todo process job through Procrastinate's supported API."""

    if job_id is None:
        return False
    manager = JobManager(connector=AtomicDjangoConnector())
    return manager.cancel_job_by_id(
        job_id=job_id,
        abort=False,
        delete_job=False,
        connection=connection,
    )


def finish_process_task(*, job_id: int, connection: Any) -> None:
    """Finish a lost doing job as failed without retrying it."""

    connector = AtomicDjangoConnector()
    connector.execute_query_one_with_connection(
        connection,
        query=procrastinate_sql.queries["finish_job"],
        job_id=job_id,
        status=procrastinate_jobs.Status.FAILED.value,
        delete_job=False,
    )
