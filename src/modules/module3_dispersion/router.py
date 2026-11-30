"""Fail-closed Module 3 routing without modifying any model implementation.

The route key is the model version itself.  Each route accepts exactly one
input contract and, where required, exactly one explicit execution-options
type.  Model-specific results are retained unchanged in ``payload``.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
import math
from pathlib import Path
from typing import Any, Literal

from contracts.gaussian_transient_plume_input import (
    MODEL_VERSION as TRANSIENT_MODEL_VERSION,
    GaussianTransientPlumeInputSnapshot,
)
from contracts.m3_input import M3InputSnapshot

from .gaussian_transient_plume.dynamic_results import (
    IMPLEMENTATION_VERSION as TRANSIENT_IMPLEMENTATION_VERSION,
    DynamicRunCollection,
)
from .gaussian_transient_plume.dynamic_runner import collect_transient_plume_run
from .gaussian_transient_plume.resource_precheck import ResourceBudget
from .kernel import MODEL_VERSION as STEADY_MODEL_VERSION, run_dispersion
from .results import DispersionResult
from .degadis.project_input import (
    DIAGNOSTIC_IMPLEMENTATION_VERSION,
    DiagnosticProjectInput,
)
from .degadis.project_service import (
    ProjectDiagnosticRunResult,
    run_project_diagnostic_case,
)


DEGADIS_DIAGNOSTIC_MODE = "degadis_diagnostic_v0.1.2"
SUPPORTED_CALCULATION_MODES = (
    "gaussian_briggs_v1.1",
    "gaussian_transient_plume_v0.1",
    DEGADIS_DIAGNOSTIC_MODE,
)

RunStatus = Literal["succeeded", "failed", "blocked", "timed_out"]


class Module3RoutingError(ValueError):
    """Structured failure raised before an incompatible model can execute."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        calculation_mode: Any,
        expected: str | None = None,
        actual: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.calculation_mode = calculation_mode
        self.expected = expected
        self.actual = actual

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": str(self),
            "calculation_mode": self.calculation_mode,
            "expected": self.expected,
            "actual": self.actual,
        }


@dataclass(frozen=True, slots=True)
class TransientPlumeRunOptions:
    """Explicit guardrails required by the frozen dynamic collection entry."""

    resource_budget: ResourceBudget
    max_frames: int
    max_concentration_values: int

    def __post_init__(self) -> None:
        if type(self.resource_budget) is not ResourceBudget:
            raise TypeError("resource_budget must be exactly ResourceBudget")
        for name in ("max_frames", "max_concentration_values"):
            value = getattr(self, name)
            if type(value) is not int:
                raise TypeError(f"{name} must be a strict integer")
            if value <= 0:
                raise ValueError(f"{name} must be positive")


@dataclass(frozen=True, slots=True)
class DegadisDiagnosticRunOptions:
    """All local official-EXE dependencies; no implicit path fallback."""

    native_input_path: str | Path
    executable_directory: str | Path
    er1_path: str | Path
    er2_path: str | Path
    workspace_base: str | Path | None = None
    artifact_root: str | Path | None = None
    timeout_seconds: float = 60.0

    def __post_init__(self) -> None:
        for name in (
            "native_input_path",
            "executable_directory",
            "er1_path",
            "er2_path",
        ):
            if not isinstance(getattr(self, name), (str, Path)):
                raise TypeError(f"{name} must be a path string or Path")
        for name in ("workspace_base", "artifact_root"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, (str, Path)):
                raise TypeError(f"{name} must be null, a path string, or Path")
        if type(self.timeout_seconds) not in (int, float):
            raise TypeError("timeout_seconds must be a strict real number")
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0.0:
            raise ValueError("timeout_seconds must be finite and positive")


@dataclass(frozen=True, slots=True)
class Module3RunResult:
    """Only the five deliberately common result concerns."""

    run_status: RunStatus
    model_version: str
    warnings: tuple[str, ...]
    traceability: tuple[tuple[str, str], ...]
    payload: DispersionResult | DynamicRunCollection | ProjectDiagnosticRunResult


def _require_exact(value: Any, expected: type, mode: str, *, role: str) -> None:
    if type(value) is not expected:
        raise Module3RoutingError(
            f"{role}_type_mismatch",
            f"{mode} requires exactly {expected.__name__} for {role}.",
            calculation_mode=mode,
            expected=expected.__name__,
            actual=type(value).__name__,
        )


def _unique_codes(values: Any) -> tuple[str, ...]:
    result: list[str] = []
    for item in values:
        code = item if type(item) is str else getattr(item, "code", None)
        if type(code) is str and code not in result:
            result.append(code)
    return tuple(result)


def _trace(**values: Any) -> tuple[tuple[str, str], ...]:
    return tuple((key, str(value)) for key, value in values.items() if value is not None)


def _steady(model_input: M3InputSnapshot, progress_callback=None) -> Module3RunResult:
    if STEADY_MODEL_VERSION != SUPPORTED_CALCULATION_MODES[0]:
        raise Module3RoutingError(
            "model_version_configuration_error",
            "The steady implementation version no longer matches its route.",
            calculation_mode=SUPPORTED_CALCULATION_MODES[0],
        )
    payload = run_dispersion(model_input, progress_callback=progress_callback)
    return Module3RunResult(
        run_status=payload.run_status,
        model_version=payload.model_version,
        warnings=_unique_codes(payload.warnings),
        traceability=_trace(
            snapshot_id=payload.snapshot_id,
            scenario_id=payload.scenario_id,
            input_schema_version=payload.input_schema_version,
            run_id=payload.run_id,
        ),
        payload=payload,
    )


