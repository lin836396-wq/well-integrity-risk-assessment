"""Structured result types for the experimental DEGADIS executable adapter."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class ExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True)
class ExecutionIssue:
    code: str
    message: str
    stage: str


@dataclass(frozen=True)
class ProcessExecution:
    stage: str
    command: tuple[str, ...]
    status: ExecutionStatus
    started_at: str
    finished_at: str
    duration_seconds: float
    exit_code: int | None
    timed_out: bool
    trap_found: bool
    stdout_path: str
    stderr_path: str
    required_outputs: dict[str, bool]


@dataclass(frozen=True)
class DegadisProfileRow:
    row_index: int
    native_line_number: int
    distance_m: float
    centerline_mole_fraction: float
    mass_concentration_kg_m3: float
    mixture_density_kg_m3: float
    gamma: float | None
    temperature_k: float
    core_half_width_m: float
    sz_m: float
    sy_m: float
    lower_threshold_half_width_m: float | None
    upper_threshold_half_width_m: float | None
    native_tokens: dict[str, str]
    native_half_quantum: dict[str, float]
    raw_line: str


@dataclass(frozen=True)
class ParsedProfile:
    fields: tuple[str, ...]
    units: dict[str, str]
    rows: tuple[DegadisProfileRow, ...]
    integrated_mass_between_thresholds_kg: float
    integrated_mass_above_lower_threshold_kg: float
    integral_native_tokens: dict[str, str]
    integral_native_half_quantum: dict[str, float]


@dataclass(frozen=True)
class DegadisExecutionResult:
    run_id: str
    solver_id: str
    solver_version: str
    adapter_version: str
    execution_status: ExecutionStatus
    executable_hashes: dict[str, str]
    started_at: str
    finished_at: str
    input_file_hashes: dict[str, str]
    raw_artifact_paths: dict[str, str]
    warnings: tuple[ExecutionIssue, ...] = field(default_factory=tuple)
    errors: tuple[ExecutionIssue, ...] = field(default_factory=tuple)
    parsed_profile: ParsedProfile | None = None
    process_executions: tuple[ProcessExecution, ...] = field(default_factory=tuple)
    execution_workspace: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.execution_status is ExecutionStatus.SUCCEEDED

    def to_dict(self) -> dict[str, Any]:
        return _json_ready(asdict(self))


def _json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, (ExecutionStatus, StrEnum)):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    return value
