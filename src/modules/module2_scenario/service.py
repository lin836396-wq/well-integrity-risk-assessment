from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping
from uuid import uuid4

from pydantic import ValidationError

from common.grid import deterministic_grid_axis
from common.issues import ContractIssue, issues_from_pydantic
from contracts.m3_input import (
    INPUT_SCHEMA_VERSION,
    LOW_WIND_THRESHOLD_M_S,
    MAX_GRID_POINTS,
    MOLE_FRACTION_TOLERANCE,
    M3InputSnapshot,
    ScenarioInput,
)

from .scenario import Module2Scenario


@dataclass(frozen=True, slots=True)
class DerivedPreview:
    wind_speed_m_s: float | None
    estimated_nx: int | None
    estimated_ny: int | None
    estimated_grid_points: int | None

    def as_dict(self) -> dict[str, object]:
        return {
            "wind_speed_m_s": self.wind_speed_m_s,
            "estimated_nx": self.estimated_nx,
            "estimated_ny": self.estimated_ny,
            "estimated_grid_points": self.estimated_grid_points,
        }


def _issue_as_application_dict(issue: ContractIssue) -> dict[str, object]:
    return {
        "code": issue.code,
        "field": issue.field,
        "message": issue.message,
        "severity": issue.level,
        "suggested_action": issue.suggestion,
        "requires_confirmation": issue.requires_confirmation,
    }


@dataclass(frozen=True, slots=True)
class ValidationReport:
    is_valid: bool
    can_snapshot: bool
    errors: tuple[ContractIssue, ...]
    warnings: tuple[ContractIssue, ...]
    confirmed_warning_codes: tuple[str, ...]
    derived_preview: DerivedPreview

    def as_dict(self) -> dict[str, object]:
        return {
            "is_valid": self.is_valid,
            "can_snapshot": self.can_snapshot,
            "errors": [_issue_as_application_dict(item) for item in self.errors],
            "warnings": [_issue_as_application_dict(item) for item in self.warnings],
            "confirmed_warning_codes": list(self.confirmed_warning_codes),
            "derived_preview": self.derived_preview.as_dict(),
        }


class Module2ValidationError(ValueError):
    def __init__(self, report: ValidationReport):
        self.report = report
        if report.errors:
            summary = "; ".join(f"{item.code}:{item.field}" for item in report.errors)
        else:
            summary = "required warnings have not been confirmed"
        super().__init__(summary)


_SUGGESTIONS = {
    "input_error": "Provide the required value using the documented JSON type.",
    "release_rate_error": "Provide a known positive mass leak rate in kg/s.",
    "range_error": "Use a value inside the range defined by the interface contract.",
    "enum_error": "Use only the documented stability and surface-category values.",
    "composition_error": "Provide unique components, positive molar masses, and mole fractions summing to one.",
    "model_not_applicable": "Provide a non-zero effective horizontal wind vector.",
    "source_outside_domain": "Expand or move the calculation domain so it contains the source point.",
    "grid_definition_error": "Use increasing domain bounds and positive sampling intervals.",
    "grid_size_limit": "Increase sampling intervals or reduce the trial calculation domain.",
    "low_wind_warning": "Confirm the documented low-wind warning before calculation.",
}


def _make_issue(
    code: str,
    field: str,
    message: str,
    *,
    level: str = "error",
    requires_confirmation: bool = False,
) -> ContractIssue:
    return ContractIssue(
        code=code,
        field=field,
        message=message,
        suggestion=_SUGGESTIONS.get(code, _SUGGESTIONS["input_error"]),
        level=level,
        requires_confirmation=requires_confirmation,
    )


def _append_unique(target: list[ContractIssue], issue: ContractIssue) -> None:
    key = (issue.code, issue.field)
    if all((existing.code, existing.field) != key for existing in target):
        target.append(issue)


def _finite_number(data: Mapping[str, Any], field: str) -> float | None:
    value = data.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _normalised_confirmed_codes(data: Mapping[str, Any]) -> tuple[str, ...]:
    raw = data.get("confirmed_warning_codes", ())
    if not isinstance(raw, (list, tuple)):
        return ()
    if any(not isinstance(code, str) or not code.strip() for code in raw):
        return ()
    return tuple(sorted({code.strip() for code in raw}))


