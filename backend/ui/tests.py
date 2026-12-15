from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from jobs.models import Task


User = get_user_model()


class BrowserPagesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="browser-user", password="safe-password-123"
        )

    def test_guest_is_sent_to_login_and_login_redirects_to_task_list(self):
        response = self.client.get(reverse("task-list"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('task-list')}")

        self.assertTrue(
            self.client.login(username="browser-user", password="safe-password-123")
        )
        response = self.client.post(
            reverse("login"),
            {"username": "browser-user", "password": "safe-password-123"},
        )
        self.assertRedirects(response, reverse("task-list"))

    def test_list_and_create_pages_are_russian_and_show_own_task_data(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            task_type="square",
            module_version="1.0",
            parameters={"value": 7},
            status=Task.Status.COMPLETED,
            progress=100,
            result={"value": 7, "square": 49},
        )

        listing = self.client.get(reverse("task-list"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "Мои задачи")
        self.assertContains(listing, "Завершена")
        self.assertContains(listing, "&quot;value&quot;: 7")

        create = self.client.get(reverse("task-create"))
        self.assertEqual(create.status_code, 200)
        self.assertContains(create, "Временной бюджет")
        self.assertContains(create, "progress_test")

        detail = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "polling")
        self.assertContains(detail, "Обновление состояния")
        self.assertContains(detail, "square")

    def test_create_page_post_uses_server_validation_and_redirects(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("task-create"),
            {
                "task_type": "square",
                "square_value": "11",
                "time_limit_seconds": "4",
            },
        )
        self.assertEqual(response.status_code, 302)
        task = Task.objects.get(owner=self.user)
        self.assertRedirects(response, reverse("task-page", kwargs={"task_id": task.id}))
        self.assertEqual(task.parameters, {"value": 11})
        self.assertEqual(task.time_limit_seconds, 4)

    def test_create_page_exposes_demonstration_computations_and_frame_interval(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("task-create"))
        self.assertContains(response, "factorial")
        self.assertContains(response, "prime_check")
        self.assertContains(response, "sierpinski")
        self.assertContains(response, "Сохранять каждый N-й кадр")
        self.assertContains(response, "Выберите вычислительный модуль")
        self.assertContains(response, "Треугольник Серпинского")

    def test_create_script_maps_prime_fields_to_prime_check(self):
        script = Path(__file__).with_name("static").joinpath("ui", "task_create.js").read_text()
        self.assertIn('prime: "prime_check"', script)
        self.assertIn("function durationOrZero", script)

    def test_create_page_defaults_empty_demonstration_delays_to_zero(self):
        self.client.force_login(self.user)
        cases = (
            ("progress_test", {"steps": "2"}),
            ("factorial", {"factorial_n": "3"}),
            ("prime_check", {"prime_number": "13"}),
            ("sierpinski", {"sierpinski_depth": "2"}),
        )
        for task_type, fields in cases:
            with self.subTest(task_type=task_type):
                response = self.client.post(
                    reverse("task-create"),
                    {"task_type": task_type, **fields},
                )
                self.assertEqual(response.status_code, 302)
                task = Task.objects.get(id=response.url.rsplit("/", 2)[-2])
                self.assertEqual(task.parameters["step_duration_ms"], 0)

    def test_repeat_prefills_saved_parameters_and_options(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            name="Повторить простоту",
            task_type="prime_check",
            module_version="1.0",
            parameters={"number": 97, "step_duration_ms": 125},
            time_limit_seconds=9,
            frame_interval=7,
        )
        response = self.client.get(reverse("task-create") + f"?repeat={task.id}")
        self.assertEqual(response.status_code, 200)
        initial = response.context["form"].initial
        self.assertEqual(initial["name"], task.name)
        self.assertEqual(initial["task_type"], task.task_type)
        self.assertEqual(initial["prime_number"], 97)
        self.assertEqual(initial["prime_step_duration_ms"], 125)
        self.assertEqual(initial["time_limit_seconds"], 9)
        self.assertEqual(initial["frame_interval"], 7)

    def test_sierpinski_create_page_keeps_visualization_hooks(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            task_type="sierpinski",
            module_version="1.0",
            parameters={"depth": 2, "step_duration_ms": 0},
        )
        response = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertContains(response, "sierpinski-canvas")
        self.assertContains(response, "frame-slider")
        self.assertContains(response, 'data-frames-url="')

    def test_detail_and_api_expose_server_confirmed_resume_capability(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            task_type="progress_test",
            module_version="1.0",
            parameters={"steps": 3, "step_duration_ms": 0, "fail_at": None},
            status=Task.Status.TIMED_OUT,
            progress=66,
            checkpoint={"version": "1.0", "step": 2},
            checkpoint_updated_at=timezone.now(),
        )
        response = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertContains(response, "Продолжить из checkpoint")
        api_response = self.client.get(
            reverse("task-detail", kwargs={"task_id": task.id})
        )
        self.assertEqual(api_response.status_code, 200)
        self.assertTrue(api_response.json()["can_resume"])

    def test_detail_keeps_resume_controls_before_checkpoint_for_polling(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            task_type="progress_test",
            module_version="1.0",
            parameters={"steps": 4, "step_duration_ms": 10, "fail_at": None},
            status=Task.Status.RUNNING,
            progress=25,
        )

        response = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="resume-block" hidden')
        self.assertContains(response, 'id="id_time_limit_seconds"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_other_users_task_has_no_browser_page(self):
        other = User.objects.create_user(
            username="another-browser-user", password="safe-password-123"
        )
        task = Task.objects.create(
            owner=other,
            task_type="square",
            module_version="1.0",
            parameters={"value": 5},
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertEqual(response.status_code, 404)

    def test_task_name_search_and_exact_result_download(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            name="Большое число",
            task_type="factorial",
            module_version="1.0",
            parameters={"n": 1000, "step_duration_ms": 0},
            status=Task.Status.COMPLETED,
            result={"factorial": "15511210043330985984000000"},
        )
        listing = self.client.get(reverse("task-list") + "?q=Большое")
        self.assertContains(listing, "Большое число")
        download = self.client.get(reverse("task-result-download", kwargs={"task_id": task.id}))
        self.assertEqual(download.status_code, 200)
        self.assertIn(b'"15511210043330985984000000"', download.content)
        self.assertIn("attachment", download["Content-Disposition"])
        other = User.objects.create_user(username="download-other", password="safe-password-123")
        self.client.force_login(other)
        self.assertEqual(
            self.client.get(reverse("task-result-download", kwargs={"task_id": task.id})).status_code,
            404,
        )
        self.client.logout()
        self.assertEqual(
            self.client.get(reverse("task-result-download", kwargs={"task_id": task.id})).status_code,
            401,
        )

