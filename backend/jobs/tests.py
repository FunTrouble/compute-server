from __future__ import annotations

import json
import asyncio
import threading
import time
from unittest.mock import AsyncMock, patch

import psycopg
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from computations.dispatcher import dispatch_task

from .models import InvalidTaskTransition, Task, TaskFrame, TaskMessage
from .services import (
    TaskCancellationError,
    TaskCreationError,
    cancel_queued_task,
    complete_task,
    create_task,
    interrupt_task,
    report_task_event,
    resume_task,
)


User = get_user_model()


class _CaptureReporter:
    def __init__(self):
        self.events = []

    def report(self, **kwargs):
        self.events.append(kwargs)
        return True


class DemonstrationComputationTests(TestCase):
    def test_factorial_preserves_exact_large_integer_and_supports_resume(self):
        from computations.registry import get_computation

        computation = get_computation("factorial")
        reporter = _CaptureReporter()
        result = computation.run(
            {"n": 25, "step_duration_ms": 0}, reporter, None
        )
        self.assertEqual(result["factorial"], "15511210043330985984000000")
        self.assertIsInstance(result["factorial"], str)
        checkpoint = reporter.events[9]["checkpoint"]
        resumed = computation.run(
            {"n": 25, "step_duration_ms": 0}, _CaptureReporter(), checkpoint
        )
        self.assertEqual(resumed, result)
        self.assertEqual(reporter.events[-1]["frame"]["value"], result["factorial"])

    def test_prime_checker_handles_boundaries_and_early_divisor(self):
        from computations.registry import get_computation

        computation = get_computation("prime_check")
        for number, expected, divisor in (
            (0, False, None),
            (1, False, None),
            (2, True, None),
            (3, True, None),
            (9, False, 3),
            (13, True, None),
        ):
            result = computation.run(
                {"number": number, "step_duration_ms": 0}, _CaptureReporter(), None
            )
            self.assertEqual(result, {"number": number, "is_prime": expected, "divisor": divisor})

    def test_sierpinski_checkpoint_is_compact_and_resumable(self):
        from computations.registry import get_computation

        computation = get_computation("sierpinski")
        reporter = _CaptureReporter()
        result = computation.run({"depth": 4, "step_duration_ms": 0}, reporter, None)
        self.assertEqual(result, {"depth": 4, "levels": 5, "triangle_count": 81})
        self.assertEqual(reporter.events[-1]["frame"], {"version": "sierpinski-v1", "depth": 4, "level": 4})
        self.assertLess(len(json.dumps(reporter.events[-1]["frame"])), 100)
        self.assertEqual(
            computation.run(
                {"depth": 4, "step_duration_ms": 0},
                _CaptureReporter(),
                reporter.events[1]["checkpoint"],
            ),
            result,
        )

    def test_new_computations_reject_invalid_parameters(self):
        from computations.registry import get_computation

        invalid = {
            "factorial": {"n": -1, "step_duration_ms": 0},
            "prime_check": {"number": -1, "step_duration_ms": 0},
            "sierpinski": {"depth": 21, "step_duration_ms": 0},
        }
        for task_type, parameters in invalid.items():
            with self.subTest(task_type=task_type):
                with self.assertRaises(ValueError):
                    get_computation(task_type).validate(parameters)

    def test_sierpinski_accepts_depth_twenty(self):
        from computations.registry import get_computation

        computation = get_computation("sierpinski")
        computation.validate({"depth": 20, "step_duration_ms": 0})
        result = computation.run({"depth": 20, "step_duration_ms": 0}, _CaptureReporter(), None)
        self.assertEqual(result["triangle_count"], 3**20)


class TaskFrameTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(username="frame-owner", password="password-123")

    def test_frames_are_kept_after_completion_and_interval_is_applied(self):
        task = create_task(
            owner=self.owner,
            task_type="factorial",
            parameters={"n": 5, "step_duration_ms": 0},
            frame_interval=2,
        )
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.COMPLETED)
        self.assertEqual(list(task.frames.values_list("step", flat=True)), [2, 4, 5])
        self.assertEqual(task.partial_result["current"], "120")
        self.assertEqual(task.checkpoint["step"], 5)

    def test_sierpinski_frames_include_both_slider_endpoints_and_api_order(self):
        cases = ((4, 1, [0, 1, 2, 3, 4]), (5, 2, [0, 2, 4, 5]))
        self.client.force_login(self.owner)
        for depth, interval, expected_steps in cases:
            with self.subTest(depth=depth, interval=interval):
                task = create_task(
                    owner=self.owner,
                    task_type="sierpinski",
                    parameters={"depth": depth, "step_duration_ms": 0},
                    frame_interval=interval,
                )
                dispatch_task(str(task.id))
                task.refresh_from_db()
                steps = list(task.frames.values_list("step", flat=True))
                self.assertEqual(steps, expected_steps)
                response = self.client.get(
                    reverse("task-frames", kwargs={"task_id": task.id})
                )
                self.assertEqual(response.status_code, 200)
                payload = response.json()
                self.assertEqual(payload["count"], len(expected_steps))
                self.assertEqual(
                    [frame["step"] for frame in payload["frames"]], expected_steps
                )
                self.assertEqual(
                    [frame["data"]["level"] for frame in payload["frames"]],
                    expected_steps,
                )

    def test_timeout_keeps_child_frame_and_resume_completes_factorial(self):
        task = create_task(
            owner=self.owner,
            task_type="factorial",
            parameters={"n": 10, "step_duration_ms": 300},
            time_limit_seconds=2,
        )
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.TIMED_OUT)
        self.assertIsNotNone(task.checkpoint)
        self.assertGreater(task.frames.count(), 0)
        resumed = resume_task(parent=task, owner=self.owner, time_limit_seconds=None)
        dispatch_task(str(resumed.id))
        resumed.refresh_from_db()
        self.assertEqual(resumed.status, Task.Status.COMPLETED)
        self.assertEqual(resumed.result["factorial"], str(_factorial_for_test(10)))

    @override_settings(MAX_TASK_FRAMES=1)
    def test_frame_count_limit_is_enforced(self):
        task = create_task(
            owner=self.owner,
            task_type="factorial",
            parameters={"n": 2, "step_duration_ms": 0},
        )
        from jobs.services import claim_task_for_execution

        claim_task_for_execution(str(task.id))
        self.assertTrue(report_task_event(task_id=str(task.id), frame={"step": 0}, frame_step=0))
        with self.assertRaises(ValueError):
            report_task_event(task_id=str(task.id), frame={"step": 1}, frame_step=1)

    @override_settings(MAX_TASK_FRAMES=2)
    def test_frame_limit_does_not_fail_math_and_final_frame_is_reserved(self):
        task = create_task(
            owner=self.owner,
            task_type="factorial",
            parameters={"n": 5, "step_duration_ms": 0},
            frame_interval=2,
        )
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.COMPLETED)
        self.assertEqual(task.result["factorial"], "120")
        self.assertEqual(task.frames.count(), 2)
        self.assertEqual(task.frames.order_by("step").last().step, 5)

    @override_settings(MAX_TASK_FRAME_BYTES=20)
    def test_frame_size_limit_is_enforced(self):
        task = create_task(
            owner=self.owner,
            task_type="square",
            parameters={"value": 2},
        )
        from jobs.services import claim_task_for_execution

        claim_task_for_execution(str(task.id))
        with self.assertRaises(ValueError):
            report_task_event(
                task_id=str(task.id), frame={"step": 1, "text": "too large"}, frame_step=1
            )


def _factorial_for_test(value):
    result = 1
    for current in range(2, value + 1):
        result *= current
    return result


class TaskFrameApiTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="frame-api-owner", password="password-123")
        self.other = User.objects.create_user(username="frame-api-other", password="password-123")

    def test_frame_list_and_detail_are_owner_protected(self):
        task = Task.objects.create(
            owner=self.owner,
            task_type="sierpinski",
            module_version="1.0",
            parameters={"depth": 2, "step_duration_ms": 0},
            status=Task.Status.COMPLETED,
        )
        frame = TaskFrame.objects.create(task=task, step=1, data={"level": 1})
        self.client.force_login(self.owner)
        response = self.client.get(reverse("task-frames", kwargs={"task_id": task.id}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["frames"][0]["data"], {"level": 1})
        detail = self.client.get(
            reverse("task-frame-detail", kwargs={"task_id": task.id, "frame_id": frame.id})
        )
        self.assertEqual(detail.status_code, 200)
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(reverse("task-frames", kwargs={"task_id": task.id})).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("task-frame-detail", kwargs={"task_id": task.id, "frame_id": frame.id})
            ).status_code,
            404,
        )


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
        self.assertIsNotNone(task.execution_claimed_at)
        self.assertIsNotNone(task.finished_at)

    def test_progress_and_messages_are_exposed_and_private(self):
        self.login_owner()
        task_id = self.post_task(
            {
                "task_type": "progress_test",
                "parameters": {
                    "steps": 2,
                    "step_duration_ms": 0,
                    "fail_at": None,
                },
            }
        ).json()["id"]
        dispatch_task(task_id)

        detail = self.client.get(reverse("task-detail", kwargs={"task_id": task_id}))
        self.assertEqual(detail.json()["progress"], 100)
        messages = self.client.get(
            reverse("task-messages", kwargs={"task_id": task_id})
        )
        self.assertEqual(messages.status_code, 200)
        self.assertEqual(len(messages.json()["messages"]), 2)

        self.client.force_login(self.other)
        self.assertEqual(
            self.client.get(
                reverse("task-messages", kwargs={"task_id": task_id})
            ).status_code,
            404,
        )

    def test_failed_computation_preserves_prior_messages(self):
        self.login_owner()
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 3, "step_duration_ms": 0, "fail_at": 2},
        )
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.FAILED)
        self.assertEqual(task.progress, 67)
        self.assertEqual(task.messages.count(), 2)

    def test_terminal_task_rejects_late_updates_and_repeat_execution(self):
        self.login_owner()
        task = create_task(
            owner=self.owner,
            task_type="square",
            parameters={"value": 4},
        )
        dispatch_task(str(task.id))
        self.assertFalse(report_task_event(task_id=str(task.id), progress=50, message="late"))
        self.assertFalse(complete_task(str(task.id), {"square": 999}))
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.COMPLETED)
        self.assertEqual(task.result, {"value": 4, "square": 16})
        self.assertEqual(TaskMessage.objects.filter(task=task).count(), 1)

    def test_cancel_queued_task_keeps_history_and_blocks_dispatch(self):
        self.login_owner()
        task_id = self.post_task(
            {"task_type": "square", "parameters": {"value": 8}}
        ).json()["id"]
        response = self.client.post(reverse("task-cancel", kwargs={"task_id": task_id}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], Task.Status.CANCELLED)
        dispatch_task(task_id)
        task = Task.objects.get(id=task_id)
        self.assertEqual(task.status, Task.Status.CANCELLED)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT status FROM procrastinate_jobs WHERE id = %s",
                [task.queue_job_id],
            )
            self.assertEqual(cursor.fetchone()[0], "cancelled")

        self.client.force_login(self.other)
        self.assertEqual(
            self.client.post(reverse("task-cancel", kwargs={"task_id": task_id})).status_code,
            404,
        )


class TaskDispatchTests(TestCase):
    def test_terminal_status_rejects_direct_late_transition(self):
        owner = User.objects.create_user(username="transition-owner", password="password-123")
        task = Task.objects.create(
            owner=owner,
            task_type="square",
            module_version="1.0",
            parameters={"value": 1},
            status=Task.Status.COMPLETED,
        )
        task.status = Task.Status.RUNNING
        with self.assertRaises(InvalidTaskTransition):
            task.save(update_fields=("status",))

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

    def test_running_task_cannot_be_dispatched_again(self):
        owner = User.objects.create_user(username="running-owner", password="password-123")
        task = create_task(owner=owner, task_type="square", parameters={"value": 11})
        from jobs.services import claim_task_for_execution

        self.assertIsNotNone(claim_task_for_execution(str(task.id)))
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.RUNNING)
        self.assertIsNone(task.result)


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


class ConcurrentAdmissionTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(username="concurrent-owner", password="password-123")
        self.other = User.objects.create_user(username="concurrent-other", password="password-123")

    def _concurrent_posts(self, users):
        barrier = threading.Barrier(len(users))
        responses = []
        response_lock = threading.Lock()

        def post(user):
            connections.close_all()
            client = Client()
            client.force_login(user)
            barrier.wait()
            response = client.post(
                reverse("task-collection"),
                data=json.dumps({"task_type": "square", "parameters": {"value": 1}}),
                content_type="application/json",
            )
            with response_lock:
                responses.append(response.status_code)
            connections.close_all()

        threads = [threading.Thread(target=post, args=(user,)) for user in users]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        return responses

    @override_settings(MAX_UNFINISHED_TASKS=20, MAX_UNFINISHED_TASKS_PER_USER=100)
    def test_global_limit_is_atomic_under_concurrent_posts(self):
        statuses = self._concurrent_posts([self.owner] * 25)
        self.assertEqual(statuses.count(201), 20)
        self.assertEqual(statuses.count(429), 5)
        self.assertEqual(
            Task.objects.filter(status__in=(Task.Status.QUEUED, Task.Status.RUNNING)).count(),
            20,
        )

    @override_settings(MAX_UNFINISHED_TASKS=20, MAX_UNFINISHED_TASKS_PER_USER=5)
    def test_per_user_limit_is_atomic_under_concurrent_posts(self):
        statuses = self._concurrent_posts([self.owner] * 8)
        self.assertEqual(statuses.count(201), 5)
        self.assertEqual(statuses.count(429), 3)

    @override_settings(MAX_UNFINISHED_TASKS=1, MAX_UNFINISHED_TASKS_PER_USER=1)
    def test_terminal_outcomes_release_admission_slots(self):
        task = create_task(
            owner=self.owner, task_type="square", parameters={"value": 1}
        )
        from jobs.services import claim_task_for_execution

        claim_task_for_execution(str(task.id))
        complete_task(str(task.id), {"value": 1, "square": 1})
        next_task = create_task(
            owner=self.owner, task_type="square", parameters={"value": 2}
        )
        from jobs.services import fail_task

        claim_task_for_execution(str(next_task.id))
        fail_task(str(next_task.id), "controlled failure")
        third_task = create_task(
            owner=self.owner, task_type="square", parameters={"value": 3}
        )
        cancel_queued_task(task_id=str(third_task.id), owner=self.owner)
        fourth_task = create_task(
            owner=self.owner, task_type="square", parameters={"value": 4}
        )
        claim_task_for_execution(str(fourth_task.id))
        interrupt_task(str(fourth_task.id), "controlled interruption")
        create_task(owner=self.owner, task_type="square", parameters={"value": 5})


class ConcurrentExecutionTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(username="execution-owner", password="password-123")

    def test_two_dispatchers_have_overlapping_execution_intervals(self):
        tasks = [
            create_task(
                owner=self.owner,
                task_type="progress_test",
                parameters={"steps": 3, "step_duration_ms": 150, "fail_at": None},
            )
            for _ in range(2)
        ]
        barrier = threading.Barrier(2)
        intervals = []

        def run(task):
            connections.close_all()
            barrier.wait()
            started = time.monotonic()
            dispatch_task(str(task.id))
            finished = time.monotonic()
            intervals.append((started, finished))
            connections.close_all()

        threads = [threading.Thread(target=run, args=(task,)) for task in tasks]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(Task.objects.filter(status=Task.Status.COMPLETED).count(), 2)
        self.assertLess(max(start for start, _ in intervals), min(end for _, end in intervals))

    def test_concurrent_cancel_and_claim_leave_one_consistent_terminal_state(self):
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 2, "step_duration_ms": 0, "fail_at": None},
        )
        barrier = threading.Barrier(2)
        outcomes = []

        def cancel():
            connections.close_all()
            barrier.wait()
            try:
                cancel_queued_task(task_id=str(task.id), owner=self.owner)
                outcomes.append("cancelled")
            except TaskCancellationError:
                outcomes.append("not-cancelled")
            connections.close_all()

        def run():
            connections.close_all()
            barrier.wait()
            dispatch_task(str(task.id))
            outcomes.append("dispatched")
            connections.close_all()

        threads = [threading.Thread(target=cancel), threading.Thread(target=run)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        task.refresh_from_db()
        self.assertIn(task.status, {Task.Status.CANCELLED, Task.Status.COMPLETED})
        self.assertNotEqual(task.status, Task.Status.QUEUED)


class ClaimConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(
            username="claim-concurrency-owner", password="password-123"
        )

    def test_same_running_task_and_queue_job_are_claimed_only_once(self):
        """Regression: two dispatchers must not both receive execution permission."""

        from django.utils import timezone

        from jobs.services import claim_task_for_execution

        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 1, "step_duration_ms": 0, "fail_at": None},
        )
        Task.objects.filter(id=task.id).update(
            status=Task.Status.RUNNING,
            started_at=timezone.now(),
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE procrastinate_jobs SET status = 'doing' WHERE id = %s",
                [task.queue_job_id],
            )

        barrier = threading.Barrier(2)
        results = []
        backend_pids = []
        results_lock = threading.Lock()

        def claim():
            connections.close_all()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend_pid = cursor.fetchone()[0]
                with results_lock:
                    backend_pids.append(backend_pid)
                barrier.wait()
                granted = claim_task_for_execution(
                    str(task.id), queue_job_id=task.queue_job_id
                )
                with results_lock:
                    results.append(granted is not None)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(set(backend_pids)), 2)
        self.assertEqual(sum(results), 1)
        task.refresh_from_db()
        self.assertIsNotNone(task.execution_claimed_at)


class RecoveryTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(username="recovery-owner", password="password-123")

    def test_confirmed_stalled_worker_is_interrupted_without_retry(self):
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 2, "step_duration_ms": 0, "fail_at": None},
        )
        from jobs.services import claim_task_for_execution

        claim_task_for_execution(str(task.id))
        task.refresh_from_db()
        claimed_at = task.execution_claimed_at
        self.assertIsNotNone(claimed_at)
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO procrastinate_workers (last_heartbeat) "
                "VALUES (NOW() - INTERVAL '120 seconds') RETURNING id"
            )
            worker_id = cursor.fetchone()[0]
            cursor.execute(
                "UPDATE procrastinate_jobs SET status = 'doing', worker_id = %s "
                "WHERE id = %s",
                [worker_id, task.queue_job_id],
            )

        call_command(
            "recover_stalled_tasks",
            "--confirm-worker-failure",
            "--worker-id",
            str(worker_id),
            "--seconds-since-heartbeat",
            "30",
        )
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.INTERRUPTED)
        self.assertEqual(task.execution_claimed_at, claimed_at)
        self.assertEqual(task.messages.count(), 0)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT status, attempts FROM procrastinate_jobs WHERE id = %s",
                [task.queue_job_id],
            )
            self.assertEqual(cursor.fetchone(), ("failed", 1))
        self.assertFalse(complete_task(str(task.id), {"late": True}))

    def test_explicit_job_id_does_not_race_with_live_worker(self):
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 2, "step_duration_ms": 0, "fail_at": None},
        )
        from jobs.services import claim_task_for_execution

        claim_task_for_execution(str(task.id))
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO procrastinate_workers (last_heartbeat) "
                "VALUES (NOW()) RETURNING id"
            )
            worker_id = cursor.fetchone()[0]
            cursor.execute(
                "UPDATE procrastinate_jobs SET status = 'doing', worker_id = %s "
                "WHERE id = %s",
                [worker_id, task.queue_job_id],
            )

        call_command(
            "recover_stalled_tasks",
            "--confirm-worker-failure",
            "--job-id",
            str(task.queue_job_id),
        )
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.RUNNING)


