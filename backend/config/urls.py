"""URL configuration for the compute-server project."""

from django.contrib import admin
from django.http import HttpResponse
from django.urls import path

from jobs import views as job_views


def health(request):
    return HttpResponse("ok\n", content_type="text/plain")


urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health),
    path("api/tasks/", job_views.task_collection, name="task-collection"),
    path("api/tasks/<uuid:task_id>/", job_views.task_detail, name="task-detail"),
]
