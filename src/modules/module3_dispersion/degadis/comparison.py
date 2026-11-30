"""Printed-precision-aware comparison of native DEGADIS profiles."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from .results import ParsedProfile


@dataclass(frozen=True)
class ComparisonDetail:
    row: int | None
    field: str
    reference: float
    candidate: float
    absolute_error: float
    relative_error: float
    print_tolerance: float
    passed: bool


PROFILE_FIELDS = (
    "distance_m",
    "centerline_mole_fraction",
    "mass_concentration_kg_m3",
    "mixture_density_kg_m3",
    "gamma",
    "temperature_k",
    "core_half_width_m",
    "sz_m",
    "sy_m",
    "lower_threshold_half_width_m",
    "upper_threshold_half_width_m",
)


def _detail(
    *,
    row: int | None,
    field: str,
    reference: float,
    candidate: float,
    tolerance: float,
) -> ComparisonDetail:
    absolute = abs(candidate - reference)
    relative = (
        absolute / abs(reference)
        if reference != 0.0
        else (0.0 if candidate == 0.0 else math.inf)
    )
    return ComparisonDetail(
        row=row,
        field=field,
        reference=reference,
        candidate=candidate,
        absolute_error=absolute,
        relative_error=relative,
        print_tolerance=tolerance,
        passed=absolute <= tolerance + 1.0e-15,
    )


def compare_profiles(reference: ParsedProfile, candidate: ParsedProfile) -> dict[str, object]:
    if len(reference.rows) != len(candidate.rows):
        raise ValueError(
            f"Profile row count differs: {len(reference.rows)} != {len(candidate.rows)}"
        )
    details: list[ComparisonDetail] = []
    for ref_row, got_row in zip(reference.rows, candidate.rows):
        for field in PROFILE_FIELDS:
            ref_value = getattr(ref_row, field)
            got_value = getattr(got_row, field)
            if ref_value is None or got_value is None:
                if ref_value is not None or got_value is not None:
                    raise ValueError(
                        f"Native null mismatch at row {ref_row.row_index}, field {field}."
                    )
                continue
            tolerance = max(
                ref_row.native_half_quantum[field],
                got_row.native_half_quantum[field],
            )
            details.append(
                _detail(
                    row=ref_row.row_index,
                    field=field,
                    reference=ref_value,
                    candidate=got_value,
                    tolerance=tolerance,
                )
            )

    integral_fields = (
        "integrated_mass_between_thresholds_kg",
        "integrated_mass_above_lower_threshold_kg",
    )
    for field in integral_fields:
        details.append(
            _detail(
                row=None,
                field=field,
                reference=getattr(reference, field),
                candidate=getattr(candidate, field),
                tolerance=max(
                    reference.integral_native_half_quantum[field],
                    candidate.integral_native_half_quantum[field],
                ),
            )
        )

    field_names = PROFILE_FIELDS + integral_fields
    field_statistics: dict[str, dict[str, object]] = {}
    for field in field_names:
        matching = [detail for detail in details if detail.field == field]
        field_statistics[field] = {
            "compared": len(matching),
            "max_absolute_error": max((item.absolute_error for item in matching), default=0.0),
            "max_relative_error": max((item.relative_error for item in matching), default=0.0),
            "all_within_print_tolerance": all(item.passed for item in matching),
        }
    return {
        "profile_rows": len(reference.rows),
        "logical_fields": len(field_names),
        "numeric_values_compared": len(details),
        "max_absolute_error": max(item.absolute_error for item in details),
        "max_relative_error": max(item.relative_error for item in details),
        "all_within_field_print_tolerance": all(item.passed for item in details),
        "field_statistics": field_statistics,
        "details": [asdict(item) for item in details],
    }
