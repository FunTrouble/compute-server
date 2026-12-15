from __future__ import annotations

from functools import wraps

from django.contrib.auth import logout
from django.contrib.auth.views import redirect_to_login
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from computations.registry import get_computation
from jobs.models import Task
from jobs.services import (
    TaskCreationError,
    TaskLimitExceeded,
    create_task,
    validate_time_limit,
)

from .forms import ResumeForm, TaskCreateForm


def active_login_required(view):
    """Require both a Django session and an active application account."""

    @wraps(view)
    def wrapped(request: HttpRequest, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_active:
            if request.user.is_authenticated:
                logout(request)
            return redirect_to_login(request.get_full_path(), reverse("login"))
        return view(request, *args, **kwargs)

    return wrapped


def _can_resume(task: Task) -> bool:
    computation = get_computation(task.task_type)
    if (
        computation is None
        or not computation.supports_resume
        or task.module_version != computation.version
        or task.checkpoint is None
        or computation.validate_checkpoint is None
    ):
        return False
    try:
        computation.validate_checkpoint(task.parameters, task.checkpoint)
    except ValueError:
        return False
    return True


def _task_payload(form: TaskCreateForm) -> dict:
    task_type = form.cleaned_data["task_type"]
    if task_type == "square":
        parameters = {"value": form.cleaned_data["square_value"]}
    elif task_type == "progress_test":
        parameters = {
            "steps": form.cleaned_data["steps"],
            "step_duration_ms": form.cleaned_data["step_duration_ms"],
            "fail_at": form.cleaned_data["fail_at"],
        }
    elif task_type == "factorial":
        parameters = {
            "n": form.cleaned_data["factorial_n"],
            "step_duration_ms": form.cleaned_data["factorial_step_duration_ms"],
        }
    elif task_type == "prime_check":
        parameters = {
            "number": form.cleaned_data["prime_number"],
            "step_duration_ms": form.cleaned_data["prime_step_duration_ms"],
        }
    else:
        parameters = {
            "depth": form.cleaned_data["sierpinski_depth"],
            "step_duration_ms": form.cleaned_data["sierpinski_step_duration_ms"],
        }
    return {
        "task_type": task_type,
        "parameters": parameters,
        "time_limit_seconds": form.cleaned_data["time_limit_seconds"],
        "frame_interval": form.cleaned_data["frame_interval"],
    }


def _create_from_form(request: HttpRequest, form: TaskCreateForm):
    payload = _task_payload(form)
    try:
        task = create_task(
            owner=request.user,
            task_type=payload["task_type"],
            parameters=payload["parameters"],
            time_limit_seconds=validate_time_limit(payload["time_limit_seconds"]),
            frame_interval=payload["frame_interval"],
        )
    except (ValueError, TaskLimitExceeded, TaskCreationError) as exc:
        form.add_error(None, str(exc))
        return None
    return task


def home(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated and request.user.is_active:
        return redirect("task-list")
    return redirect("login")


@active_login_required
def task_list(request: HttpRequest) -> HttpResponse:
    tasks = Task.objects.filter(owner=request.user)
    return render(request, "ui/task_list.html", {"tasks": tasks})


@active_login_required
def task_create(request: HttpRequest) -> HttpResponse:
    form = TaskCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        task = _create_from_form(request, form)
        if task is not None:
            return redirect("task-page", task_id=task.id)
    return render(request, "ui/task_create.html", {"form": form})


@active_login_required
def task_page(request: HttpRequest, task_id) -> HttpResponse:
    task = get_object_or_404(Task, owner=request.user, id=task_id)
    # Keep the form in the DOM even before the first checkpoint is saved.
    # Polling can then reveal the server-confirmed resume action without
    # having to create form controls dynamically in JavaScript.
    resume_form = ResumeForm()
    resume_available = _can_resume(task) and task.status in Task.TERMINAL_STATUSES
    task_json = {
        "id": str(task.id),
        "status": task.status,
        "progress": task.progress,
        "time_limit_seconds": task.time_limit_seconds,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "can_resume": resume_available,
    }
    return render(
        request,
        "ui/task_detail.html",
        {
            "task": task,
            "task_json": task_json,
            "resume_form": resume_form,
            "resume_available": resume_available,
        },
    )
