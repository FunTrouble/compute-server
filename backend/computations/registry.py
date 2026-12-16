from __future__ import annotations

import time
from dataclasses import dataclass
from math import isqrt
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
        frame: Any = None,
        frame_step: int | None = None,
    ) -> bool:
        ...


Handler = Callable[
    [dict[str, Any], ComputationReporter, Any], dict[str, Any]
]
Validator = Callable[[dict[str, Any]], None]
CheckpointValidator = Callable[[dict[str, Any], Any], None]


SIERPINSKI_MAX_DEPTH = 20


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


def _validate_step_duration(parameters: dict[str, Any]) -> int:
    duration = parameters["step_duration_ms"]
    if (
        isinstance(duration, bool)
        or not isinstance(duration, int)
        or not 0 <= duration <= 10000
    ):
        raise ValueError(
            "parameters.step_duration_ms must be an integer from 0 to 10000."
        )
    return duration


def _validate_factorial(parameters: dict[str, Any]) -> None:
    expected = {"n", "step_duration_ms"}
    if set(parameters) != expected:
        raise ValueError("parameters must contain n and step_duration_ms fields.")
    n = parameters["n"]
    if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= 1000:
        raise ValueError("parameters.n must be an integer from 0 to 1000.")
    _validate_step_duration(parameters)


def _validate_factorial_checkpoint(parameters: dict[str, Any], checkpoint: Any) -> None:
    _validate_factorial(parameters)
    if not isinstance(checkpoint, dict) or set(checkpoint) != {"version", "n", "step", "value"}:
        raise ValueError("factorial checkpoint has an invalid shape.")
    if checkpoint["version"] != "1.0" or checkpoint["n"] != parameters["n"]:
        raise ValueError("factorial checkpoint version or n is incompatible.")
    step = checkpoint["step"]
    value = checkpoint["value"]
    if isinstance(step, bool) or not isinstance(step, int) or not 0 <= step <= parameters["n"]:
        raise ValueError("factorial checkpoint step is invalid.")
    if not isinstance(value, str) or not value.isdigit() or int(value) != _factorial_value(step):
        raise ValueError("factorial checkpoint value is invalid.")


def _factorial_value(step: int) -> int:
    value = 1
    for current in range(2, step + 1):
        value *= current
    return value


def _run_factorial(
    parameters: dict[str, Any], reporter: ComputationReporter, checkpoint: Any = None
) -> dict[str, Any]:
    _validate_factorial(parameters)
    n = parameters["n"]
    duration = parameters["step_duration_ms"]
    start_step = 0
    value = 1
    if checkpoint is not None:
        _validate_factorial_checkpoint(parameters, checkpoint)
        start_step = checkpoint["step"]
        value = int(checkpoint["value"])
    if n == 0 and start_step == 0:
        reporter.report(
            progress=100,
            message="Факториал 0! вычислен.",
            partial_result={"n": 0, "current": "1", "step": 0},
            checkpoint={"version": "1.0", "n": 0, "step": 0, "value": "1"},
            frame={"n": 0, "step": 0, "value": "1"},
            frame_step=0,
        )
    for step in range(start_step + 1, n + 1):
        if duration:
            time.sleep(duration / 1000)
        value *= step
        reporter.report(
            progress=round(step * 100 / max(1, n)),
            message=f"Факториал: шаг {step}/{n}.",
            partial_result={"n": n, "current": str(value), "step": step},
            checkpoint={"version": "1.0", "n": n, "step": step, "value": str(value)},
            frame={"n": n, "step": step, "value": str(value)},
            frame_step=step,
        )
    return {"n": n, "factorial": str(value)}


def _validate_prime(parameters: dict[str, Any]) -> None:
    expected = {"number", "step_duration_ms"}
    if set(parameters) != expected:
        raise ValueError("parameters must contain number and step_duration_ms fields.")
    number = parameters["number"]
    if isinstance(number, bool) or not isinstance(number, int) or not 0 <= number <= 10**12:
        raise ValueError("parameters.number must be an integer from 0 to 1000000000000.")
    _validate_step_duration(parameters)


def _validate_prime_checkpoint(parameters: dict[str, Any], checkpoint: Any) -> None:
    _validate_prime(parameters)
    expected = {"version", "number", "next_divisor", "last_divisor", "composite", "step"}
    if not isinstance(checkpoint, dict) or set(checkpoint) != expected:
        raise ValueError("prime checkpoint has an invalid shape.")
    if checkpoint["version"] != "1.0" or checkpoint["number"] != parameters["number"]:
        raise ValueError("prime checkpoint version or number is incompatible.")
    limit = isqrt(parameters["number"])
    for field in ("next_divisor", "last_divisor", "step"):
        value = checkpoint[field]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("prime checkpoint contains an invalid step.")
    if checkpoint["next_divisor"] > limit + 1 or checkpoint["last_divisor"] > limit:
        raise ValueError("prime checkpoint divisor is outside the search range.")
    if not isinstance(checkpoint["composite"], bool):
        raise ValueError("prime checkpoint composite flag is invalid.")


