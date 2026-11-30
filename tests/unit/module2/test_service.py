from __future__ import annotations

import json
from datetime import datetime

import pytest

from contracts import M3InputSnapshot
from modules.module2_scenario import Module2ValidationError, build_snapshot, validate_scenario


def _codes(error: Module2ValidationError) -> set[str]:
    return {item.code for item in error.report.errors}


def test_snapshot_serialization_round_trip_and_immutable(standard_data: dict[str, object]) -> None:
    snapshot, report = build_snapshot(
        standard_data,
        snapshot_id="SNAP-TEST-0001",
        validated_at=datetime.fromisoformat("2026-09-08T09:00:00+08:00"),
    )
    restored = M3InputSnapshot.model_validate_json(snapshot.to_json())
    assert restored == snapshot
    assert report.can_snapshot
    assert [item.component_id for item in snapshot.components] == ["CH4", "H2S"]
    with pytest.raises(Exception):
        snapshot.release_rate_kg_s = 2.0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        (lambda data: data.pop("release_rate_kg_s"), "input_error"),
        (lambda data: data.__setitem__("wind_x_m_s", float("nan")), "input_error"),
        (lambda data: data.__setitem__("stability_class", "G"), "enum_error"),
        (lambda data: data["coordinate_system"].__setitem__("length_unit", "km"), "input_error"),
        (lambda data: data.__setitem__("release_rate_kg_s", "1.0"), "input_error"),
    ],
)
def test_required_finite_enum_unit_and_json_type_validation(
    standard_data: dict[str, object], mutation: object, expected_code: str
) -> None:
    mutation(standard_data)  # type: ignore[operator]
    with pytest.raises(Module2ValidationError) as captured:
        build_snapshot(standard_data)
    assert expected_code in _codes(captured.value)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda data: data["components"].append(dict(data["components"][0])),
        lambda data: data["components"][0].__setitem__("molar_mass_kg_mol", 0.0),
        lambda data: data["components"][0].__setitem__("mole_fraction", 0.89),
    ],
)
def test_composition_validation(standard_data: dict[str, object], mutation: object) -> None:
    mutation(standard_data)  # type: ignore[operator]
    with pytest.raises(Module2ValidationError) as captured:
        build_snapshot(standard_data)
    assert "composition_error" in _codes(captured.value)


def test_zero_wind_is_blocking(standard_data: dict[str, object]) -> None:
    standard_data["wind_x_m_s"] = 0.0
    standard_data["wind_y_m_s"] = 0.0
    with pytest.raises(Module2ValidationError) as captured:
        build_snapshot(standard_data)
    assert "model_not_applicable" in _codes(captured.value)


def test_low_wind_requires_confirmation_and_is_preserved(standard_data: dict[str, object]) -> None:
    standard_data["wind_x_m_s"] = 0.3
    _, report = validate_scenario(standard_data)
    assert report.is_valid
    assert not report.can_snapshot
    assert [warning.code for warning in report.warnings] == ["low_wind_warning"]
    with pytest.raises(Module2ValidationError):
        build_snapshot(standard_data)

    standard_data["confirmed_warning_codes"] = ["low_wind_warning"]
    snapshot, confirmed_report = build_snapshot(standard_data)
    assert confirmed_report.can_snapshot
    assert snapshot.confirmed_warning_codes == ("low_wind_warning",)


def test_components_and_audit_arrays_are_canonicalized(standard_data: dict[str, object]) -> None:
    standard_data["components"].reverse()
    standard_data["confirmed_warning_codes"] = ["z_warning", "a_warning", "z_warning"]
    standard_data["source_data_versions"].reverse()
    snapshot, _ = build_snapshot(standard_data)
    assert [item.component_id for item in snapshot.components] == ["CH4", "H2S"]
    assert snapshot.confirmed_warning_codes == ("a_warning", "z_warning")
    assert [item.source_type for item in snapshot.source_data_versions] == [
        "coordinate_system",
        "gas_mixture",
    ]


def test_source_outside_domain_is_blocking(standard_data: dict[str, object]) -> None:
    standard_data["domain_x_min_m"] = 1.0
    with pytest.raises(Module2ValidationError) as captured:
        build_snapshot(standard_data)
    assert "source_outside_domain" in _codes(captured.value)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda data: data.__setitem__("domain_x_max_m", data["domain_x_min_m"]),
        lambda data: data.__setitem__("grid_dx_m", 0.0),
        lambda data: data.__setitem__("grid_dy_m", -1.0),
    ],
)
def test_invalid_domain_or_sampling_interval(
    standard_data: dict[str, object], mutation: object
) -> None:
    mutation(standard_data)  # type: ignore[operator]
    with pytest.raises(Module2ValidationError) as captured:
        build_snapshot(standard_data)
    assert "grid_definition_error" in _codes(captured.value)


def test_grid_size_resource_limit(standard_data: dict[str, object]) -> None:
    standard_data.update(
        {
            "domain_x_min_m": 0.0,
            "domain_x_max_m": 2000.0,
            "domain_y_min_m": 0.0,
            "domain_y_max_m": 1000.0,
            "grid_dx_m": 1.0,
            "grid_dy_m": 1.0,
        }
    )
    with pytest.raises(Module2ValidationError) as captured:
        build_snapshot(standard_data)
    assert "grid_size_limit" in _codes(captured.value)


def test_grid_size_exact_resource_limit_is_allowed(standard_data: dict[str, object]) -> None:
    standard_data.update(
        {
            "domain_x_min_m": 0.0,
            "domain_x_max_m": 1999.0,
            "domain_y_min_m": 0.0,
            "domain_y_max_m": 999.0,
            "grid_dx_m": 1.0,
            "grid_dy_m": 1.0,
        }
    )

    _, report = validate_scenario(standard_data)

    assert report.can_snapshot
    assert report.derived_preview is not None
    assert report.derived_preview.estimated_nx == 2000
    assert report.derived_preview.estimated_ny == 1000
    assert report.derived_preview.estimated_grid_points == 2_000_000


def test_module2_never_infers_missing_release_rate(standard_data: dict[str, object]) -> None:
    standard_data.pop("release_rate_kg_s")
    standard_data["source_orifice_diameter_m"] = 0.02
    with pytest.raises(Module2ValidationError) as captured:
        build_snapshot(standard_data)
    assert "input_error" in _codes(captured.value)
    assert "release_rate_kg_s" in json.dumps(captured.value.report.as_dict())
