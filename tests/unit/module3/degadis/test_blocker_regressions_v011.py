from __future__ import annotations

import json
import math
from dataclasses import fields, replace

import numpy as np
import pytest

from modules.module3_dispersion.degadis.project_input import (
    DIAGNOSTIC_IMPLEMENTATION_VERSION,
    DiagnosticProjectInput,
    GasComponentInput,
    ProjectInputValidationError,
    fixed_v01_heavy_diagnostic_input,
)
from modules.module3_dispersion.degadis.properties import (
    PROPERTY_METHOD_VERSION,
    preprocess_single_phase,
)


@pytest.mark.parametrize(
    "value",
    [
        "false",
        "true",
        "0",
        "1",
        0,
        1,
        2,
        0.0,
        1.0,
        None,
        [],
        (),
        {},
        set(),
        np.bool_(False),
        np.bool_(True),
    ],
)
def test_from_dict_rejects_non_boolean_diagnostic_only(value: object) -> None:
    payload = fixed_v01_heavy_diagnostic_input().to_dict()
    payload["diagnostic_only"] = value
    with pytest.raises(ProjectInputValidationError) as caught:
        DiagnosticProjectInput.from_dict(payload)
    assert caught.value.to_dict() == {
        "code": "diagnostic_only_type_invalid",
        "field": "diagnostic_only",
        "message": "diagnostic_only must be a JSON/Python boolean; coercion from strings, numbers, null or containers is prohibited.",
        "category": "input_error",
    }


def test_json_and_python_booleans_keep_strict_meaning() -> None:
    payload = fixed_v01_heavy_diagnostic_input().to_dict()
    payload["diagnostic_only"] = True
    json_true = DiagnosticProjectInput.from_dict(json.loads(json.dumps(payload)))
    assert json_true.diagnostic_only is True
    assert preprocess_single_phase(json_true).eligible_for_degadis

    payload["diagnostic_only"] = False
    json_false = DiagnosticProjectInput.from_dict(json.loads(json.dumps(payload)))
    assert json_false.diagnostic_only is False
    ordinary = replace(
        json_false,
        wind_x_m_s=json_false.wind_speed_at_reference_height_m_s,
        wind_y_m_s=0.0,
        evaluation_height_m=0.0,
        domain_x_min_m=0.0,
        domain_x_max_m=100.0,
        domain_y_min_m=-50.0,
        domain_y_max_m=50.0,
        grid_dx_m=10.0,
        grid_dy_m=10.0,
    )
    assert preprocess_single_phase(ordinary).eligible_for_degadis

    python_true = replace(fixed_v01_heavy_diagnostic_input(), diagnostic_only=True)
    python_false = replace(ordinary, diagnostic_only=False)
    assert preprocess_single_phase(python_true).eligible_for_degadis
    assert preprocess_single_phase(python_false).eligible_for_degadis


def _direct_constructor_kwargs() -> dict[str, object]:
    project = fixed_v01_heavy_diagnostic_input()
    return {item.name: getattr(project, item.name) for item in fields(project)}


@pytest.mark.parametrize("value", [True, False])
def test_direct_dataclass_constructor_accepts_native_boolean(value: bool) -> None:
    kwargs = _direct_constructor_kwargs()
    kwargs["diagnostic_only"] = value
    project = DiagnosticProjectInput(**kwargs)  # type: ignore[arg-type]
    assert project.diagnostic_only is value


@pytest.mark.parametrize(
    "value",
    [
        "true",
        "false",
        0,
        1,
        0.0,
        1.0,
        None,
        [],
        (),
        {},
        set(),
        np.bool_(False),
        np.bool_(True),
    ],
)
def test_direct_dataclass_constructor_rejects_non_boolean_diagnostic_only(
    value: object,
) -> None:
    kwargs = _direct_constructor_kwargs()
    kwargs["diagnostic_only"] = value
    with pytest.raises(TypeError, match="^diagnostic_only must be a strict boolean$"):
        DiagnosticProjectInput(**kwargs)  # type: ignore[arg-type]


