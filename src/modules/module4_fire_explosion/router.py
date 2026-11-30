"""Strict, fail-closed routing for Module 4 consequence models.

The router performs dispatch only.  Model-specific physics and result contracts
remain in the existing jet-fire, fireball, and VCE implementations.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Literal

from .contracts import (
    FireballInputSnapshot,
    FireballResult,
    JetFireInputSnapshot,
    JetFireResult,
    VceInputSnapshot,
    VceResult,
)
from .errors import Module4CalculationError
from .fireball import calculate_fireball
from .jet_fire import calculate_jet_fire
from .tno import load_formal_tno_dataset
from .vce import calculate_vce


Module4ModelType = Literal["jet_fire", "fireball", "vce"]
SUPPORTED_MODEL_TYPES: tuple[Module4ModelType, ...] = (
    "jet_fire",
    "fireball",
    "vce",
)


class Module4RoutingError(Module4CalculationError):
    """Structured failure raised before an incompatible model can execute."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        model_type: Any,
        expected: str | None = None,
        actual: str | None = None,
    ) -> None:
        field = "model_type" if code.startswith("model_type_") else "model_input"
        super().__init__(code, field, message)
        self.model_type = model_type
        self.expected = expected
        self.actual = actual

    def as_dict(self) -> dict[str, Any]:
        return {
            **super().as_dict(),
            "model_type": self.model_type,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass(frozen=True, slots=True)
class Module4RunResult:
    """Lightweight common envelope retaining the model-specific payload."""

    scenario_id: str
    model_type: Module4ModelType
    calculation_status: Literal["success"]
    input_schema_version: str
    model_version: str
    warnings: tuple[str, ...]
    traceability: tuple[tuple[str, str], ...]
    payload: JetFireResult | FireballResult | VceResult


def _require_exact(value: Any, expected: type, model_type: str) -> None:
    if type(value) is not expected:
        raise Module4RoutingError(
            "input_contract_mismatch",
            f"{model_type} requires exactly {expected.__name__}.",
            model_type=model_type,
            expected=expected.__name__,
            actual=type(value).__name__,
        )


def _trace(**values: Any) -> tuple[tuple[str, str], ...]:
    return tuple((key, str(value)) for key, value in values.items() if value is not None)


def _envelope(
    model_type: Module4ModelType,
    model_input: JetFireInputSnapshot | FireballInputSnapshot | VceInputSnapshot,
    payload: JetFireResult | FireballResult | VceResult,
    *,
    extra_trace: tuple[tuple[str, str], ...] = (),
) -> Module4RunResult:
    return Module4RunResult(
        scenario_id=payload.scenario_id,
        model_type=model_type,
        calculation_status=payload.calculation_status,
        input_schema_version=model_input.input_schema_version,
        model_version=payload.model_version,
        warnings=(('完整组分物性适配；经验火灾公式适用性与手工热物性仍需工程复核。',)
                  if getattr(model_input,'fuel_composition',None) is not None else ()),
        traceability=(
            *_trace(
                scenario_id=payload.scenario_id,
                source_x_m=model_input.source_x_m,
                source_y_m=model_input.source_y_m,
                source_z_m=model_input.source_z_m,
            ),
            *extra_trace,
        ),
        payload=payload,
    )


def route_module4(
    model_type: str,
    model_input: JetFireInputSnapshot | FireballInputSnapshot | VceInputSnapshot,
) -> Module4RunResult:
    """Dispatch exactly one Module 4 model with no inference or fallback."""

    if type(model_type) is not str:
        raise Module4RoutingError(
            "model_type_type_invalid",
            "model_type must be a strict string.",
            model_type=model_type,
            expected="str",
            actual=type(model_type).__name__,
        )
    if model_type not in SUPPORTED_MODEL_TYPES:
        raise Module4RoutingError(
            "model_type_unknown",
            "Unknown model_type; no Module 4 model was executed.",
            model_type=model_type,
            expected=", ".join(SUPPORTED_MODEL_TYPES),
            actual=model_type,
        )

    if model_type == "jet_fire":
        _require_exact(model_input, JetFireInputSnapshot, model_type)
        payload = calculate_jet_fire(model_input)
        return _envelope(
            "jet_fire",
            model_input,
            payload,
            extra_trace=_trace(
                jet_direction=model_input.jet_direction,
                jet_azimuth_deg_clockwise_from_positive_y=(
                    model_input.jet_azimuth_deg_clockwise_from_positive_y
                ),
            ),
        )

    if model_type == "fireball":
        _require_exact(model_input, FireballInputSnapshot, model_type)
        return _envelope("fireball", model_input, calculate_fireball(model_input))

    _require_exact(model_input, VceInputSnapshot, model_type)
    dataset = load_formal_tno_dataset()
    payload = calculate_vce(model_input, dataset)
    return _envelope(
        "vce",
        model_input,
        payload,
        extra_trace=_trace(
            explosion_source_id=model_input.explosion_source_id,
            tno_dataset_version=payload.tno_dataset_version,
        ),
    )


assert tuple(field.name for field in fields(Module4RunResult)) == (
    "scenario_id",
    "model_type",
    "calculation_status",
    "input_schema_version",
    "model_version",
    "warnings",
    "traceability",
    "payload",
)


__all__ = [
    "Module4ModelType",
    "Module4RoutingError",
    "Module4RunResult",
    "SUPPORTED_MODEL_TYPES",
    "route_module4",
]
