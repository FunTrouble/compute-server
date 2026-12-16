from __future__ import annotations

import json
from json import JSONDecodeError
from typing import Any

from django.http import HttpResponse
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from computations.registry import get_computation

from .models import Task, TaskFrame
from .services import (
    TaskCancellationError,
    TaskCreationError,
    TaskDeletionError,
    TaskLimitExceeded,
    TaskResumeError,
    cancel_queued_task,
    create_task,
    delete_task,
    resume_unavailable_reason,
    resume_task,
    validate_frame_interval,
    validate_time_limit,
)


def _authentication_required(request):
    if not request.user.is_authenticated or not request.user.is_active:
        return JsonResponse({"error": "Authentication required."}, status=401)
    return None


def _serialize_task(task: Task) -> dict[str, Any]:
    computation = get_computation(task.task_type)
    can_resume = False
    resume_reason = resume_unavailable_reason(task)
    if (
        computation is not None
        and computation.supports_resume
        and task.module_version == computation.version
        and task.checkpoint is not None
        and computation.validate_checkpoint is not None
    ):
        if resume_reason is None:
            can_resume = task.status in Task.RESUMABLE_STATUSES
    return {
        "id": str(task.id),
        "name": task.name,
        "task_type": task.task_type,
        "module_version": task.module_version,
        "parameters": task.parameters,
        "status": task.status,
        "progress": task.progress,
        "result": task.result,
        "partial_result": task.partial_result,
        "checkpoint": task.checkpoint,
        "checkpoint_updated_at": (
            task.checkpoint_updated_at.isoformat()
            if task.checkpoint_updated_at
            else None
        ),
        "error": task.error,
        "time_limit_seconds": task.time_limit_seconds,
        "frame_interval": task.frame_interval,
        "frame_count": task.frames.count(),
        "overtake_count": task.overtake_count,
        "parent_task": str(task.parent_task_id) if task.parent_task_id else None,
        "resumed_tasks": [str(task_id) for task_id in task.resumed_tasks.values_list("id", flat=True)],
        "can_resume": can_resume,
        "resume_reason": resume_reason,
        "created_at": task.created_at.isoformat(),
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
    }


def _validate_payload(
    payload: Any,
) -> tuple[
    str | None,
    dict[str, Any] | None,
    int | None,
    int | None,
    str,
    str | None,
]:
    if not isinstance(payload, dict):
        return None, None, None, None, "", "JSON body must be an object."

    task_type = payload.get("task_type")
    parameters = payload.get("parameters")
    if not isinstance(task_type, str) or not task_type:
        return None, None, None, None, "", "task_type must be a non-empty string."
    computation = get_computation(task_type)
    if computation is None:
        return None, None, None, None, "", "Unknown task_type."
    if not isinstance(parameters, dict):
        return None, None, None, None, "", "parameters must be a JSON object."

    try:
        computation.validate(parameters)
    except ValueError as exc:
        return None, None, None, None, "", str(exc)
    try:
        time_limit_seconds = validate_time_limit(payload.get("time_limit_seconds"))
    except ValueError as exc:
        return None, None, None, None, "", str(exc)
    try:
        frame_interval = validate_frame_interval(payload.get("frame_interval"))
    except ValueError as exc:
        return None, None, None, None, "", str(exc)
    name = payload.get("name", "")
    if not isinstance(name, str) or len(name) > 200:
        return None, None, None, None, "", "name must be a string of no more than 200 characters."
    return task_type, parameters, time_limit_seconds, frame_interval, name, None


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

    task_type, parameters, time_limit_seconds, frame_interval, name, error = _validate_payload(payload)
    if error:
        return JsonResponse({"error": error}, status=400)

    try:
        task = create_task(
            owner=request.user,
            name=name,
            task_type=task_type,
            parameters=parameters,
            time_limit_seconds=time_limit_seconds,
            frame_interval=frame_interval,
        )
    except TaskLimitExceeded as exc:
        return JsonResponse({"error": str(exc), "code": f"{exc.scope}_limit"}, status=429)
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


def _serialize_frame(frame):
    return {
        "id": frame.id,
        "step": frame.step,
        "saved_at": frame.saved_at.isoformat(),
        "data": frame.data,
    }


@require_http_methods(["GET"])
def task_frames(request, task_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error
    task = Task.objects.filter(owner=request.user, id=task_id).first()
    if task is None:
        return JsonResponse({"error": "Task not found."}, status=404)
    frames = task.frames.all()
    return JsonResponse(
        {
            "task_id": str(task.id),
            "frames": [_serialize_frame(frame) for frame in frames],
            "count": frames.count(),
        }
    )


@require_http_methods(["GET"])
def task_frame_detail(request, task_id, frame_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error
    saved = TaskFrame.objects.filter(
        id=frame_id, task_id=task_id, task__owner=request.user
    ).first()
    if saved is None:
        return JsonResponse({"error": "Frame not found."}, status=404)
    return JsonResponse(_serialize_frame(saved))


@require_http_methods(["GET"])
def task_result_download(request, task_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error
    task = Task.objects.filter(owner=request.user, id=task_id).first()
    if task is None:
        return JsonResponse({"error": "Task not found."}, status=404)
    content = json.dumps(task.result, ensure_ascii=False, indent=2, allow_nan=False)
    response = HttpResponse(content, content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="task-{task.id}.json"'
    return response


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


@require_http_methods(["POST"])
def task_resume(request, task_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error

    task = Task.objects.filter(owner=request.user, id=task_id).first()
    if task is None:
        return JsonResponse({"error": "Task not found."}, status=404)
    if request.body:
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, JSONDecodeError):
            return JsonResponse({"error": "Request body must contain valid JSON."}, status=400)
    else:
        payload = {}
    if not isinstance(payload, dict):
        return JsonResponse({"error": "JSON body must be an object."}, status=400)
    try:
        time_limit_seconds = validate_time_limit(payload.get("time_limit_seconds"))
        resumed = resume_task(
            parent=task,
            owner=request.user,
            time_limit_seconds=time_limit_seconds,
        )
    except TaskResumeError as exc:
        if str(exc) == "Task not found.":
            return JsonResponse({"error": "Task not found."}, status=404)
        return JsonResponse({"error": str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except TaskLimitExceeded as exc:
        return JsonResponse({"error": str(exc), "code": f"{exc.scope}_limit"}, status=429)
    except TaskCreationError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    return JsonResponse(
        {"id": str(resumed.id), "status": resumed.status, "parent_task": str(task.id)},
        status=201,
    )


@require_http_methods(["POST"])
def task_delete(request, task_id):
    authentication_error = _authentication_required(request)
    if authentication_error:
        return authentication_error
    try:
        delete_task(task_id=str(task_id), owner=request.user)
    except TaskDeletionError as exc:
        if str(exc) == "Task not found.":
            return JsonResponse({"error": "Task not found."}, status=404)
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse({"id": str(task_id), "deleted": True})
