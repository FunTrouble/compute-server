from __future__ import annotations

from functools import wraps

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.views import redirect_to_login
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from jobs.models import Task
from jobs.services import (
    TaskCreationError,
    TaskDeletionError,
    TaskLimitExceeded,
    create_task,
    delete_task,
    resume_unavailable_reason,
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
    return resume_unavailable_reason(task) is None


def _task_payload(form: TaskCreateForm) -> dict:
    def duration_or_zero(value):
        return 0 if value is None else value

    task_type = form.cleaned_data["task_type"]
    if task_type == "square":
        parameters = {"value": form.cleaned_data["square_value"]}
    elif task_type == "progress_test":
        parameters = {
            "steps": form.cleaned_data["steps"],
            "step_duration_ms": duration_or_zero(form.cleaned_data["step_duration_ms"]),
            "fail_at": form.cleaned_data["fail_at"],
        }
    elif task_type == "factorial":
        parameters = {
            "n": form.cleaned_data["factorial_n"],
            "step_duration_ms": 0,
        }
    elif task_type == "prime_check":
        parameters = {
            "number": form.cleaned_data["prime_number"],
            "step_duration_ms": 0,
        }
    else:
        parameters = {
            "depth": form.cleaned_data["sierpinski_depth"],
            "step_duration_ms": 0,
        }
    return {
        "name": form.cleaned_data["name"].strip(),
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
            name=payload["name"],
            task_type=payload["task_type"],
            parameters=payload["parameters"],
            time_limit_seconds=validate_time_limit(payload["time_limit_seconds"]),
            frame_interval=payload["frame_interval"],
        )
    except TaskLimitExceeded as exc:
        if exc.scope == "user":
            form.add_error(
                None,
                "Проявите немного терпения. Одновременно можно иметь не более пяти незавершённых задач. "
                "Дождитесь завершения одной из них или отмените задачу, ожидающую в очереди",
            )
        else:
            form.add_error(None, "Очередь вычислений заполнена. Попробуйте повторить позже.")
        return None
    except (ValueError, TaskCreationError) as exc:
        form.add_error(None, str(exc))
        return None
    return task


def home(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated and request.user.is_active:
        return redirect("task-list")
    return redirect("login")


@active_login_required
def task_list(request: HttpRequest) -> HttpResponse:
    query = request.GET.get("q", "").strip()
    selected_status = request.GET.get("status", "")
    tasks = Task.objects.filter(owner=request.user)
    if query:
        tasks = tasks.filter(name__icontains=query)
    valid_statuses = {choice[0] for choice in Task.Status.choices}
    if selected_status in valid_statuses:
        tasks = tasks.filter(status=selected_status)
    active_count = Task.objects.filter(
        owner=request.user, status__in=(Task.Status.QUEUED, Task.Status.RUNNING)
    ).count()
    summary = {
        status: Task.objects.filter(owner=request.user, status=status).count()
        for status in (Task.Status.QUEUED, Task.Status.RUNNING, Task.Status.COMPLETED)
    }
    return render(
        request,
        "ui/task_list.html",
        {
            "tasks": tasks,
            "query": query,
            "selected_status": selected_status,
            "status_choices": Task.Status.choices,
            "active_count": active_count,
            "active_limit": settings.MAX_UNFINISHED_TASKS_PER_USER,
            "summary": summary,
            "terminal_statuses": Task.TERMINAL_STATUSES,
        },
    )


@active_login_required
def task_create(request: HttpRequest) -> HttpResponse:
    initial = None
    repeated_task = None
    if request.method == "GET" and request.GET.get("repeat"):
        repeated_task = Task.objects.filter(
            owner=request.user, id=request.GET.get("repeat")
        ).first()
        if repeated_task:
            initial = {
                "name": repeated_task.name,
                "task_type": repeated_task.task_type,
                "time_limit_seconds": repeated_task.time_limit_seconds,
                "frame_interval": repeated_task.frame_interval,
            }
            for key, value in repeated_task.parameters.items():
                field_name = {
                    "square": {"value": "square_value"},
                    "progress_test": {"steps": "steps", "step_duration_ms": "step_duration_ms", "fail_at": "fail_at"},
                    "factorial": {"n": "factorial_n"},
                    "prime_check": {"number": "prime_number"},
                    "sierpinski": {"depth": "sierpinski_depth"},
                }[repeated_task.task_type].get(key)
                if field_name:
                    initial[field_name] = value
    form = TaskCreateForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        task = _create_from_form(request, form)
        if task is not None:
            return redirect("task-page", task_id=task.id)
    active_count = Task.objects.filter(
        owner=request.user, status__in=(Task.Status.QUEUED, Task.Status.RUNNING)
    ).count()
    return render(
        request,
        "ui/task_create.html",
        {
            "form": form,
            "active_count": active_count,
            "active_limit": settings.MAX_UNFINISHED_TASKS_PER_USER,
            "repeated_task": repeated_task,
        },
    )


@active_login_required
def task_page(request: HttpRequest, task_id) -> HttpResponse:
    task = get_object_or_404(Task, owner=request.user, id=task_id)
    # Keep the form in the DOM even before the first checkpoint is saved.
    # Polling can then reveal the server-confirmed resume action without
    # having to create form controls dynamically in JavaScript.
    resume_form = ResumeForm()
    resume_available = _can_resume(task) and task.status in Task.RESUMABLE_STATUSES
    resume_reason = resume_unavailable_reason(task)
    task_json = {
        "id": str(task.id),
        "name": task.name,
        "task_type": task.task_type,
        "status": task.status,
        "parameters": task.parameters,
        "result": task.result,
        "partial_result": task.partial_result,
        "checkpoint": task.checkpoint,
        "checkpoint_updated_at": task.checkpoint_updated_at.isoformat() if task.checkpoint_updated_at else None,
        "error": task.error,
        "progress": task.progress,
        "time_limit_seconds": task.time_limit_seconds,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "can_resume": resume_available,
        "resume_reason": resume_reason,
        "parent_task": str(task.parent_task_id) if task.parent_task_id else None,
        "resumed_tasks": [str(child.id) for child in task.resumed_tasks.all()],
    }
    return render(
        request,
        "ui/task_detail.html",
        {
            "task": task,
            "task_json": task_json,
            "resume_form": resume_form,
            "resume_available": resume_available,
            "resume_reason": resume_reason,
            "delete_available": task.status in Task.TERMINAL_STATUSES,
            "resumed_tasks": task.resumed_tasks.all(),
        },
    )


@active_login_required
def task_delete_page(request: HttpRequest, task_id) -> HttpResponse:
    if request.method != "POST":
        return HttpResponse(status=405)
    task = get_object_or_404(Task, owner=request.user, id=task_id)
    try:
        delete_task(task_id=str(task.id), owner=request.user)
    except TaskDeletionError as exc:
        from django.contrib import messages
        messages.error(request, str(exc))
        return redirect("task-page", task_id=task.id)
    return redirect("task-list")
