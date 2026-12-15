from __future__ import annotations

import ctypes
import json
import logging
import multiprocessing
import os
import signal
import time
from typing import Any

from .registry import ComputationReporter, get_computation

logger = logging.getLogger(__name__)


def _set_parent_death_signal() -> None:
    """Make a managed computation leave with its worker on Linux worker death."""

    if os.name != "posix":
        return
    try:
        libc = ctypes.CDLL(None)
        libc.prctl(1, signal.SIGTERM, 0, 0, 0)  # PR_SET_PDEATHSIG
    except (AttributeError, OSError):  # pragma: no cover - platform dependent
        logger.debug("Could not set a parent-death signal for computation process")


class _ProcessReporter:
    def __init__(self, sender):
        self.sender = sender

    def report(
        self,
        *,
        progress: int | None = None,
        message: str | None = None,
        partial_result: Any = None,
        checkpoint: Any = None,
        frame: Any = None,
        frame_step: int | None = None,
    ) -> bool:
        try:
            json.dumps(
                {
                    "progress": progress,
                    "message": message,
                    "partial_result": partial_result,
                    "checkpoint": checkpoint,
                    "frame": frame,
                    "frame_step": frame_step,
                },
                allow_nan=False,
            )
            event = {
                "kind": "event",
                "progress": progress,
                "message": message,
                "emitted_at": time.monotonic(),
            }
            if partial_result is not None:
                event["partial_result"] = partial_result
            if checkpoint is not None:
                event["checkpoint"] = checkpoint
            if frame is not None:
                event["frame"] = frame
            if frame_step is not None:
                event["frame_step"] = frame_step
            self.sender.send(event)
            return True
        except (BrokenPipeError, EOFError, OSError, TypeError, ValueError):
            return False


def _run_computation_process(task_type: str, parameters: dict[str, Any], checkpoint, sender):
    _set_parent_death_signal()
    try:
        computation = get_computation(task_type)
        if computation is None:
            raise ValueError(f"Unknown task type: {task_type}")
        result = computation.run(parameters, _ProcessReporter(sender), checkpoint)
        sender.send(
            {
                "kind": "result",
                "result": result,
                "completed_at": time.monotonic(),
            }
        )
    except BaseException as exc:
        try:
            sender.send(
                {
                    "kind": "error",
                    "error": str(exc),
                    "failed_at": time.monotonic(),
                }
            )
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        sender.close()


def _terminate_process(process: multiprocessing.Process) -> None:
    if not process.is_alive():
        process.join(timeout=0.2)
        return
    process.terminate()
    process.join(timeout=0.5)
    if process.is_alive():
        process.kill()
        process.join(timeout=1.0)
    if process.is_alive():  # pragma: no cover - defensive resource guard
        logger.error("Managed computation process %s did not exit", process.pid)


def _drain_messages(receiver, *, max_messages: int = 64) -> list[dict[str, Any]]:
    messages = []
    while len(messages) < max_messages and receiver.poll():
        try:
            messages.append(receiver.recv())
        except (EOFError, OSError):
            break
    return messages


