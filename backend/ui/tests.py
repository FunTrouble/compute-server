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
        self.assertContains(listing, "Квадрат числа")

        create = self.client.get(reverse("task-create"))
        self.assertEqual(create.status_code, 200)
        self.assertContains(create, "Временной бюджет")
        self.assertContains(create, "progress_test")

        detail = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "polling")
        self.assertContains(detail, "Состояние обновляется автоматически")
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
        self.assertContains(response, "id_step_duration_ms")
        self.assertNotContains(response, "id_factorial_step_duration_ms")
        self.assertNotContains(response, "id_prime_step_duration_ms")
        self.assertNotContains(response, "id_sierpinski_step_duration_ms")

    def test_create_script_maps_prime_fields_to_prime_check(self):
        script = Path(__file__).with_name("static").joinpath("ui", "task_create.js").read_text()
        self.assertIn('prime: "prime_check"', script)
        self.assertIn("function durationOrZero", script)
        self.assertIn('type === "factorial" ? { n: numberOrNull("id_factorial_n"), step_duration_ms: 0 }', script)
        self.assertIn('type === "prime_check" ? { number: numberOrNull("id_prime_number"), step_duration_ms: 0 }', script)
        self.assertIn('{ depth: numberOrNull("id_sierpinski_depth"), step_duration_ms: 0 }', script)

    def test_detail_script_formats_completed_progress_result(self):
        script = Path(__file__).with_name("static").joinpath("ui", "task_detail.js").read_text()
        self.assertIn("value?.completed ? value.steps : 0", script)

    def test_pages_include_non_blocking_delayed_loader(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("task-list"))
        self.assertContains(response, "tetrahedron-loader.svg")
        self.assertContains(response, 'data-loading-indicator')
        self.assertContains(response, 'src="/static/ui/loading.js"')
        self.assertContains(response, "data-loading-submit")
        loader_script = Path(__file__).with_name("static").joinpath("ui", "loading.js").read_text()
        self.assertIn("delay = 300", loader_script)
        self.assertIn("showPersistent", loader_script)
        loader_svg = Path(__file__).with_name("static").joinpath("ui", "tetrahedron-loader.svg").read_text()
        self.assertIn("@media (prefers-reduced-motion:reduce)", loader_svg)

    def test_sierpinski_frame_controls_clamp_and_disable_both_endpoints(self):
        script = Path(__file__).with_name("static").joinpath("ui", "task_detail.js").read_text()
        self.assertIn(
            "selectedFrameIndex = Math.max(0, Math.min(index, frames.length - 1));",
            script,
        )
        self.assertIn('slider.max = String(frames.length - 1)', script)
        self.assertIn("previous.disabled = selectedFrameIndex <= 0", script)
        self.assertIn("next.disabled = selectedFrameIndex >= frames.length - 1", script)
        self.assertIn("drawSierpinski(frame)", script)

    def test_create_page_defaults_empty_demonstration_delays_to_zero(self):
        self.client.force_login(self.user)
        cases = (
            ("progress_test", {"steps": "2"}),
            ("factorial", {"factorial_n": "3", "factorial_step_duration_ms": "999"}),
            ("prime_check", {"prime_number": "13", "prime_step_duration_ms": "999"}),
            ("sierpinski", {"sierpinski_depth": "2", "sierpinski_step_duration_ms": "999"}),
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
        self.assertNotIn("prime_step_duration_ms", initial)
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
        self.assertContains(response, "frame-level-label")
        self.assertContains(response, 'data-frames-url="')

    def test_sierpinski_slider_uses_interface_styles_and_keyboard_focus(self):
        styles = Path(__file__).with_name("static").joinpath("ui", "styles.css").read_text()
        self.assertIn(".frame-slider::-webkit-slider-runnable-track", styles)
        self.assertIn(".frame-slider::-webkit-slider-thumb", styles)
        self.assertIn(".frame-slider:focus-visible", styles)
        self.assertIn("border: 0", styles)
        self.assertIn("width: min(100%, 640px)", styles)
        self.assertIn(".frame-buttons", styles)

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
        self.assertContains(response, "Продолжить вычисление")
        self.assertContains(response, "сохранённое состояние")
        self.assertNotContains(response, "Продолжить из checkpoint")
        api_response = self.client.get(
            reverse("task-detail", kwargs={"task_id": task.id})
        )
        self.assertEqual(api_response.status_code, 200)
        self.assertTrue(api_response.json()["can_resume"])

    def test_resume_page_shows_relationship_and_polling_contract(self):
        self.client.force_login(self.user)
        parent = Task.objects.create(
            owner=self.user,
            task_type="progress_test",
            module_version="1.0",
            parameters={"steps": 3, "step_duration_ms": 10, "fail_at": None},
            status=Task.Status.TIMED_OUT,
            progress=66,
            checkpoint={"version": "1.0", "step": 2},
            checkpoint_updated_at=timezone.now(),
        )
        response = self.client.get(reverse("task-page", kwargs={"task_id": parent.id}))
        self.assertContains(response, 'id="resume-form-block"')
        self.assertContains(response, "Продолжить вычисление")
        self.assertContains(response, 'data-resume-url=')

        resumed = self.client.post(
            reverse("task-resume", kwargs={"task_id": parent.id}),
            data="{\"time_limit_seconds\":5}",
            content_type="application/json",
        )
        self.assertEqual(resumed.status_code, 201)
        child = Task.objects.get(id=resumed.json()["id"])
        child_page = self.client.get(reverse("task-page", kwargs={"task_id": child.id}))
        self.assertContains(child_page, "Открыть исходную задачу")
        parent_page = self.client.get(reverse("task-page", kwargs={"task_id": parent.id}))
        self.assertContains(parent_page, "открыть продолжение")

        script = Path(__file__).with_name("static").joinpath("ui", "task_detail.js").read_text()
        self.assertIn("const resumeReason = task.resume_reason || \"\"", script)
        self.assertIn("resumeBlock.hidden = !canResume && !resumeReason", script)
        self.assertIn("if (polling) timer = window.setTimeout(refresh, 2000)", script)

    def test_completed_task_does_not_offer_resume_even_with_saved_state(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            task_type="progress_test",
            module_version="1.0",
            parameters={"steps": 3, "step_duration_ms": 0, "fail_at": None},
            status=Task.Status.COMPLETED,
            progress=100,
            result={"steps": 3, "completed": True},
            partial_result={"completed_steps": 3},
            checkpoint={"version": "1.0", "step": 3},
            checkpoint_updated_at=timezone.now(),
        )
        response = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertContains(response, 'id="resume-block" hidden')
        api_response = self.client.get(reverse("task-detail", kwargs={"task_id": task.id}))
        self.assertFalse(api_response.json()["can_resume"])

    def test_detail_uses_one_json_block_and_human_result_labels(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            name="",
            task_type="factorial",
            module_version="1.0",
            parameters={"n": 25, "step_duration_ms": 0},
            status=Task.Status.COMPLETED,
            progress=100,
            result={"n": 25, "factorial": "15511210043330985984000000"},
        )
        response = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertContains(response, "Показать JSON")
        self.assertContains(response, "Скопировать ID")
        self.assertContains(response, "Факториал")
        self.assertNotContains(response, "Обгонов в очереди")
        self.assertNotContains(response, "Технические сведения")
        self.assertNotContains(response, "Без названия")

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

    def test_delete_controls_are_terminal_only_and_protected_by_confirmation(self):
        self.client.force_login(self.user)
        completed = Task.objects.create(
            owner=self.user,
            task_type="square",
            module_version="1.0",
            parameters={"value": 2},
            status=Task.Status.COMPLETED,
            progress=100,
            result={"value": 2, "square": 4},
        )
        queued = Task.objects.create(
            owner=self.user,
            task_type="square",
            module_version="1.0",
            parameters={"value": 3},
            status=Task.Status.QUEUED,
        )
        listing = self.client.get(reverse("task-list"))
        self.assertContains(listing, 'aria-label="Удалить задачу"')
        self.assertContains(listing, reverse("task-delete-page", kwargs={"task_id": completed.id}))
        self.assertNotContains(listing, reverse("task-delete-page", kwargs={"task_id": queued.id}))
        self.assertContains(listing, "Связанные кадры, сообщения и результат будут удалены.")

        completed_page = self.client.get(reverse("task-page", kwargs={"task_id": completed.id}))
        self.assertContains(completed_page, 'id="delete-block"')
        queued_page = self.client.get(reverse("task-page", kwargs={"task_id": queued.id}))
        self.assertContains(queued_page, 'id="delete-block" hidden')

    def test_resume_unavailability_is_explained(self):
        self.client.force_login(self.user)
        task = Task.objects.create(
            owner=self.user,
            task_type="progress_test",
            module_version="1.0",
            parameters={"steps": 3, "step_duration_ms": 0, "fail_at": None},
            status=Task.Status.TIMED_OUT,
            progress=33,
        )
        response = self.client.get(reverse("task-page", kwargs={"task_id": task.id}))
        self.assertContains(response, "Продолжение недоступно")
        self.assertContains(response, "совместимого сохранённого состояния нет")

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

