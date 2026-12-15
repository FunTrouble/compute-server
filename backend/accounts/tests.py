import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from jobs.models import Task


User = get_user_model()


class AuthenticationTests(TestCase):
    def test_registration_sends_welcome_email_without_password(self):
        with patch("accounts.views.send_mail") as send_mail:
            response = self.client.post(
                reverse("register"),
                {
                    "username": "mail-user",
                    "email": "mail-user@example.test",
                    "password1": "safe-long-password-123",
                    "password2": "safe-long-password-123",
                },
            )
        self.assertRedirects(response, reverse("login"))
        send_mail.assert_called_once()
        self.assertIn("mail-user", send_mail.call_args.args[1])
        self.assertNotIn("safe-long-password-123", send_mail.call_args.args[1])

    def test_registration_survives_welcome_email_failure(self):
        with patch("accounts.views.send_mail", side_effect=OSError("SMTP down")):
            response = self.client.post(
                reverse("register"),
                {
                    "username": "mail-failure-user",
                    "email": "failure@example.test",
                    "password1": "safe-long-password-123",
                    "password2": "safe-long-password-123",
                },
            )
        self.assertRedirects(response, reverse("login"))
        self.assertTrue(User.objects.filter(username="mail-failure-user").exists())

    def test_registration_accepts_optional_email_and_ignores_privilege_fields(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "new-user",
                "email": "new-user@example.test",
                "password1": "safe-long-password-123",
                "password2": "safe-long-password-123",
                "role": "Admin",
                "is_staff": "on",
                "is_superuser": "on",
            },
        )

        self.assertRedirects(response, reverse("login"))
        user = User.objects.get(username="new-user")
        self.assertEqual(user.email, "new-user@example.test")
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(list(user.groups.values_list("name", flat=True)), ["User"])

    def test_registration_rejects_duplicate_username(self):
        User.objects.create_user(username="taken", password="safe-password-123")
        response = self.client.post(
            reverse("register"),
            {
                "username": "taken",
                "password1": "safe-long-password-123",
                "password2": "safe-long-password-123",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Пользователь с таким логином уже существует")
        self.assertEqual(User.objects.filter(username="taken").count(), 1)

    def test_registration_uses_standard_password_validation(self):
        response = self.client.post(
            reverse("register"),
            {
                "username": "weak-user",
                "password1": "password",
                "password2": "password",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This password is too common")
        self.assertFalse(User.objects.filter(username="weak-user").exists())

    def test_authentication_and_logout_use_post(self):
        user = User.objects.create_user(
            username="login-user", password="safe-password-123"
        )
        self.assertTrue(
            self.client.login(username="login-user", password="safe-password-123")
        )
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        self.assertEqual(self.client.post(reverse("logout")).status_code, 302)
        self.assertFalse(self.client.session.get("_auth_user_id"))
        self.assertTrue(
            self.client.login(username=user.username, password="safe-password-123")
        )

    def test_auth_forms_keep_csrf_protection(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(
            client.post(
                reverse("register"),
                {
                    "username": "csrf-user",
                    "password1": "safe-long-password-123",
                    "password2": "safe-long-password-123",
                },
            ).status_code,
            403,
        )

    def test_invalid_login_has_a_clear_russian_message(self):
        response = self.client.post(
            reverse("login"), {"username": "missing", "password": "wrong"}
        )
        self.assertContains(response, "Неверный логин или пароль")

    def test_password_change_and_reset_use_django_flows(self):
        user = User.objects.create_user(
            username="password-user",
            email="password-user@example.test",
            password="safe-password-123",
        )
        self.client.force_login(user)
        response = self.client.post(
            reverse("password-change"),
            {
                "old_password": "safe-password-123",
                "new_password1": "new-safe-password-456",
                "new_password2": "new-safe-password-456",
            },
        )
        self.assertRedirects(response, reverse("password-change-done"))
        self.assertTrue(self.client.login(username=user.username, password="new-safe-password-456"))

        self.client.logout()
        known = self.client.post(
            reverse("password-reset"), {"email": user.email}
        )
        unknown = self.client.post(
            reverse("password-reset"), {"email": "nobody@example.test"}
        )
        self.assertRedirects(known, reverse("password-reset-done"))
        self.assertRedirects(unknown, reverse("password-reset-done"))

    def test_password_change_preserves_leading_and_trailing_spaces(self):
        user = User.objects.create_user(
            username="spaced-password-user", password="safe-password-123"
        )
        self.client.force_login(user)
        spaced_password = " new-safe-password-456 "
        response = self.client.post(
            reverse("password-change"),
            {
                "old_password": "safe-password-123",
                "new_password1": spaced_password,
                "new_password2": spaced_password,
            },
        )
        self.assertRedirects(response, reverse("password-change-done"))
        user.refresh_from_db()
        self.assertTrue(user.check_password(spaced_password))
        self.assertFalse(user.check_password(spaced_password.strip()))


class AccessControlTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="api-user", password="safe-password-123"
        )
        self.admin = User.objects.create_user(
            username="api-admin", password="safe-password-123"
        )
        self.admin.groups.add(Group.objects.get(name="Admin"))
        self.admin.is_staff = True
        self.admin.save(update_fields=("is_staff",))

    def _create_task(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("task-collection"),
            data=json.dumps({"task_type": "square", "parameters": {"value": 4}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def test_guest_cannot_use_any_protected_task_endpoint(self):
        task_id = self._create_task()
        self.client.logout()
        urls = (
            reverse("task-collection"),
            reverse("task-detail", kwargs={"task_id": task_id}),
            reverse("task-messages", kwargs={"task_id": task_id}),
            reverse("task-cancel", kwargs={"task_id": task_id}),
            reverse("task-resume", kwargs={"task_id": task_id}),
        )
        methods = ("get", "get", "get", "post", "post")
        for method, url in zip(methods, urls):
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(self.client, method)(url).status_code, 401)

    def test_logout_removes_api_access_but_relogin_keeps_history(self):
        task_id = self._create_task()
        self.client.post(reverse("logout"))
        self.assertEqual(self.client.get(reverse("task-collection")).status_code, 401)

        self.assertTrue(
            self.client.login(username="api-user", password="safe-password-123")
        )
        listing = self.client.get(reverse("task-collection"))
        self.assertEqual(listing.status_code, 200)
        self.assertEqual([task["id"] for task in listing.json()["tasks"]], [task_id])

    def test_blocked_authenticated_user_cannot_use_protected_api(self):
        task_id = self._create_task()
        self.user.is_active = False
        self.user.save(update_fields=("is_active",))

        urls = (
            reverse("task-collection"),
            reverse("task-detail", kwargs={"task_id": task_id}),
            reverse("task-messages", kwargs={"task_id": task_id}),
            reverse("task-cancel", kwargs={"task_id": task_id}),
            reverse("task-resume", kwargs={"task_id": task_id}),
        )
        methods = ("get", "get", "get", "post", "post")
        for method, url in zip(methods, urls):
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(self.client, method)(url).status_code, 401)

    def test_admin_role_does_not_bypass_task_ownership(self):
        self.client.force_login(self.user)
        task_id = self.client.post(
            reverse("task-collection"),
            data=json.dumps({"task_type": "square", "parameters": {"value": 5}}),
            content_type="application/json",
        ).json()["id"]
        self.client.force_login(self.admin)

        self.assertEqual(
            self.client.get(reverse("task-collection")).json()["tasks"], []
        )
        self.assertEqual(
            self.client.get(
                reverse("task-detail", kwargs={"task_id": task_id})
            ).status_code,
            404,
        )


class AdminSecurityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="ordinary-admin", password="safe-password-123"
        )
        self.admin.groups.add(Group.objects.get(name="Admin"))
        self.admin.is_staff = True
        self.admin.save(update_fields=("is_staff",))
        self.target = User.objects.create_user(
            username="managed-user", password="safe-password-123"
        )
        self.superuser = User.objects.create_superuser(
            username="technical-superuser", password="safe-password-123"
        )
        self.client.login(username="ordinary-admin", password="safe-password-123")

    def test_admin_can_view_users_and_assign_only_application_roles(self):
        response = self.client.get(reverse("admin:accounts_user_changelist"))
        self.assertEqual(response.status_code, 200)
        change_url = reverse(
            "admin:accounts_user_change", kwargs={"object_id": self.target.pk}
        )
        response = self.client.post(
            change_url,
            {
                "username": self.target.username,
                "email": self.target.email,
                "role": "Admin",
                "is_active": "on",
                "is_superuser": "on",
                "is_staff": "on",
                "user_permissions": ["1"],
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_staff)
        self.assertFalse(self.target.is_superuser)
        self.assertEqual(list(self.target.groups.values_list("name", flat=True)), ["Admin"])
        self.assertFalse(self.target.user_permissions.exists())

    def test_admin_cannot_change_self_or_superuser_password_or_account(self):
        self_change_url = reverse(
            "admin:accounts_user_change", kwargs={"object_id": self.admin.pk}
        )
        self.assertEqual(self.client.get(self_change_url).status_code, 403)

        superuser_change_url = reverse(
            "admin:accounts_user_change", kwargs={"object_id": self.superuser.pk}
        )
        self.assertEqual(self.client.get(superuser_change_url).status_code, 403)
        password_url = f"/admin/accounts/user/{self.superuser.pk}/password/"
        self.assertEqual(self.client.post(password_url, {}).status_code, 404)
        self.assertEqual(
            self.client.post(
                reverse("admin:accounts_user_delete", kwargs={"object_id": self.target.pk}),
                {},
            ).status_code,
            403,
        )

    def test_group_admin_is_not_exposed_and_blocking_does_not_delete_history(self):
        self.assertEqual(self.client.get("/admin/auth/group/").status_code, 404)
        self.assertEqual(
            self.client.post(
                reverse(
                    "admin:accounts_user_change", kwargs={"object_id": self.target.pk}
                ),
                {
                    "username": self.target.username,
                    "role": "User",
                    "is_active": "",
                    "is_superuser": "on",
                    "_save": "Save",
                },
            ).status_code,
            302,
        )
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)
        self.assertFalse(self.target.is_superuser)

    def test_admin_cannot_promote_self_with_direct_post(self):
        response = self.client.post(
            reverse("admin:accounts_user_change", kwargs={"object_id": self.admin.pk}),
            {
                "username": self.admin.username,
                "role": "User",
                "is_superuser": "on",
                "is_staff": "",
                "_save": "Save",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_staff)
        self.assertFalse(self.admin.is_superuser)