def _run_with_time_limit(task, reporter, start_monotonic: float):
    """Run one bounded computation and return (kind, payload)."""

    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(False)
    process = context.Process(
        target=_run_computation_process,
        args=(task.task_type, task.parameters, task.checkpoint, sender),
        name=f"compute-{task.id}",
        daemon=True,
    )
    deadline = start_monotonic + task.time_limit_seconds
    process.start()
    sender.close()
    result_message = None
    error_message = None
    stopped_by_late_update = False
    timed_out = False

    def collect(messages: list[dict[str, Any]]) -> bool:
        """Persist bounded event batches without allowing a stream to starve the deadline."""

        nonlocal result_message, error_message, stopped_by_late_update, timed_out
        for message in messages:
            kind = message.get("kind")
            # Result/error messages carry the child's monotonic timestamp and
            # must still be observed after the deadline so the boundary is
            # decided by computation completion, not pipe observation delay.
            if kind == "result":
                result_message = message
                continue
            if kind == "error":
                error_message = message
                continue
            if time.monotonic() >= deadline:
                timed_out = True
                return False
            if kind == "event":
                report_kwargs = {
                    "progress": message.get("progress"),
                    "message": message.get("message"),
                }
                if "partial_result" in message:
                    report_kwargs["partial_result"] = message["partial_result"]
                if "checkpoint" in message:
                    report_kwargs["checkpoint"] = message["checkpoint"]
                if "frame" in message:
                    report_kwargs["frame"] = message["frame"]
                if "frame_step" in message:
                    report_kwargs["frame_step"] = message["frame_step"]
                if not reporter.report(**report_kwargs):
                    stopped_by_late_update = True
                    return False
        return True

    try:
        while process.is_alive():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                # The child may have sent a completed result just before the
                # deadline while still unwinding its interpreter. Accept that
                # result; observation latency must not turn a completed task
                # into a timeout.
                for message in _drain_messages(receiver):
                    if message.get("kind") == "result":
                        result_message = message
                    elif message.get("kind") == "error":
                        error_message = message
                timed_out = not (
                    result_message is not None
                    and result_message.get("completed_at", float("inf")) <= deadline
                ) and not (
                    error_message is not None
                    and error_message.get("failed_at", float("inf")) <= deadline
                )
                break
            if receiver.poll(min(0.05, remaining)):
                if not collect(_drain_messages(receiver)):
                    break

        if timed_out or stopped_by_late_update:
            _terminate_process(process)
        else:
            process.join(timeout=max(0.0, deadline - time.monotonic()))
            if process.is_alive():
                for message in _drain_messages(receiver):
                    if message.get("kind") == "result":
                        result_message = message
                    elif message.get("kind") == "error":
                        error_message = message
                timed_out = not (
                    result_message is not None
                    and result_message.get("completed_at", float("inf")) <= deadline
                ) and not (
                    error_message is not None
                    and error_message.get("failed_at", float("inf")) <= deadline
                )
                _terminate_process(process)

        if not timed_out and not stopped_by_late_update:
            collect(_drain_messages(receiver))
        else:
            for message in _drain_messages(receiver):
                if message.get("kind") == "result":
                    result_message = message
                elif message.get("kind") == "error":
                    error_message = message
    finally:
        receiver.close()
        if process.is_alive():
            _terminate_process(process)
        process.close()

    if result_message is not None and result_message.get("completed_at", float("inf")) > deadline:
        timed_out = True
    if (
        not timed_out
        and error_message is not None
        and error_message.get("failed_at", float("inf")) > deadline
    ):
        timed_out = True
    if timed_out:
        return "timed_out", None
    if stopped_by_late_update:
        return "stopped", None
    if result_message is not None and result_message.get("completed_at", float("inf")) <= deadline:
        return "completed", result_message.get("result")
    if error_message is not None:
        return "failed", error_message.get("error") or "Computation failed."
    return "failed", "Computation process exited without a result."


def dispatch_task(task_id: str, queue_job_id: int | None = None) -> None:
    """Claim, execute and persist one user Task without automatic retries."""

    from jobs.queue import consume_reservation
    from jobs.services import (
        claim_task_for_execution,
        complete_task,
        fail_task,
        timeout_task,
    )

    # Direct calls and Procrastinate calls use the same atomic one-time claim;
    # the latter additionally supplies the pre-reserved queue job id.
    task = claim_task_for_execution(task_id, queue_job_id=queue_job_id)
    if task is None:
        return

    computation = get_computation(task.task_type)
    reporter: ComputationReporter = DatabaseComputationReporter(str(task.id))
    start_monotonic = consume_reservation(str(task.id)) or time.monotonic()
    try:
        if computation is None:
            raise ValueError(f"Unknown task type: {task.task_type}")
        if task.time_limit_seconds is not None:
            outcome, payload = _run_with_time_limit(
                task, reporter, start_monotonic
            )
            if outcome == "timed_out":
                timeout_task(str(task.id), "Computation time budget exhausted.")
                return
            if outcome == "stopped":
                return
            if outcome == "failed":
                fail_task(str(task.id), payload or "Computation failed.")
                return
            result = payload
        else:
            result = computation.run(task.parameters, reporter, task.checkpoint)
    except Exception as exc:  # computation failures become user-visible Task failures
        logger.exception("Task %s failed", task_id)
        fail_task(task_id, str(exc))
        return

    # A recovery command may have marked this execution interrupted. The
    # conditional update makes a late result harmless and preserves history.
    complete_task(task_id, result)


class DatabaseComputationReporter:
    """Persist computation events through the jobs module's single interface."""

    def __init__(self, task_id: str):
        self.task_id = task_id

    def report(
        self,
        *,
        progress: int | None = None,
        message: str | None = None,
        partial_result: Any = None,
        checkpoint: Any = None,
        frame: Any = None,
        frame_step: int | None = None,
    ) -> bool:
        from jobs.services import UNSET, report_task_event

        # ``None`` means no new value in the reporter API. JSON state is only
        # replaced when a computation supplies a concrete JSON value.
        partial = partial_result if partial_result is not None else UNSET
        saved_checkpoint = checkpoint if checkpoint is not None else UNSET

        return report_task_event(
            task_id=self.task_id,
            progress=progress,
            message=message,
            partial_result=partial,
            checkpoint=saved_checkpoint,
            frame=frame if frame is not None else UNSET,
            frame_step=frame_step,
        )