class Stage31ApiAndStateTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username="stage31-owner", password="password-123")
        self.other = User.objects.create_user(username="stage31-other", password="password-123")
        self.client.force_login(self.owner)

    def post_task(self, payload):
        return self.client.post(
            reverse("task-collection"),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_time_limit_is_optional_and_validated(self):
        response = self.post_task({"task_type": "square", "parameters": {"value": 2}})
        self.assertEqual(response.status_code, 201)
        task = Task.objects.get(id=response.json()["id"])
        self.assertIsNone(task.time_limit_seconds)
        self.assertIsNone(self.client.get(reverse("task-detail", kwargs={"task_id": task.id})).json()["time_limit_seconds"])
        for value in (0, -1, True, "1"):
            response = self.post_task(
                {
                    "task_type": "square",
                    "parameters": {"value": 3},
                    "time_limit_seconds": value,
                }
            )
            self.assertEqual(response.status_code, 400)

    @override_settings(MAX_UNFINISHED_TASKS=5, MAX_UNFINISHED_TASKS_PER_USER=1)
    def test_user_limit_response_identifies_personal_limit(self):
        self.assertEqual(
            self.post_task({"task_type": "square", "parameters": {"value": 1}}).status_code,
            201,
        )
        response = self.post_task({"task_type": "square", "parameters": {"value": 2}})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["code"], "user_limit")

    @override_settings(MAX_UNFINISHED_TASKS=1, MAX_UNFINISHED_TASKS_PER_USER=5)
    def test_global_limit_response_identifies_queue_limit(self):
        self.assertEqual(
            self.post_task({"task_type": "square", "parameters": {"value": 1}}).status_code,
            201,
        )
        response = self.post_task({"task_type": "square", "parameters": {"value": 2}})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["code"], "global_limit")

    def test_successful_report_replaces_checkpoint_and_partial_result_atomically(self):
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 2, "step_duration_ms": 0, "fail_at": None},
        )
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.partial_result, {"completed_steps": 2})
        self.assertEqual(task.checkpoint, {"version": "1.0", "step": 2})
        self.assertIsNotNone(task.checkpoint_updated_at)
        self.assertFalse(
            report_task_event(
                task_id=str(task.id),
                checkpoint={"version": "1.0", "step": 1},
                partial_result={"completed_steps": 1},
            )
        )
        task.refresh_from_db()
        self.assertEqual(task.checkpoint["step"], 2)

    def test_timeout_keeps_last_checkpoint_and_rejects_late_updates(self):
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 40, "step_duration_ms": 100, "fail_at": None},
            time_limit_seconds=3,
        )
        started = time.monotonic()
        dispatch_task(str(task.id))
        elapsed = time.monotonic() - started
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.TIMED_OUT)
        self.assertIsNotNone(task.finished_at)
        self.assertLess(elapsed, 5.0)
        self.assertIsNotNone(task.checkpoint)
        checkpoint = task.checkpoint
        self.assertFalse(report_task_event(task_id=str(task.id), progress=100, message="late"))
        self.assertFalse(complete_task(str(task.id), {"late": True}))
        task.refresh_from_db()
        self.assertEqual(task.checkpoint, checkpoint)
        self.assertEqual(task.status, Task.Status.TIMED_OUT)

    def test_result_after_deadline_is_timed_out_and_child_is_finished(self):
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 1, "step_duration_ms": 1200, "fail_at": None},
            time_limit_seconds=1,
        )
        started = time.monotonic()
        dispatch_task(str(task.id))
        elapsed = time.monotonic() - started
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.TIMED_OUT)
        self.assertIsNone(task.result)
        self.assertIsNone(task.checkpoint)
        self.assertIsNotNone(task.finished_at)
        self.assertLess(elapsed, 4.0)

    def test_resume_uses_only_owned_compatible_checkpoint(self):
        uninterrupted = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 3, "step_duration_ms": 0, "fail_at": None},
        )
        dispatch_task(str(uninterrupted.id))
        uninterrupted.refresh_from_db()

        parent = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 3, "step_duration_ms": 0, "fail_at": 2},
        )
        dispatch_task(str(parent.id))
        parent.refresh_from_db()
        resumed = resume_task(parent=parent, owner=self.owner, time_limit_seconds=None)
        self.assertEqual(resumed.parent_task_id, parent.id)
        self.assertEqual(resumed.checkpoint, parent.checkpoint)
        self.assertIsNone(resumed.execution_claimed_at)
        dispatch_task(str(resumed.id))
        resumed.refresh_from_db()
        self.assertEqual(resumed.status, Task.Status.COMPLETED)
        self.assertEqual(resumed.result, uninterrupted.result)
        parent.refresh_from_db()
        self.assertEqual(parent.status, Task.Status.FAILED)

        self.client.force_login(self.other)
        response = self.client.post(
            reverse("task-resume", kwargs={"task_id": parent.id}),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)

    def test_square_does_not_claim_to_support_resume(self):
        task = create_task(owner=self.owner, task_type="square", parameters={"value": 4})
        dispatch_task(str(task.id))
        response = self.client.post(
            reverse("task-resume", kwargs={"task_id": task.id}),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)

    def test_completed_task_with_saved_state_cannot_be_resumed(self):
        task = create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 2, "step_duration_ms": 0, "fail_at": None},
        )
        dispatch_task(str(task.id))
        task.refresh_from_db()
        self.assertEqual(task.status, Task.Status.COMPLETED)
        response = self.client.post(
            reverse("task-resume", kwargs={"task_id": task.id}),
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)

    def test_delete_requires_owner_terminal_status_and_csrf_and_cascades(self):
        task = Task.objects.create(
            owner=self.owner,
            task_type="square",
            module_version="1.0",
            parameters={"value": 4},
            status=Task.Status.COMPLETED,
            progress=100,
            result={"value": 4, "square": 16},
        )
        frame = TaskFrame.objects.create(task=task, step=0, data={"value": 4})
        message = TaskMessage.objects.create(task=task, text="done", progress=100)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        response = csrf_client.post(reverse("task-delete", kwargs={"task_id": task.id}))
        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.other)
        response = self.client.post(reverse("task-delete", kwargs={"task_id": task.id}))
        self.assertEqual(response.status_code, 404)

        self.client.force_login(self.owner)
        response = self.client.post(reverse("task-delete", kwargs={"task_id": task.id}))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Task.objects.filter(id=task.id).exists())
        self.assertFalse(TaskFrame.objects.filter(id=frame.id).exists())
        self.assertFalse(TaskMessage.objects.filter(id=message.id).exists())

        active = Task.objects.create(
            owner=self.owner,
            task_type="square",
            module_version="1.0",
            parameters={"value": 5},
            status=Task.Status.RUNNING,
        )
        response = self.client.post(reverse("task-delete", kwargs={"task_id": active.id}))
        self.assertEqual(response.status_code, 409)
        self.assertTrue(Task.objects.filter(id=active.id).exists())

    def test_delete_preserves_parent_when_continuation_exists(self):
        parent = Task.objects.create(
            owner=self.owner,
            task_type="progress_test",
            module_version="1.0",
            parameters={"steps": 2, "step_duration_ms": 0, "fail_at": None},
            status=Task.Status.TIMED_OUT,
            checkpoint={"version": "1.0", "step": 1},
        )
        child = Task.objects.create(
            owner=self.owner,
            task_type=parent.task_type,
            module_version=parent.module_version,
            parameters=parent.parameters,
            status=Task.Status.COMPLETED,
            parent_task=parent,
            result={"steps": 2, "completed": True},
        )
        response = self.client.post(reverse("task-delete", kwargs={"task_id": parent.id}))
        self.assertEqual(response.status_code, 409)
        self.assertTrue(Task.objects.filter(id=parent.id).exists())
        self.assertIn("продолженные вычисления", response.json()["error"])

        self.assertEqual(
            self.client.post(reverse("task-delete", kwargs={"task_id": child.id})).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(reverse("task-delete", kwargs={"task_id": parent.id})).status_code,
            200,
        )


class SchedulerReservationTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.owner = User.objects.create_user(username="scheduler-owner", password="password-123")

    def _fetch(self, worker_id=None):
        from procrastinate.contrib.django import app
        from jobs.queue import PriorityJobManager

        async def fetch_one():
            connector = app.connector.get_worker_connector()
            manager = PriorityJobManager(connector=connector)
            await connector.open_async()
            registered_id = await manager.register_worker()
            try:
                job = await manager.fetch_job(queues=["default"], worker_id=registered_id)
                return registered_id, job
            except Exception:
                await manager.unregister_worker(registered_id)
                raise

        return asyncio.run(fetch_one())

    def _progress_task(self, budget):
        return create_task(
            owner=self.owner,
            task_type="progress_test",
            parameters={"steps": 1, "step_duration_ms": 0, "fail_at": None},
            time_limit_seconds=budget,
        )

    def test_shorter_budget_overtakes_older_task_and_fifo_is_deterministic(self):
        older = self._progress_task(100)
        short = self._progress_task(1)
        later_short = self._progress_task(1)
        worker_id, job = self._fetch()
        self.assertEqual(job.id, short.queue_job_id)
        older.refresh_from_db()
        self.assertEqual(older.overtake_count, 1)
        _, second_job = self._fetch()
        self.assertEqual(second_job.id, later_short.queue_job_id)
        # Keep the explicitly registered worker rows from affecting later tests.
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_workers WHERE id = %s", [worker_id])

    @override_settings(MAX_OVERTAKES=5, MAX_UNFINISHED_TASKS_PER_USER=100)
    def test_protected_task_prevents_sixth_overtake(self):
        older = self._progress_task(100)
        shorts = [self._progress_task(1) for _ in range(6)]
        worker_id, _ = self._fetch()
        for short in shorts[:4]:
            short.refresh_from_db()
        for _ in range(4):
            self._fetch()
        older.refresh_from_db()
        self.assertEqual(older.overtake_count, 5)
        _, protected_job = self._fetch()
        self.assertEqual(protected_job.id, older.queue_job_id)
        older.refresh_from_db()
        self.assertEqual(older.overtake_count, 5)
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM procrastinate_workers WHERE id IS NOT NULL")

    def test_two_separate_worker_connections_reserve_distinct_tasks(self):
        tasks = [self._progress_task(1), self._progress_task(2)]
        barrier = threading.Barrier(2)
        results = []

        def reserve():
            connections.close_all()
            barrier.wait()
            results.append(self._fetch()[1].id)
            connections.close_all()

        threads = [threading.Thread(target=reserve) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(
            set(results),
            {tasks[0].queue_job_id, tasks[1].queue_job_id},
            msg=f"results={results}, expected={[task.queue_job_id for task in tasks]}",
        )

    def test_two_workers_reserve_at_overtake_count_four_without_a_sixth_overtake(self):
        protected = self._progress_task(100)
        first_short = self._progress_task(1)
        second_short = self._progress_task(1)
        Task.objects.filter(id=protected.id).update(overtake_count=4)
        barrier = threading.Barrier(2)
        results = []
        errors = []

        def reserve():
            connections.close_all()
            try:
                barrier.wait()
                job = self._fetch()[1]
                results.append(job.id)
            except Exception as exc:  # surfaced in the assertion below
                errors.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=reserve) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertFalse(errors, errors)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(
            set(results),
            {protected.queue_job_id, first_short.queue_job_id},
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT job_id FROM procrastinate_events "
                "WHERE type = 'started' AND job_id = ANY(%s) ORDER BY id",
                [[protected.queue_job_id, first_short.queue_job_id]],
            )
            self.assertEqual(
                [row[0] for row in cursor.fetchall()],
                [first_short.queue_job_id, protected.queue_job_id],
            )
        protected.refresh_from_db()
        self.assertEqual(protected.overtake_count, 5)
        second_short.refresh_from_db()
        self.assertEqual(second_short.status, Task.Status.QUEUED)

    def test_lock_wait_refreshes_snapshot_before_queue_selection(self):
        older = self._progress_task(100)
        later = self._progress_task(150)
        database_params = connection.get_connection_params()
        fetch_result = []
        fetch_errors = []

        with psycopg.connect(**database_params) as blocker:
            blocker.execute(
                "SELECT id FROM jobs_taskadmissionlock WHERE id = 1 FOR UPDATE"
            )

            def reserve():
                connections.close_all()
                try:
                    fetch_result.append(self._fetch()[1].id)
                except Exception as exc:
                    fetch_errors.append(exc)
                finally:
                    connections.close_all()

            thread = threading.Thread(target=reserve)
            thread.start()
            waiting = False
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                with psycopg.connect(**database_params) as monitor:
                    monitor.autocommit = True
                    with monitor.cursor() as cursor:
                        cursor.execute(
                            "SELECT EXISTS("
                            "SELECT 1 FROM pg_stat_activity "
                            "WHERE wait_event_type = 'Lock' "
                            "AND query LIKE '%jobs_taskadmissionlock%'"
                            ")"
                        )
                        waiting = cursor.fetchone()[0]
                if waiting:
                    break
                time.sleep(0.01)
            self.assertTrue(waiting, "scheduler did not wait for the admission lock")

            with psycopg.connect(**database_params) as updater:
                updater.execute(
                    "UPDATE jobs_task SET time_limit_seconds = 1 WHERE id = %s",
                    [later.id],
                )
                updater.commit()
            blocker.commit()

        thread.join(timeout=20)
        self.assertFalse(thread.is_alive())
        self.assertFalse(fetch_errors, fetch_errors)
        self.assertEqual(fetch_result, [later.queue_job_id])
        older.refresh_from_db()
        self.assertEqual(older.overtake_count, 1)

    @override_settings(MAX_OVERTAKES=5, MAX_UNFINISHED_TASKS_PER_USER=100)
    def test_artificially_protected_count_cannot_be_overtaken(self):
        protected = self._progress_task(100)
        later = self._progress_task(1)
        Task.objects.filter(id=protected.id).update(overtake_count=5)
        _, job = self._fetch()
        self.assertEqual(job.id, protected.queue_job_id)
        protected.refresh_from_db()
        later.refresh_from_db()
        self.assertEqual(protected.overtake_count, 5)
        self.assertEqual(later.status, Task.Status.QUEUED)

    def test_invalid_process_task_never_falls_back_to_standard_fetch(self):
        task = self._progress_task(1)
        Task.objects.filter(id=task.id).update(status=Task.Status.RUNNING)
        from procrastinate.contrib.django import app
        from jobs.queue import PriorityJobManager

        fallback = AsyncMock()

        async def fetch_one():
            connector = app.connector.get_worker_connector()
            manager = PriorityJobManager(connector=connector)
            await connector.open_async()
            registered_id = await manager.register_worker()
            try:
                with patch("procrastinate.manager.JobManager.fetch_job", fallback):
                    return await manager.fetch_job(queues=["default"], worker_id=registered_id)
            finally:
                await manager.unregister_worker(registered_id)

        self.assertIsNone(asyncio.run(fetch_one()))
        fallback.assert_not_awaited()
