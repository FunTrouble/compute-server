import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.urls import reverse_lazy
from django.views.generic import FormView

from .forms import (
    RegistrationForm,
    RussianAuthenticationForm,
    RussianPasswordChangeForm,
    RussianPasswordResetForm,
)


logger = logging.getLogger(__name__)


class RegisterView(FormView):
    form_class = RegistrationForm
    template_name = "registration/register.html"
    success_url = reverse_lazy("login")

    def form_valid(self, form):
        user = form.save()
        if user.email:
            try:
                send_mail(
                    "Добро пожаловать в вычислительный сервер",
                    (
                        f"Здравствуйте, {user.username}!\n\n"
                        "Ваша регистрация завершена. Ваш логин: "
                        f"{user.username}.\n\n"
                        "Пароль не отправляется по электронной почте."
                    ),
                    settings.DEFAULT_FROM_EMAIL,
                    [user.email],
                    fail_silently=False,
                )
            except Exception:
                logger.exception("Welcome email could not be sent for user %s", user.pk)
        messages.success(
            self.request,
            "Регистрация завершена. Теперь войдите в систему.",
        )
        return super().form_valid(form)


class LoginView(auth_views.LoginView):
    template_name = "registration/login.html"
    authentication_form = RussianAuthenticationForm
    next_page = reverse_lazy("task-list")


class LogoutView(auth_views.LogoutView):
    next_page = reverse_lazy("login")


class PasswordChangeView(auth_views.PasswordChangeView):
    form_class = RussianPasswordChangeForm
    template_name = "registration/password_change_form.html"
    success_url = reverse_lazy("password-change-done")


class PasswordChangeDoneView(auth_views.PasswordChangeDoneView):
    template_name = "registration/password_change_done.html"


class PasswordResetView(auth_views.PasswordResetView):
    form_class = RussianPasswordResetForm
    template_name = "registration/password_reset_form.html"
    email_template_name = "registration/password_reset_email.html"
    subject_template_name = "registration/password_reset_subject.txt"
    success_url = reverse_lazy("password-reset-done")
    token_generator = default_token_generator


class PasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = "registration/password_reset_done.html"


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "registration/password_reset_confirm.html"
    success_url = reverse_lazy("password-reset-complete")


class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = "registration/password_reset_complete.html"