def test_dataclasses_replace_cannot_inject_non_boolean_diagnostic_only() -> None:
    with pytest.raises(TypeError, match="^diagnostic_only must be a strict boolean$"):
        replace(fixed_v01_heavy_diagnostic_input(), diagnostic_only="false")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value",
    ["true", "false", "0", "1", 0, 1, 0.0, 1.0, None, [], {}],
)
def test_json_from_dict_rejects_non_boolean_diagnostic_only(value: object) -> None:
    payload = fixed_v01_heavy_diagnostic_input().to_dict()
    payload["diagnostic_only"] = value
    decoded = json.loads(json.dumps(payload))
    with pytest.raises(ProjectInputValidationError) as caught:
        DiagnosticProjectInput.from_dict(decoded)
    assert caught.value.code == "diagnostic_only_type_invalid"
    assert caught.value.field == "diagnostic_only"


@pytest.mark.parametrize(
    "field,value",
    [
        ("experimental_density_ratio_min", math.nan),
        ("experimental_density_ratio_min", math.inf),
        ("experimental_density_ratio_min", -math.inf),
        ("experimental_density_ratio_min", True),
        ("experimental_density_ratio_min", False),
        ("experimental_density_ratio_min", "1.0"),
        ("experimental_density_ratio_min", 0.0),
        ("experimental_density_ratio_min", -1.0),
        ("experimental_near_dew_margin_pa", math.nan),
        ("experimental_near_dew_margin_pa", math.inf),
        ("experimental_near_dew_margin_pa", -math.inf),
        ("experimental_near_dew_margin_pa", True),
        ("experimental_near_dew_margin_pa", False),
        ("experimental_near_dew_margin_pa", "500"),
        ("experimental_near_dew_margin_pa", 0.0),
        ("experimental_near_dew_margin_pa", -1.0),
    ],
)
def test_invalid_thresholds_fail_closed_before_property_work(
    field: str,
    value: object,
) -> None:
    kwargs = {field: value}
    result = preprocess_single_phase(fixed_v01_heavy_diagnostic_input(), **kwargs)  # type: ignore[arg-type]
    assert result.status == "blocked"
    assert result.properties is None
    assert result.warnings == ()
    assert len(result.errors) == 1
    issue = result.errors[0].to_dict()
    assert issue["field"] == field
    assert issue["category"] == "input_error"
    expected_code = (
        "applicability_threshold_type_invalid"
        if isinstance(value, (str, bool))
        else "applicability_threshold_value_invalid"
    )
    assert issue["code"] == expected_code


def _registered_case(
    case_id: str,
    composition: tuple[tuple[str, float], ...],
    source_k: float,
    ambient_k: float,
    humidity_percent: float,
) -> DiagnosticProjectInput:
    return replace(
        fixed_v01_heavy_diagnostic_input(),
        case_id=case_id,
        components=tuple(GasComponentInput(key, value) for key, value in composition),
        source_temperature_k=source_k,
        ambient_temperature_k=ambient_k,
        surface_temperature_k=ambient_k,
        relative_humidity_percent=humidity_percent,
    )


def test_valid_threshold_does_not_add_light_gas_gate() -> None:
    light = _registered_case(
        "V02_EXISTING_TEST_GAS_LIGHT",
        (("CH4", 0.9), ("H2S", 0.1)),
        298.15,
        298.15,
        50.0,
    )
    result = preprocess_single_phase(light, experimental_density_ratio_min=1.0)
    assert result.status == "eligible"
    assert result.properties is not None
    assert result.properties.native_source_to_air_density_ratio < 1.0
    assert not result.errors


def test_valid_threshold_does_not_add_dew_margin_gate() -> None:
    near_dew = _registered_case(
        "V03_NEAR_WATER_DEW_BOUNDARY",
        (("CH4", 0.2), ("H2S", 0.8)),
        298.15,
        320.0,
        95.0,
    )
    result = preprocess_single_phase(
        near_dew,
        experimental_near_dew_margin_pa=500.0,
    )
    assert result.status == "eligible"
    assert result.properties is not None
    assert result.properties.minimum_reference_dew_margin_pa < 500.0
    assert not result.errors


def test_v011_version_markers_and_fixed_case_remain_valid() -> None:
    project = fixed_v01_heavy_diagnostic_input()
    result = preprocess_single_phase(project)
    assert DIAGNOSTIC_IMPLEMENTATION_VERSION == "degadis_diagnostic_v0.1.2"
    assert project.property_validation_version == "single_phase_property_validation_v0.1.1"
    assert PROPERTY_METHOD_VERSION == "single_gas_ideal_constcp_native_heat_v0.1.2"
    assert result.eligible_for_degadis
    assert result.properties is not None
    assert result.properties.native_source_to_air_density_ratio == pytest.approx(
        1.094960570688822,
        rel=0.0,
        abs=1.0e-15,
    )
