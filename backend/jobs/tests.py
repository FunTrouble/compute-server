from __future__ import annotations

import json
from unittest.mock import patch

import psycopg
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from computations.dispatcher import dispatch_task

from .models import Task
from .services import TaskCreationError, create_task


User = get_user_model()


class TaskApiTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="owner", password="password-123")
        self.other = User.objects.create_user(username="other", password="password-123")
        self.client = Client()

    def login_owner(self):
        self.client.force_login(self.owner)

    def post_task(self, payload):
        return self.client.post(
            reverse("task-collection"),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_unauthenticated_api_is_not_available(self):
        self.assertEqual(self.client.get(reverse("task-collection")).status_code, 401)
        response = self.post_task({"task_type": "square", "parameters": {"value": 2}})
        self.assertEqual(response.status_code, 401)

    def test_post_returns_uuid_and_get_returns_owned_task(self):
        self.login_owner()
        response = self.post_task({"task_type": "square", "parameters": {"value": 12}})

        self.assertEqual(response.status_code, 201)
        task_id = response.json()["id"]
        task = Task.objects.get(id=task_id)
        self.assertEqual(task.owner, self.owner)
        self.assertEqual(response.json()["status"], Task.Status.QUEUED)

        detail = self.client.get(reverse("task-detail", kwargs={"task_id": task.id}))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["parameters"], {"value": 12})
        listing = self.client.get(reverse("task-collection"))
        self.assertEqual([item["id"] for item in listing.json()["tasks"]], [str(task.id)])

    def test_invalid_type_and_parameters_are_rejected(self):
        self.login_owner()
        cases = [
            ({"task_type": "unknown", "parameters": {"value": 2}}, "Unknown task_type."),
            ({"task_type": "square", "parameters": {"value": "2"}}, "integer"),
            ({"task_type": "square", "parameters": {}}, "only the integer"),
        ]
        for payload, expected_error in cases:
            response = self.post_task(payload)
            self.assertEqual(response.status_code, 400)
            self.assertIn(expected_error, response.json()["error"])
        self.assertEqual(Task.objects.count(), 0)

    def test_csrf_is_required_for_authenticated_post(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        response = client.post(
            reverse("task-collection"),
            data=json.dumps({"task_type": "square", "parameters": {"value": 2}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    def test_other_owner_cannot_list_or_read_task(self):
        self.login_owner()
        created = self.post_task({"task_type": "square", "parameters": {"value": 3}})
        task_id = created.json()["id"]

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("task-collection")).json()["tasks"], [])
        self.assertEqual(
            self.client.get(reverse("task-detail", kwargs={"task_id": task_id})).status_code,
            404,
        )

    def test_worker_persists_result(self):
        self.login_owner()
        task_id = self.post_task(
            {"task_type": "square", "parameters": {"value": 7}}
        ).json()["id"]

        dispatch_task(task_id)
        task = Task.objects.get(id=task_id)
        self.assertEqual(task.status, Task.Status.COMPLETED)
        self.assertEqual(task.result, {"value": 7, "square": 49})
        self.assertIsNotNone(task.started_at)
        self.assertIsNotNone(task.finished_at)


class TaskDispatchTests(TestCase):
    def test_bad_parameters_are_saved_as_failed_task(self):
        owner = User.objects.create_user(username="worker-owner", password="password-123")
        task = Task.objects.create(
            owner=owner,
            task_type="square",
            module_version="1.0",
            parameters={"value": "not-an-integer"},
        )

        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.FAILED)
        self.assertIn("integer", task.error)
        self.assertIsNone(task.result)

    def test_unknown_type_is_saved_as_failed_task(self):
        owner = User.objects.create_user(username="unknown-owner", password="password-123")
        task = Task.objects.create(
            owner=owner,
            task_type="not-registered",
            module_version="unknown",
            parameters={},
        )

        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.FAILED)
        self.assertIn("Unknown task type", task.error)


class AtomicTaskCreationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(username="atomic-owner", password="password-123")

    def queue_job_ids_for(self, task_id):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM procrastinate_jobs WHERE args ->> 'task_id' = %s",
                [str(task_id)],
            )
            return [row[0] for row in cursor.fetchall()]

    def test_successful_commit_saves_task_and_job(self):
        task = create_task(owner=self.owner, task_type="square", parameters={"value": 5})
        self.assertTrue(Task.objects.filter(id=task.id).exists())
        self.assertEqual(self.queue_job_ids_for(task.id), [task.queue_job_id])
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT args FROM procrastinate_jobs WHERE id = %s",
                [task.queue_job_id],
            )
            self.assertEqual(json.loads(cursor.fetchone()[0]), {"task_id": str(task.id)})

    def test_outer_rollback_removes_task_and_job(self):
        task_id = None
        with self.assertRaisesRegex(RuntimeError, "force rollback"):
            with transaction.atomic():
                task = create_task(
                    owner=self.owner, task_type="square", parameters={"value": 6}
                )
                task_id = task.id
                raise RuntimeError("force rollback")

        self.assertFalse(Task.objects.filter(id=task_id).exists())
        self.assertEqual(self.queue_job_ids_for(task_id), [])

    def test_enqueue_failure_does_not_leave_task(self):
        with patch("jobs.services.defer_process_task", side_effect=RuntimeError("db down")):
            with self.assertRaises(TaskCreationError):
                create_task(owner=self.owner, task_type="square", parameters={"value": 8})

        self.assertEqual(Task.objects.count(), 0)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM procrastinate_jobs WHERE task_name = %s",
                ["computations.tasks.process_task"],
            )
            self.assertEqual(cursor.fetchone()[0], 0)

    def test_uncommitted_task_and_job_are_invisible_to_worker_connection(self):
        database_params = connection.get_connection_params()
        with psycopg.connect(**database_params) as worker_connection:
            worker_connection.autocommit = True
            with transaction.atomic():
                task = create_task(
                    owner=self.owner, task_type="square", parameters={"value": 9}
                )
                with worker_connection.cursor() as cursor:
                    cursor.execute("SELECT count(*) FROM jobs_task WHERE id = %s", [task.id])
                    self.assertEqual(cursor.fetchone()[0], 0)
                    cursor.execute(
                        "SELECT count(*) FROM procrastinate_jobs WHERE id = %s",
                        [task.queue_job_id],
                    )
                    self.assertEqual(cursor.fetchone()[0], 0)

            with worker_connection.cursor() as cursor:
                cursor.execute("SELECT count(*) FROM jobs_task WHERE id = %s", [task.id])
                self.assertEqual(cursor.fetchone()[0], 1)
                cursor.execute(
                    "SELECT count(*) FROM procrastinate_jobs WHERE id = %s",
                    [task.queue_job_id],
                )
                self.assertEqual(cursor.fetchone()[0], 1)