def _derive_preview(data: Mapping[str, Any]) -> DerivedPreview:
    wind_x = _finite_number(data, "wind_x_m_s")
    wind_y = _finite_number(data, "wind_y_m_s")
    wind_speed = math.hypot(wind_x, wind_y) if wind_x is not None and wind_y is not None else None

    x_min = _finite_number(data, "domain_x_min_m")
    x_max = _finite_number(data, "domain_x_max_m")
    dx = _finite_number(data, "grid_dx_m")
    y_min = _finite_number(data, "domain_y_min_m")
    y_max = _finite_number(data, "domain_y_max_m")
    dy = _finite_number(data, "grid_dy_m")

    nx = None
    if x_min is not None and x_max is not None and dx is not None and x_min < x_max and dx > 0.0:
        nx = deterministic_grid_axis(x_min, x_max, dx).count
    ny = None
    if y_min is not None and y_max is not None and dy is not None and y_min < y_max and dy > 0.0:
        ny = deterministic_grid_axis(y_min, y_max, dy).count
    points = nx * ny if nx is not None and ny is not None else None
    return DerivedPreview(
        wind_speed_m_s=wind_speed,
        estimated_nx=nx,
        estimated_ny=ny,
        estimated_grid_points=points,
    )


def _collect_range_and_grid_issues(data: Mapping[str, Any], errors: list[ContractIssue]) -> None:
    release_rate = _finite_number(data, "release_rate_kg_s")
    if release_rate is not None and release_rate <= 0.0:
        _append_unique(
            errors,
            _make_issue(
                "release_rate_error",
                "release_rate_kg_s",
                "Mass leak rate must be greater than zero kg/s.",
            ),
        )

    range_rules = (
        ("source_height_m", lambda value: value < 0.0, "Source height must be at least zero metres."),
        ("eval_height_m", lambda value: value < 0.0, "Evaluation height must be at least zero metres."),
        (
            "wind_reference_height_m",
            lambda value: value <= 0.0,
            "Wind reference height must be greater than zero metres.",
        ),
        (
            "ambient_temperature_k",
            lambda value: value <= 0.0,
            "Ambient temperature must be greater than zero kelvin.",
        ),
        (
            "ambient_pressure_pa",
            lambda value: value <= 0.0,
            "Ambient absolute pressure must be greater than zero pascals.",
        ),
    )
    for field, invalid, message in range_rules:
        value = _finite_number(data, field)
        if value is not None and invalid(value):
            _append_unique(errors, _make_issue("range_error", field, message))

    x_min = _finite_number(data, "domain_x_min_m")
    x_max = _finite_number(data, "domain_x_max_m")
    y_min = _finite_number(data, "domain_y_min_m")
    y_max = _finite_number(data, "domain_y_max_m")
    dx = _finite_number(data, "grid_dx_m")
    dy = _finite_number(data, "grid_dy_m")

    valid_x_range = x_min is not None and x_max is not None and x_min < x_max
    valid_y_range = y_min is not None and y_max is not None and y_min < y_max
    if x_min is not None and x_max is not None and not valid_x_range:
        _append_unique(
            errors,
            _make_issue(
                "grid_definition_error",
                "domain_x_min_m/domain_x_max_m",
                "X-domain minimum must be less than its maximum.",
            ),
        )
    if y_min is not None and y_max is not None and not valid_y_range:
        _append_unique(
            errors,
            _make_issue(
                "grid_definition_error",
                "domain_y_min_m/domain_y_max_m",
                "Y-domain minimum must be less than its maximum.",
            ),
        )
    if dx is not None and dx <= 0.0:
        _append_unique(
            errors,
            _make_issue("grid_definition_error", "grid_dx_m", "X sampling interval must be positive."),
        )
    if dy is not None and dy <= 0.0:
        _append_unique(
            errors,
            _make_issue("grid_definition_error", "grid_dy_m", "Y sampling interval must be positive."),
        )

    source_x = _finite_number(data, "source_x_m")
    source_y = _finite_number(data, "source_y_m")
    if (
        source_x is not None
        and source_y is not None
        and valid_x_range
        and valid_y_range
        and not (x_min <= source_x <= x_max and y_min <= source_y <= y_max)
    ):
        _append_unique(
            errors,
            _make_issue(
                "source_outside_domain",
                "source_coordinates",
                "The source point must lie inside the V1.1 calculation domain.",
            ),
        )


