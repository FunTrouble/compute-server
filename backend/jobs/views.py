from __future__ import annotations

import json
from json import JSONDecodeError
from typing import Any

from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from computations.registry import get_computation

from .models import Task
from .services import (
    TaskCancellationError,
    TaskCreationError,
    TaskLimitExceeded,
    cancel_queued_task,
    create_task,
)


def _authentication_required(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required."}, status=401)
    return None


def _serialize_task(task: Task) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "task_type": task.task_type,
        "module_version": task.module_version,
        "parameters": task.parameters,
        "status": task.status,
        "progress": task.progress,
        "result": task.result,
        "error": task.error,
        "created_at": task.created_at.isoformat(),
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
    }


def _validate_payload(payload: Any) -> tuple[str | None, dict[str, Any] | None, str | None]:
    if not isinstance(payload, dict):
        return None, None, "JSON body must be an object."

    task_type = payload.get("task_type")
    parameters = payload.get("parameters")
    if not isinstance(task_type, str) or not task_type:
        return None, None, "task_type must be a non-empty string."
    computation = get_computation(task_type)
    if computation is None:
        return None, None, "Unknown task_type."
    if not isinstance(parameters, dict):
        return None, None, "parameters must be a JSON object."

    try:
        computation.validate(parameters)
    except ValueError as exc:
        return None, None, str(exc)
    return task_type, parameters, None


@require_http_methods(["GET", "POST"])
def task_collection(request):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error

    if request.method == "GET":
        tasks = Task.objects.filter(owner=request.user)
        return JsonResponse({"tasks": [_serialize_task(task) for task in tasks]})

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, JSONDecodeError):
        return JsonResponse({"error": "Request body must contain valid JSON."}, status=400)

    task_type, parameters, error = _validate_payload(payload)
    if error:
        return JsonResponse({"error": error}, status=400)

    try:
        task = create_task(
            owner=request.user,
            task_type=task_type,
            parameters=parameters,
        )
    except TaskLimitExceeded as exc:
        return JsonResponse({"error": str(exc)}, status=429)
    except TaskCreationError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    return JsonResponse({"id": str(task.id), "status": task.status}, status=201)


@require_http_methods(["GET"])
def task_detail(request, task_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error
    task = Task.objects.filter(owner=request.user, id=task_id).first()
    if task is None:
        return JsonResponse({"error": "Task not found."}, status=404)
    return JsonResponse(_serialize_task(task))


@require_http_methods(["GET"])
def task_messages(request, task_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error
    task = Task.objects.filter(owner=request.user, id=task_id).first()
    if task is None:
        return JsonResponse({"error": "Task not found."}, status=404)
    return JsonResponse(
        {
            "messages": [
                {
                    "id": message.id,
                    "created_at": message.created_at.isoformat(),
                    "text": message.text,
                    "progress": message.progress,
                }
                for message in task.messages.all()
            ]
        }
    )


@require_http_methods(["POST"])
def task_cancel(request, task_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error
    try:
        task = cancel_queued_task(task_id=str(task_id), owner=request.user)
    except TaskCancellationError as exc:
        if str(exc) == "Task not found.":
            return JsonResponse({"error": "Task not found."}, status=404)
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse(_serialize_task(task))
