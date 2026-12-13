from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


Handler = Callable[[dict[str, Any]], dict[str, Any]]
Validator = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class Computation:
    version: str
    validate: Validator
    run: Handler


def _validate_square(parameters: dict[str, Any]) -> None:
    if set(parameters) != {"value"}:
        raise ValueError("parameters must contain only the integer value field.")
    value = parameters["value"]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("parameters.value must be an integer.")


def _run_square(parameters: dict[str, Any]) -> dict[str, Any]:
    _validate_square(parameters)
    value = parameters["value"]
    return {"value": value, "square": value * value}


REGISTRY: dict[str, Computation] = {
    "square": Computation(version="1.0", validate=_validate_square, run=_run_square),
}


def get_computation(task_type: str) -> Computation | None:
    return REGISTRY.get(task_type)
