from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from modules.module3_dispersion.degadis.native_input import (
    PFRACV_COMPATIBILITY_PLACEHOLDER,
    PWC_NO_PREMIXED_AIR,
    map_project_to_native,
    parse_native_input,
    render_native_input,
    validate_native_input,
    write_native_input,
)
from modules.module3_dispersion.degadis.project_input import (
    DiagnosticProjectInput,
    fixed_v01_heavy_diagnostic_input,
)
from modules.module3_dispersion.degadis.properties import preprocess_single_phase


def _native():
    project = fixed_v01_heavy_diagnostic_input()
    return project, preprocess_single_phase(project)


def test_pfracv_cannot_be_supplied_as_project_phase_control() -> None:
    data = fixed_v01_heavy_diagnostic_input().to_dict()
    data["PFRACV"] = 0.0
    with pytest.raises(ValueError, match="Reserved native fields"):
        DiagnosticProjectInput.from_dict(data)


def test_native_mapping_keeps_pwc_separate_from_internal_composition() -> None:
    project, properties = _native()
    native = map_project_to_native(project, properties)
    assert all(row.pfracv == PFRACV_COMPATIBILITY_PLACEHOLDER == 1.0 for row in native.source_rows)
    assert all(row.pwc == PWC_NO_PREMIXED_AIR == 1.0 for row in native.source_rows)
    assert properties.properties.component_mass_fractions["CH4"] != native.source_rows[0].pwc
    assert native.relhum_percent == 0.0
    assert native.humid_kg_water_per_kg_dry_air > 0.0
    assert native.ambient_pressure_atm == 1.0
    assert (native.isofl, native.ihtfl, native.iwtfl) == (0, 1, 0)
    assert native.wind_speed_m_s == 6.5
    assert native.wind_reference_height_m == 8.0
    assert native.roughness_length_m == 2.05e-4
    assert native.stability_index == 3
    assert native.averaging_time_s == 10.0
    assert all(row.release_rate_kg_s == 130.0 for row in native.source_rows[:2])
    assert all(row.radius_m == 22.1 for row in native.source_rows[:2])


def test_native_serialization_is_byte_deterministic_and_round_trips() -> None:
    project, properties = _native()
    native = map_project_to_native(project, properties)
    first = render_native_input(native)
    second = render_native_input(native)
    assert first == second
    parsed = parse_native_input(first)
    assert parsed["ambient"][3] == 0.0
    assert parsed["ambient"][2] > 0.0
    assert parsed["source_count"] == 4
    assert all(row[3] == 1.0 and row[5] == 1.0 for row in parsed["source_rows"])
    checks = validate_native_input(first, native)
    assert all(item.passed for item in checks)


def test_same_input_file_content_is_reused_without_overwrite(tmp_path: Path) -> None:
    project, properties = _native()
    native = map_project_to_native(project, properties)
    path = tmp_path / "dgdiag1.inp"
    first_hash, first_checks = write_native_input(path, native)
    before = path.read_bytes()
    second_hash, second_checks = write_native_input(path, native)
    assert path.read_bytes() == before
    assert first_hash == second_hash
    assert first_checks == second_checks


def test_native_mapping_accepts_a_valid_nonregistered_state() -> None:
    project = replace(fixed_v01_heavy_diagnostic_input(), source_temperature_k=301.0)
    result = preprocess_single_phase(project)
    assert result.eligible_for_degadis
    native = map_project_to_native(project, result)
    assert native.source_rows[0].temperature_k == 301.0
