from __future__ import annotations

import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from procrastinate import jobs as procrastinate_jobs
from procrastinate import sql as procrastinate_sql

from jobs.services import TaskCreationError, reconcile_interrupted_task
from jobs.queue import AtomicDjangoConnector


class Command(BaseCommand):
    help = (
        "Mark tasks belonging to a confirmed dead Procrastinate worker as "
        "interrupted without retrying them."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--seconds-since-heartbeat",
            type=float,
            default=settings.PROCRASTINATE_STALLED_WORKER_TIMEOUT,
            help="Heartbeat age used by Procrastinate to identify stalled jobs.",
        )
        parser.add_argument(
            "--confirm-worker-failure",
            action="store_true",
            help="Required explicit confirmation that the worker process is dead.",
        )

    def handle(self, *args, **options):
        if not options["confirm_worker_failure"]:
            raise CommandError(
                "Refusing to recover on heartbeat absence alone. "
                "Pass --confirm-worker-failure after confirming the worker failure."
            )

        connection.ensure_connection()
        raw_connection = connection.connection
        if raw_connection is None:  # pragma: no cover
            raise CommandError("Database connection is unavailable.")
        rows = AtomicDjangoConnector().execute_query_all_with_connection(
            raw_connection,
            query=procrastinate_sql.queries["select_stalled_jobs_by_heartbeat"],
            queue=None,
            task_name="computations.tasks.process_task",
            seconds_since_heartbeat=options["seconds_since_heartbeat"],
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