def _collect_composition_issues(data: Mapping[str, Any], errors: list[ContractIssue]) -> None:
    components = data.get("components")
    if not isinstance(components, (list, tuple)) or not components:
        return
    component_ids: list[str] = []
    mole_fractions: list[float] = []
    all_mole_fractions_valid = True
    for component in components:
        if not isinstance(component, Mapping):
            all_mole_fractions_valid = False
            continue
        component_id = component.get("component_id")
        if isinstance(component_id, str) and component_id.strip():
            component_ids.append(component_id.strip())
        mole_fraction = component.get("mole_fraction")
        if isinstance(mole_fraction, bool) or not isinstance(mole_fraction, (int, float)):
            all_mole_fractions_valid = False
        else:
            value = float(mole_fraction)
            if math.isfinite(value) and 0.0 <= value <= 1.0:
                mole_fractions.append(value)
            else:
                all_mole_fractions_valid = False
    if len(component_ids) != len(set(component_ids)):
        _append_unique(
            errors,
            _make_issue("composition_error", "components", "component_id values must be unique."),
        )
    if all_mole_fractions_valid and len(mole_fractions) == len(components):
        if abs(math.fsum(mole_fractions) - 1.0) > MOLE_FRACTION_TOLERANCE:
            _append_unique(
                errors,
                _make_issue(
                    "composition_error",
                    "components[].mole_fraction",
                    "Component mole fractions must sum to one within 1e-6.",
                ),
            )


