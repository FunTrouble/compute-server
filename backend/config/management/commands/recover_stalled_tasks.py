from __future__ import annotations

import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from procrastinate import jobs as procrastinate_jobs

from jobs.queue import AtomicDjangoConnector
from jobs.services import TaskCreationError, reconcile_interrupted_task


class Command(BaseCommand):
    help = (
        "Mark tasks belonging to one explicitly confirmed dead worker, or "
        "explicitly named lost jobs, as interrupted without retrying them."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--seconds-since-heartbeat",
            type=float,
            default=settings.PROCRASTINATE_STALLED_WORKER_TIMEOUT,
            help="Heartbeat age required in worker-id mode.",
        )
        parser.add_argument(
            "--confirm-worker-failure",
            action="store_true",
            help="Required explicit confirmation that the selected worker/job is lost.",
        )
        parser.add_argument(
            "--worker-id",
            type=int,
            help="Recover only jobs owned by this confirmed worker ID.",
        )
        parser.add_argument(
            "--job-id",
            type=int,
            action="append",
            dest="job_ids",
            help="Recover only this explicitly named queue job; may be repeated.",
        )

    def _select_jobs(self, *, worker_id, job_ids, seconds):
        if worker_id is not None:
            query = """
                SELECT job.id, status, task_name, priority, lock, lock_mode,
                       queueing_lock, args, scheduled_at, queue_name, attempts,
                       job.worker_id
                  FROM procrastinate_jobs job
                  LEFT JOIN procrastinate_workers worker
                    ON worker.id = job.worker_id
                 WHERE job.status = 'doing'
                   AND job.task_name = 'computations.tasks.process_task'
                   AND job.worker_id = %(worker_id)s
                   AND (worker.id IS NULL OR worker.last_heartbeat <
                        NOW() - (%(seconds)s || ' SECOND')::INTERVAL)
            """
            arguments = {"worker_id": worker_id, "seconds": seconds}
        else:
            query = """
                SELECT id, status, task_name, priority, lock, lock_mode,
                       queueing_lock, args, scheduled_at, queue_name, attempts,
                       worker_id
                  FROM procrastinate_jobs
                 WHERE status = 'doing'
                   AND task_name = 'computations.tasks.process_task'
                   AND id = ANY(%(job_ids)s::bigint[])
            """
            arguments = {"job_ids": job_ids}
        return AtomicDjangoConnector().execute_query_all_with_connection(
            connection.connection, query=query, **arguments
        )

    def handle(self, *args, **options):
        if not options["confirm_worker_failure"]:
            raise CommandError(
                "Refusing to recover without explicit confirmation. "
                "Pass --confirm-worker-failure."
            )
        worker_id = options.get("worker_id")
        job_ids = options.get("job_ids") or []
        if (worker_id is None) == (not job_ids):
            raise CommandError("Specify exactly one of --worker-id or --job-id.")
        if options["seconds_since_heartbeat"] <= 0:
            raise CommandError("--seconds-since-heartbeat must be positive.")

        connection.ensure_connection()
        if connection.connection is None:  # pragma: no cover
            raise CommandError("Database connection is unavailable.")
        rows = self._select_jobs(
            worker_id=worker_id,
            job_ids=job_ids,
            seconds=options["seconds_since_heartbeat"],
        )
        stalled_jobs = [procrastinate_jobs.Job.from_row(row) for row in rows]
        interrupted = 0
        skipped = 0
        for job in stalled_jobs:
            task_kwargs = job.task_kwargs
            if isinstance(task_kwargs, str):
                task_kwargs = json.loads(task_kwargs)
            task_id = task_kwargs.get("task_id")
            if not task_id or job.id is None:
                skipped += 1
                continue
            try:
                if reconcile_interrupted_task(
                    task_id=task_id,
                    job_id=job.id,
                    expected_worker_id=(
                        worker_id if worker_id is not None else job.worker_id
                    ),
                    stalled_seconds=options["seconds_since_heartbeat"],
                    error="Worker failure confirmed; computation interrupted.",
                ):
                    interrupted += 1
                else:
                    skipped += 1
            except TaskCreationError as exc:
                raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Interrupted {interrupted} task(s); skipped {skipped} stalled job(s)."
            )
        )