def _transient(
    model_input: GaussianTransientPlumeInputSnapshot,
    options: TransientPlumeRunOptions,
    progress_callback=None,
    cancel_check=None,
) -> Module3RunResult:
    if TRANSIENT_MODEL_VERSION != SUPPORTED_CALCULATION_MODES[1]:
        raise Module3RoutingError(
            "model_version_configuration_error",
            "The transient-plume implementation version no longer matches its route.",
            calculation_mode=SUPPORTED_CALCULATION_MODES[1],
        )
    payload = collect_transient_plume_run(
        model_input,
        max_frames=options.max_frames,
        max_concentration_values=options.max_concentration_values,
        resource_budget=options.resource_budget,
        progress_callback=progress_callback,
    )
    return Module3RunResult(
        run_status="succeeded",
        model_version=payload.summary.model_version,
        warnings=_unique_codes(payload.summary.warning_codes),
        traceability=_trace(
            snapshot_id=payload.summary.snapshot_id,
            input_schema_version=payload.summary.input_schema_version,
            implementation_revision=TRANSIENT_IMPLEMENTATION_VERSION,
        ),
        payload=payload,
    )


def _degadis(
    model_input: DiagnosticProjectInput,
    options: DegadisDiagnosticRunOptions,
    cancel_check=None,
) -> Module3RunResult:
    if DIAGNOSTIC_IMPLEMENTATION_VERSION != DEGADIS_DIAGNOSTIC_MODE:
        raise Module3RoutingError(
            "model_version_configuration_error",
            "The DEGADIS diagnostic implementation version no longer matches its route.",
            calculation_mode=DEGADIS_DIAGNOSTIC_MODE,
        )
    payload = run_project_diagnostic_case(
        model_input,
        native_input_path=options.native_input_path,
        executable_directory=options.executable_directory,
        er1_path=options.er1_path,
        er2_path=options.er2_path,
        workspace_base=options.workspace_base,
        artifact_root=options.artifact_root,
        timeout_seconds=float(options.timeout_seconds),
        **({"cancel_check":cancel_check} if cancel_check else {}),
    )
    status_map: dict[str, RunStatus] = {
        "succeeded": "succeeded",
        "failed": "failed",
        "blocked": "blocked",
        "unverified": "blocked",
        "timed_out": "timed_out",
    }
    if payload.status not in status_map:
        raise Module3RoutingError(
            "model_status_unknown",
            "The DEGADIS diagnostic service returned an unknown status.",
            calculation_mode=DEGADIS_DIAGNOSTIC_MODE,
            expected=", ".join(status_map),
            actual=payload.status,
        )
    execution_warnings = payload.execution.warnings if payload.execution else ()
    warnings = _unique_codes((*payload.preprocessing.warnings, *execution_warnings))
    return Module3RunResult(
        run_status=status_map[payload.status],
        model_version=DIAGNOSTIC_IMPLEMENTATION_VERSION,
        warnings=warnings,
        traceability=_trace(
            case_id=model_input.case_id,
            trace_id=model_input.trace_id,
            workflow_version=payload.workflow_version,
            solver_version=(payload.execution.solver_version if payload.execution else None),
            run_id=(payload.execution.run_id if payload.execution else None),
        ),
        payload=payload,
    )


def route_module3(
    calculation_mode: str,
    model_input: M3InputSnapshot | GaussianTransientPlumeInputSnapshot | DiagnosticProjectInput,
    *,
    execution_options: TransientPlumeRunOptions | DegadisDiagnosticRunOptions | None = None,
    progress_callback=None,
    cancel_check=None,
) -> Module3RunResult:
    """Strictly dispatch one Module 3 model, with no fallback route."""

    if type(calculation_mode) is not str:
        raise Module3RoutingError(
            "calculation_mode_type_invalid",
            "calculation_mode must be a strict string.",
            calculation_mode=calculation_mode,
            expected="str",
            actual=type(calculation_mode).__name__,
        )
    if calculation_mode not in SUPPORTED_CALCULATION_MODES:
        raise Module3RoutingError(
            "calculation_mode_unknown",
            "Unknown calculation_mode; no model was executed.",
            calculation_mode=calculation_mode,
            expected=", ".join(SUPPORTED_CALCULATION_MODES),
            actual=calculation_mode,
        )

    if calculation_mode == SUPPORTED_CALCULATION_MODES[0]:
        _require_exact(model_input, M3InputSnapshot, calculation_mode, role="input")
        if execution_options is not None:
            raise Module3RoutingError(
                "execution_options_not_allowed",
                "The steady Gaussian route does not accept execution options.",
                calculation_mode=calculation_mode,
                expected="None",
                actual=type(execution_options).__name__,
            )
        return _steady(model_input, progress_callback=progress_callback)

    if calculation_mode == SUPPORTED_CALCULATION_MODES[1]:
        _require_exact(
            model_input, GaussianTransientPlumeInputSnapshot, calculation_mode, role="input"
        )
        _require_exact(
            execution_options, TransientPlumeRunOptions, calculation_mode, role="execution_options"
        )
        return _transient(model_input, execution_options, progress_callback=progress_callback)

    _require_exact(model_input, DiagnosticProjectInput, calculation_mode, role="input")
    _require_exact(
        execution_options, DegadisDiagnosticRunOptions, calculation_mode, role="execution_options"
    )
    return _degadis(model_input, execution_options, cancel_check)


assert tuple(field.name for field in fields(Module3RunResult)) == (
    "run_status",
    "model_version",
    "warnings",
    "traceability",
    "payload",
)


__all__ = [
    "DEGADIS_DIAGNOSTIC_MODE",
    "SUPPORTED_CALCULATION_MODES",
    "DegadisDiagnosticRunOptions",
    "Module3RoutingError",
    "Module3RunResult",
    "TransientPlumeRunOptions",
    "route_module3",
]