def _source_version_records(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    versions = data.get("source_data_versions")
    if not isinstance(versions, (list, tuple)):
        return []
    return [record for record in versions if isinstance(record, Mapping)]


def _collect_source_version_issues(data: Mapping[str, Any], errors: list[ContractIssue]) -> None:
    records = _source_version_records(data)
    keys: list[tuple[str, str]] = []
    for record in records:
        source_type = record.get("source_type")
        record_id = record.get("record_id")
        if isinstance(source_type, str) and source_type.strip() and isinstance(record_id, str) and record_id.strip():
            keys.append((source_type.strip(), record_id.strip()))
    if len(keys) != len(set(keys)):
        _append_unique(
            errors,
            _make_issue(
                "input_error",
                "source_data_versions",
                "Source version records must have unique source_type and record_id pairs.",
            ),
        )

    coordinate = data.get("coordinate_system")
    coordinate_id = coordinate.get("coordinate_system_id") if isinstance(coordinate, Mapping) else None
    coordinate_matches = [
        record
        for record in records
        if record.get("source_type") == "coordinate_system" and record.get("record_id") == coordinate_id
    ]
    if isinstance(coordinate_id, str) and coordinate_id.strip() and not coordinate_matches:
        _append_unique(
            errors,
            _make_issue(
                "input_error",
                "source_data_versions.coordinate_system",
                "Coordinate-system source record does not match coordinate_system.coordinate_system_id.",
            ),
        )

    gas_id = data.get("gas_mixture_id")
    gas_version = data.get("gas_mixture_version")
    gas_matches = [
        record
        for record in records
        if record.get("source_type") == "gas_mixture"
        and record.get("record_id") == gas_id
        and record.get("version") == gas_version
    ]
    if (
        isinstance(gas_id, str)
        and gas_id.strip()
        and isinstance(gas_version, str)
        and gas_version.strip()
        and not gas_matches
    ):
        _append_unique(
            errors,
            _make_issue(
                "input_error",
                "source_data_versions.gas_mixture",
                "Gas-mixture source record does not match gas_mixture_id and gas_mixture_version.",
            ),
        )


def _collect_wind_and_size_issues(
    data: Mapping[str, Any],
    preview: DerivedPreview,
    errors: list[ContractIssue],
    warnings: list[ContractIssue],
) -> None:
    if preview.wind_speed_m_s == 0.0:
        _append_unique(
            errors,
            _make_issue(
                "model_not_applicable",
                "wind_x_m_s/wind_y_m_s",
                "Steady plume calculation requires a non-zero horizontal wind vector.",
            ),
        )
    elif preview.wind_speed_m_s is not None and preview.wind_speed_m_s < LOW_WIND_THRESHOLD_M_S:
        _append_unique(
            warnings,
            _make_issue(
                "low_wind_warning",
                "wind_x_m_s/wind_y_m_s",
                "The trial model is being used below the V1.1 low-wind warning threshold.",
                level="warning",
                requires_confirmation=True,
            ),
        )
    if preview.estimated_grid_points is not None and preview.estimated_grid_points > MAX_GRID_POINTS:
        _append_unique(
            errors,
            _make_issue(
                "grid_size_limit",
                "calculation_grid",
                "Trial grid exceeds the 2,000,000-point resource limit.",
            ),
        )


def _validate_contract_payload(data: Mapping[str, Any]) -> tuple[ScenarioInput | None, ValidationReport]:
    errors: list[ContractIssue] = []
    warnings: list[ContractIssue] = []
    scenario: ScenarioInput | None = None
    try:
        scenario = ScenarioInput.model_validate(data)
    except ValidationError as exc:
        raw_errors = exc.errors(include_url=False)
        converted = issues_from_pydantic(exc)
        for raw, issue in zip(raw_errors, converted):
            if raw.get("loc"):
                _append_unique(errors, issue)

    preview = _derive_preview(data)
    _collect_range_and_grid_issues(data, errors)
    _collect_composition_issues(data, errors)
    _collect_source_version_issues(data, errors)
    _collect_wind_and_size_issues(data, preview, errors, warnings)

    confirmed = _normalised_confirmed_codes(data)
    pending_confirmation = any(
        warning.requires_confirmation and warning.code not in confirmed for warning in warnings
    )
    is_valid = not errors
    report = ValidationReport(
        is_valid=is_valid,
        can_snapshot=is_valid and not pending_confirmation,
        errors=tuple(errors),
        warnings=tuple(warnings),
        confirmed_warning_codes=confirmed,
        derived_preview=preview,
    )
    return scenario if is_valid else None, report


def validate_scenario(
    data: Mapping[str, Any] | ScenarioInput,
) -> tuple[ScenarioInput | None, ValidationReport]:
    payload = data.model_dump(mode="python") if isinstance(data, ScenarioInput) else dict(data)
    return _validate_contract_payload(payload)


def _validate_module2_scenario(
    scenario_record: Module2Scenario,
) -> tuple[ScenarioInput | None, ValidationReport]:
    from .model_adapters import project_wind
    payload, wind_errors = project_wind(scenario_record, scenario_record.snapshot_input_payload())
    scenario, report = _validate_contract_payload(payload)
    metadata_errors = [*report.errors, *wind_errors]
    if not isinstance(scenario_record.scenario_name, str) or not scenario_record.scenario_name.strip():
        _append_unique(
            metadata_errors,
            _make_issue("input_error", "scenario_name", "Scenario name is required."),
        )
    if scenario_record.scenario_description is not None and not isinstance(
        scenario_record.scenario_description, str
    ):
        _append_unique(
            metadata_errors,
            _make_issue(
                "input_error",
                "scenario_description",
                "Scenario description must be text or null.",
            ),
        )
    is_valid = not metadata_errors
    final_report = ValidationReport(
        is_valid=is_valid,
        can_snapshot=is_valid and report.can_snapshot,
        errors=tuple(metadata_errors),
        warnings=report.warnings,
        confirmed_warning_codes=report.confirmed_warning_codes,
        derived_preview=report.derived_preview,
    )
    return scenario if is_valid else None, final_report


def validate_module2_scenario(scenario_record: Module2Scenario) -> ValidationReport:
    from .model_adapters import prepare_model_input
    return prepare_model_input(scenario_record)[1]


def build_snapshot(
    data: Mapping[str, Any] | ScenarioInput | Module2Scenario,
    *,
    snapshot_id: str | None = None,
    validated_at: datetime | None = None,
) -> tuple[M3InputSnapshot, ValidationReport]:
    if isinstance(data, Module2Scenario):
        # The legacy builder remains steady-only; use build_model_input for dispatch.
        data = Module2Scenario.model_validate(data.model_dump(mode="python"))
        scenario, report = _validate_module2_scenario(data)
    else:
        scenario, report = validate_scenario(data)
    if scenario is None or not report.can_snapshot:
        raise Module2ValidationError(report)

    timestamp = validated_at or datetime.now().astimezone()
    payload = scenario.model_dump(mode="json")
    payload.update(
        {
            "input_schema_version": INPUT_SCHEMA_VERSION,
            "snapshot_id": snapshot_id or f"SNAP-{uuid4().hex.upper()}",
            "validated_at": timestamp.isoformat(),
        }
    )
    try:
        snapshot = M3InputSnapshot.model_validate(payload)
    except ValidationError as exc:
        final_report = ValidationReport(
            is_valid=False,
            can_snapshot=False,
            errors=issues_from_pydantic(exc),
            warnings=report.warnings,
            confirmed_warning_codes=report.confirmed_warning_codes,
            derived_preview=report.derived_preview,
        )
        raise Module2ValidationError(final_report) from exc
    return snapshot, report
