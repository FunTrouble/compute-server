from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol


class ComputationReporter(Protocol):
    """The worker-to-computation channel for progress and saved state."""

    def report(
        self,
        *,
        progress: int | None = None,
        message: str | None = None,
        partial_result: Any = None,
        checkpoint: Any = None,
    ) -> bool:
        ...


Handler = Callable[
    [dict[str, Any], ComputationReporter, Any], dict[str, Any]
]
Validator = Callable[[dict[str, Any]], None]
CheckpointValidator = Callable[[dict[str, Any], Any], None]


@dataclass(frozen=True)
class Computation:
    version: str
    validate: Validator
    run: Handler
    supports_resume: bool = False
    validate_checkpoint: CheckpointValidator | None = None


def _validate_square(parameters: dict[str, Any]) -> None:
    if set(parameters) != {"value"}:
        raise ValueError("parameters must contain only the integer value field.")
    value = parameters["value"]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("parameters.value must be an integer.")


def _run_square(
    parameters: dict[str, Any], reporter: ComputationReporter, checkpoint: Any = None
) -> dict[str, Any]:
    _validate_square(parameters)
    value = parameters["value"]
    reporter.report(progress=100, message="Square calculation completed.")
    return {"value": value, "square": value * value}


def _validate_progress_test(parameters: dict[str, Any]) -> None:
    expected = {"steps", "step_duration_ms", "fail_at"}
    if set(parameters) != expected:
        raise ValueError(
            "parameters must contain steps, step_duration_ms and fail_at fields."
        )
    steps = parameters["steps"]
    duration = parameters["step_duration_ms"]
    fail_at = parameters["fail_at"]
    if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= 100:
        raise ValueError("parameters.steps must be an integer from 1 to 100.")
    if (
        isinstance(duration, bool)
        or not isinstance(duration, int)
        or not 0 <= duration <= 10000
    ):
        raise ValueError(
            "parameters.step_duration_ms must be an integer from 0 to 10000."
        )
    if fail_at is not None and (
        isinstance(fail_at, bool)
        or not isinstance(fail_at, int)
        or not 1 <= fail_at <= steps
    ):
        raise ValueError("parameters.fail_at must be null or a valid step number.")


def _run_progress_test(
    parameters: dict[str, Any], reporter: ComputationReporter, checkpoint: Any = None
) -> dict[str, Any]:
    _validate_progress_test(parameters)
    steps = parameters["steps"]
    duration = parameters["step_duration_ms"]
    fail_at = parameters["fail_at"]
    start_step = 0
    if checkpoint is not None:
        _validate_progress_checkpoint(parameters, checkpoint)
        start_step = checkpoint["step"]
    for step in range(start_step + 1, steps + 1):
        if duration:
            time.sleep(duration / 1000)
        progress = round(step * 100 / steps)
        reporter.report(
            progress=progress,
            message=f"Completed step {step}/{steps}.",
            partial_result={"completed_steps": step},
            checkpoint={"version": "1.0", "step": step},
        )
        if fail_at == step:
            raise RuntimeError(f"Controlled failure at step {step}.")
    return {"steps": steps, "completed": True}


def _validate_progress_checkpoint(
    parameters: dict[str, Any], checkpoint: Any
) -> None:
    if not isinstance(checkpoint, dict) or set(checkpoint) != {"version", "step"}:
        raise ValueError("progress_test checkpoint has an invalid shape.")
    if checkpoint["version"] != "1.0":
        raise ValueError("progress_test checkpoint version is incompatible.")
    step = checkpoint["step"]
    if isinstance(step, bool) or not isinstance(step, int) or not 1 <= step <= parameters["steps"]:
        raise ValueError("progress_test checkpoint step is invalid.")


REGISTRY: dict[str, Computation] = {
    "square": Computation(version="1.0", validate=_validate_square, run=_run_square),
    "progress_test": Computation(
        version="1.0",
        validate=_validate_progress_test,
        run=_run_progress_test,
        supports_resume=True,
        validate_checkpoint=_validate_progress_checkpoint,
    ),
}


def get_computation(task_type: str) -> Computation | None:
    return REGISTRY.get(task_type)
