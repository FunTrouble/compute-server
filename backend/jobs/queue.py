from __future__ import annotations

import json
import threading
import time
from typing import Any, LiteralString

import psycopg.rows
from django.conf import settings
from procrastinate import jobs as procrastinate_jobs
from procrastinate import sql as procrastinate_sql
from procrastinate.contrib.django.django_connector import (
    DjangoConnector,
    wrap_exceptions,
)
from procrastinate.manager import JobManager
from procrastinate.psycopg_connector import wrap_exceptions as async_wrap_exceptions

from computations.tasks import process_task


_reservation_times: dict[str, float] = {}
_reservation_lock = threading.Lock()


def remember_reservation(task_id: str) -> None:
    with _reservation_lock:
        _reservation_times[task_id] = time.monotonic()


def consume_reservation(task_id: str) -> float | None:
    with _reservation_lock:
        return _reservation_times.pop(task_id, None)


SCHEDULER_LOCK_QUERY = """
SELECT id
  FROM jobs_taskadmissionlock
 WHERE id = 1
 FOR UPDATE
"""

PROCESS_TASK_EXISTS_QUERY = """
SELECT EXISTS(
    SELECT 1
      FROM procrastinate_jobs
     WHERE status = 'todo'
       AND task_name = 'computations.tasks.process_task'
       AND (queue_name = ANY(%(queues)s::varchar[]) OR %(queues)s::varchar[] IS NULL)
       AND (scheduled_at IS NULL OR scheduled_at <= now())
) AS has_process_task
"""

PRIORITY_FETCH_QUERY = """
WITH available AS MATERIALIZED (
    SELECT t.id AS task_id,
           t.created_at,
           t.time_limit_seconds,
           t.overtake_count,
           j.id AS job_id
      FROM jobs_task t
      JOIN procrastinate_jobs j
        ON j.id = t.queue_job_id
       AND j.args ->> 'task_id' = t.id::text
     WHERE t.status = 'queued'
       AND j.status = 'todo'
       AND j.task_name = 'computations.tasks.process_task'
       AND (j.queue_name = ANY(%(queues)s::varchar[]) OR %(queues)s::varchar[] IS NULL)
       AND (j.scheduled_at IS NULL OR j.scheduled_at <= now())
), protected AS MATERIALIZED (
    SELECT EXISTS(
        SELECT 1 FROM available WHERE overtake_count >= %(max_overtakes)s
    ) AS has_protected
), candidate AS MATERIALIZED (
    SELECT available.*
      FROM available
      CROSS JOIN protected
     ORDER BY
       CASE
         WHEN protected.has_protected
           THEN CASE WHEN available.overtake_count >= %(max_overtakes)s THEN 0 ELSE 1 END
         ELSE 0
       END,
       CASE WHEN NOT protected.has_protected
            THEN CASE WHEN available.time_limit_seconds IS NULL THEN 1 ELSE 0 END
            ELSE 0 END,
       CASE WHEN NOT protected.has_protected THEN available.time_limit_seconds END ASC,
       available.created_at ASC,
       available.task_id ASC
     LIMIT 1
), bypassed AS (
    UPDATE jobs_task older
       SET overtake_count = older.overtake_count + 1
      FROM candidate selected
     WHERE older.status = 'queued'
       AND (older.created_at < selected.created_at OR
            (older.created_at = selected.created_at AND older.id < selected.task_id))
       AND EXISTS (
           SELECT 1
             FROM procrastinate_jobs older_job
            WHERE older_job.id = older.queue_job_id
              AND older_job.args ->> 'task_id' = older.id::text
              AND older_job.status = 'todo'
              AND older_job.task_name = 'computations.tasks.process_task'
              AND (older_job.queue_name = ANY(%(queues)s::varchar[]) OR %(queues)s::varchar[] IS NULL)
              AND (older_job.scheduled_at IS NULL OR older_job.scheduled_at <= now())
       )
       AND older.overtake_count < %(max_overtakes)s
    RETURNING older.id
), marked_task AS (
    UPDATE jobs_task task
       SET status = 'running', started_at = clock_timestamp()
      FROM candidate selected
     WHERE task.id = selected.task_id
       AND task.status = 'queued'
    RETURNING task.id
), marked_job AS (
    UPDATE procrastinate_jobs job
       SET status = 'doing', worker_id = %(worker_id)s
      FROM candidate selected
     WHERE job.id = selected.job_id
       AND job.status = 'todo'
    RETURNING job.id, job.status, job.task_name, job.priority, job.lock,
              job.lock_mode, job.queueing_lock, job.args, job.scheduled_at,
              job.queue_name, job.attempts, job.worker_id
)
SELECT id, status, task_name, priority, lock, lock_mode, queueing_lock, args,
       scheduled_at, queue_name, attempts, worker_id
  FROM marked_job
UNION ALL
SELECT NULL::bigint, NULL::procrastinate_job_status, NULL::varchar,
       NULL::integer, NULL::varchar, NULL::procrastinate_lock_mode,
       NULL::varchar, NULL::jsonb, NULL::timestamptz, NULL::varchar,
       NULL::integer, NULL::bigint
 WHERE NOT EXISTS (SELECT 1 FROM marked_job)
"""