def _run_prime(
    parameters: dict[str, Any], reporter: ComputationReporter, checkpoint: Any = None
) -> dict[str, Any]:
    _validate_prime(parameters)
    number = parameters["number"]
    duration = parameters["step_duration_ms"]
    limit = isqrt(number)
    next_divisor = 2
    last_divisor = 0
    step = 0
    composite = False
    if checkpoint is not None:
        _validate_prime_checkpoint(parameters, checkpoint)
        next_divisor = checkpoint["next_divisor"]
        last_divisor = checkpoint["last_divisor"]
        step = checkpoint["step"]
        composite = checkpoint["composite"]
    if number < 2 or limit < 2:
        reporter.report(
            progress=100,
            message=f"Проверка числа {number} завершена.",
            partial_result={"number": number, "current_divisor": None, "checked_until": limit},
            checkpoint={"version": "1.0", "number": number, "next_divisor": limit + 1, "last_divisor": limit, "composite": number < 2, "step": step},
            frame={"number": number, "step": 0, "divisor": None, "divides": number < 2},
            frame_step=0,
        )
        return {"number": number, "is_prime": number >= 2, "divisor": None}
    if composite:
        return {"number": number, "is_prime": False, "divisor": last_divisor}
    denominator = max(1, limit - 1)
    for divisor in range(next_divisor, limit + 1):
        if duration:
            time.sleep(duration / 1000)
        step += 1
        divides = number % divisor == 0
        last_divisor = divisor
        next_divisor = divisor + 1
        composite = divides
        progress = 100 if divides else round((divisor - 1) * 100 / denominator)
        reporter.report(
            progress=progress,
            message=(
                f"Найден делитель {divisor}." if divides
                else f"Проверен делитель {divisor}."
            ),
            partial_result={"number": number, "current_divisor": divisor, "checked_until": divisor, "is_prime": False if divides else None},
            checkpoint={"version": "1.0", "number": number, "next_divisor": next_divisor, "last_divisor": last_divisor, "composite": composite, "step": step},
            frame={"number": number, "step": step, "divisor": divisor, "divides": divides},
            frame_step=step,
        )
        if divides:
            return {"number": number, "is_prime": False, "divisor": divisor}
    return {"number": number, "is_prime": True, "divisor": None}


def _validate_sierpinski(parameters: dict[str, Any]) -> None:
    expected = {"depth", "step_duration_ms"}
    if set(parameters) != expected:
        raise ValueError("parameters must contain depth and step_duration_ms fields.")
    depth = parameters["depth"]
    if (
        isinstance(depth, bool)
        or not isinstance(depth, int)
        or not 0 <= depth <= SIERPINSKI_MAX_DEPTH
    ):
        raise ValueError(
            "parameters.depth must be an integer from 0 to "
            f"{SIERPINSKI_MAX_DEPTH}."
        )
    _validate_step_duration(parameters)


def _validate_sierpinski_checkpoint(parameters: dict[str, Any], checkpoint: Any) -> None:
    _validate_sierpinski(parameters)
    if not isinstance(checkpoint, dict) or set(checkpoint) != {"version", "depth", "level"}:
        raise ValueError("sierpinski checkpoint has an invalid shape.")
    if checkpoint["version"] != "1.0" or checkpoint["depth"] != parameters["depth"]:
        raise ValueError("sierpinski checkpoint version or depth is incompatible.")
    level = checkpoint["level"]
    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= parameters["depth"]:
        raise ValueError("sierpinski checkpoint level is invalid.")


def _sierpinski_event(depth: int, level: int) -> dict[str, Any]:
    # The geometry is deterministic from these two integers; storing points or
    # a pixel matrix would make frame history grow exponentially.
    return {"version": "sierpinski-v1", "depth": depth, "level": level}


def _run_sierpinski(
    parameters: dict[str, Any], reporter: ComputationReporter, checkpoint: Any = None
) -> dict[str, Any]:
    _validate_sierpinski(parameters)
    depth = parameters["depth"]
    duration = parameters["step_duration_ms"]
    start_level = -1
    if checkpoint is not None:
        _validate_sierpinski_checkpoint(parameters, checkpoint)
        start_level = checkpoint["level"]
    for level in range(start_level + 1, depth + 1):
        if duration:
            time.sleep(duration / 1000)
        reporter.report(
            progress=round((level + 1) * 100 / (depth + 1)),
            message=f"Построен уровень {level}/{depth}.",
            partial_result={"depth": depth, "level": level},
            checkpoint={"version": "1.0", "depth": depth, "level": level},
            frame=_sierpinski_event(depth, level),
            frame_step=level,
        )
    return {"depth": depth, "levels": depth + 1, "triangle_count": 3**depth}


REGISTRY: dict[str, Computation] = {
    "square": Computation(version="1.0", validate=_validate_square, run=_run_square),
    "progress_test": Computation(
        version="1.0",
        validate=_validate_progress_test,
        run=_run_progress_test,
        supports_resume=True,
        validate_checkpoint=_validate_progress_checkpoint,
    ),
    "factorial": Computation(
        version="1.0",
        validate=_validate_factorial,
        run=_run_factorial,
        supports_resume=True,
        validate_checkpoint=_validate_factorial_checkpoint,
    ),
    "prime_check": Computation(
        version="1.0",
        validate=_validate_prime,
        run=_run_prime,
        supports_resume=True,
        validate_checkpoint=_validate_prime_checkpoint,
    ),
    "sierpinski": Computation(
        version="1.0",
        validate=_validate_sierpinski,
        run=_run_sierpinski,
        supports_resume=True,
        validate_checkpoint=_validate_sierpinski_checkpoint,
    ),
}


def get_computation(task_type: str) -> Computation | None:
    return REGISTRY.get(task_type)
