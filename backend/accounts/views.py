from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy
from django.views.generic import FormView

from .forms import RegistrationForm


class RegisterView(FormView):
    form_class = RegistrationForm
    template_name = "registration/register.html"
    success_url = reverse_lazy("login")

    def form_valid(self, form):
        form.save()
        return super().form_valid(form)


class LoginView(auth_views.LoginView):
    template_name = "registration/login.html"
    next_page = reverse_lazy("task-list")


class LogoutView(auth_views.LogoutView):
    next_page = reverse_lazy("login")