INFRASTRUCTURE_FETCH_QUERY = """
SELECT id, status, task_name, priority, lock, lock_mode, queueing_lock, args,
       scheduled_at, queue_name, attempts, worker_id
  FROM procrastinate_fetch_job_v2(%(queues)s::varchar[], %(worker_id)s)
"""


class PriorityJobManager(JobManager):
    """Procrastinate manager with an atomic Task-aware reservation query."""

    async def fetch_job(self, queues, worker_id: int):
        """Reserve one job while preventing process_task from bypassing this scheduler.

        ``PsycopgConnector.execute_query_*`` acquires a pool connection per
        call.  The worker path therefore uses its cursor context directly so
        the explicit lock command, queue read, counter updates and reservation
        all share one connection and one READ COMMITTED transaction.
        """

        get_cursor = getattr(self.connector, "_get_cursor", None)
        if get_cursor is None:
            raise RuntimeError("Priority scheduler requires the Psycopg connector.")

        queue_names = list(queues) if queues is not None else None
        arguments = {
            "queues": queue_names,
            "worker_id": worker_id,
            "max_overtakes": settings.MAX_OVERTAKES,
        }
        if hasattr(self.connector, "_wrap_json"):
            arguments = self.connector._wrap_json(arguments)

        async with async_wrap_exceptions():
            async with get_cursor() as cursor:
                await cursor.execute(SCHEDULER_LOCK_QUERY)
                if await cursor.fetchone() is None:
                    raise RuntimeError("Task scheduler lock row is missing.")

                await cursor.execute(PRIORITY_FETCH_QUERY, arguments)
                row = await cursor.fetchone()
                if row is not None and row["id"] is not None:
                    self._remember_task_reservation(row)
                    return procrastinate_jobs.Job.from_row(row)

                await cursor.execute(PROCESS_TASK_EXISTS_QUERY, arguments)
                has_process_task = (await cursor.fetchone())["has_process_task"]
                if has_process_task:
                    # A process_task exists but was not a valid schedulable
                    # Task pair. Never let the library fetch bypass policy.
                    return None

                # Only infrastructure jobs use the native Procrastinate SQL
                # function, while the scheduler lock prevents a concurrent
                # create_task from inserting process_task before this call.
                await cursor.execute(INFRASTRUCTURE_FETCH_QUERY, arguments)
                row = await cursor.fetchone()
                if row is None or row["id"] is None:
                    return None
                return procrastinate_jobs.Job.from_row(row)

    @staticmethod
    def _remember_task_reservation(row) -> None:
        try:
            task_kwargs = row["args"]
            if isinstance(task_kwargs, str):
                task_kwargs = json.loads(task_kwargs)
            task_id = task_kwargs.get("task_id")
            if task_id:
                remember_reservation(str(task_id))
        except (TypeError, ValueError):
            pass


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
