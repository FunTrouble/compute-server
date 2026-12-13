"""URL configuration for the compute-server project."""

from django.contrib import admin
from django.http import HttpResponse
from django.urls import path

from accounts import views as account_views
from jobs import views as job_views


def health(request):
    return HttpResponse("ok\n", content_type="text/plain")


urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health),
    path("accounts/register/", account_views.RegisterView.as_view(), name="register"),
    path("accounts/login/", account_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", account_views.LogoutView.as_view(), name="logout"),
    path("api/tasks/", job_views.task_collection, name="task-collection"),
    path("api/tasks/<uuid:task_id>/", job_views.task_detail, name="task-detail"),
    path(
        "api/tasks/<uuid:task_id>/messages/",
        job_views.task_messages,
        name="task-messages",
    ),
    path(
        "api/tasks/<uuid:task_id>/cancel/",
        job_views.task_cancel,
        name="task-cancel",
    ),
    path(
        "api/tasks/<uuid:task_id>/resume/",
        job_views.task_resume,
        name="task-resume",
    ),
]
