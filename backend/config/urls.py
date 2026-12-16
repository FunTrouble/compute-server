"""URL configuration for the compute-server project."""

from django.contrib import admin
from django.http import HttpResponse
from django.urls import path

from accounts import views as account_views
from jobs import views as job_views
from ui import views as ui_views


def health(request):
    return HttpResponse("ok\n", content_type="text/plain")


urlpatterns = [
    path("", ui_views.home, name="home"),
    path("admin/", admin.site.urls),
    path("health/", health),
    path("accounts/register/", account_views.RegisterView.as_view(), name="register"),
    path("accounts/login/", account_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", account_views.LogoutView.as_view(), name="logout"),
    path("accounts/password-change/", account_views.PasswordChangeView.as_view(), name="password-change"),
    path("accounts/password-change/done/", account_views.PasswordChangeDoneView.as_view(), name="password-change-done"),
    path("accounts/password-reset/", account_views.PasswordResetView.as_view(), name="password-reset"),
    path("accounts/password-reset/done/", account_views.PasswordResetDoneView.as_view(), name="password-reset-done"),
    path("accounts/password-reset/<uidb64>/<token>/", account_views.PasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("accounts/password-reset/<uidb64>/<token>/", account_views.PasswordResetConfirmView.as_view(), name="password-reset-confirm"),
    path("accounts/password-reset/complete/", account_views.PasswordResetCompleteView.as_view(), name="password-reset-complete"),
    path("tasks/", ui_views.task_list, name="task-list"),
    path("tasks/new/", ui_views.task_create, name="task-create"),
    path("tasks/<uuid:task_id>/", ui_views.task_page, name="task-page"),
    path("tasks/<uuid:task_id>/delete/", ui_views.task_delete_page, name="task-delete-page"),
    path("api/tasks/", job_views.task_collection, name="task-collection"),
    path("api/tasks/<uuid:task_id>/", job_views.task_detail, name="task-detail"),
    path(
        "api/tasks/<uuid:task_id>/messages/",
        job_views.task_messages,
        name="task-messages",
    ),
    path(
        "api/tasks/<uuid:task_id>/frames/",
        job_views.task_frames,
        name="task-frames",
    ),
    path(
        "api/tasks/<uuid:task_id>/frames/<int:frame_id>/",
        job_views.task_frame_detail,
        name="task-frame-detail",
    ),
    path(
        "api/tasks/<uuid:task_id>/result/",
        job_views.task_result_download,
        name="task-result-download",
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
    path(
        "api/tasks/<uuid:task_id>/delete/",
        job_views.task_delete,
        name="task-delete",
    ),
]
