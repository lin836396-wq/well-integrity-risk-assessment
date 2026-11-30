from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from modules.module2_scenario import build_snapshot
from modules.module3_dispersion import gaussian_mixture_concentration, run_dispersion
from modules.module3_dispersion.kernel import transform_to_wind_coordinates


PROJECT_ROOT = Path(__file__).resolve().parents[4]
APPROVED_CHECKPOINT_PATH = (
    PROJECT_ROOT
    / "03_基础与测试数据"
    / "03_模块3验证算例"
    / "expected_checkpoint_1000_0.json"
)


def _independent_gaussian_concentration(
    *,
    release_rate_kg_s: float,
    wind_speed_m_s: float,
    sigma_y_m: float,
    sigma_z_m: float,
    y_crosswind_m: float,
    eval_height_m: float,
    source_height_m: float,
) -> tuple[float, float, float]:
    crosswind_term = math.exp(
        -(y_crosswind_m**2) / (2.0 * sigma_y_m**2)
    )
    direct_vertical_term = math.exp(
        -((eval_height_m - source_height_m) ** 2) / (2.0 * sigma_z_m**2)
    )
    reflected_vertical_term = math.exp(
        -((eval_height_m + source_height_m) ** 2) / (2.0 * sigma_z_m**2)
    )
    concentration = (
        release_rate_kg_s
        / (2.0 * math.pi * wind_speed_m_s * sigma_y_m * sigma_z_m)
        * crosswind_term
        * (direct_vertical_term + reflected_vertical_term)
    )
    return concentration, direct_vertical_term, reflected_vertical_term


def _independent_open_country_d_sigma(x_downwind_m: float) -> tuple[float, float]:
    sigma_y_m = (
        0.08
        * x_downwind_m
        * (1.0 + 0.0001 * x_downwind_m) ** -0.5
    )
    sigma_z_m = (
        0.06
        * x_downwind_m
        * (1.0 + 0.0015 * x_downwind_m) ** -0.5
    )
    return sigma_y_m, sigma_z_m


@pytest.mark.parametrize(
    ("x_global_m", "y_global_m", "expected_crosswind_m"),
    [
        (320.0, 660.0, 100.0),
        (480.0, 540.0, -100.0),
    ],
    ids=["positive-crosswind", "negative-crosswind"],
)
def test_coordinate_rotation_preserves_nonzero_crosswind_sign(
    x_global_m: float,
    y_global_m: float,
    expected_crosswind_m: float,
) -> None:
    x_downwind, y_crosswind, wind_speed = transform_to_wind_coordinates(
        np.asarray([x_global_m]),
        np.asarray([y_global_m]),
        source_x_m=100.0,
        source_y_m=200.0,
        wind_x_m_s=3.0,
        wind_y_m_s=4.0,
    )

    assert wind_speed == pytest.approx(5.0, rel=0.0, abs=0.0)
    assert x_downwind[0] == pytest.approx(500.0, rel=1.0e-15)
    assert y_crosswind[0] == pytest.approx(expected_crosswind_m, rel=1.0e-15)
    assert y_crosswind[0] != 0.0
    assert math.copysign(1.0, float(y_crosswind[0])) == math.copysign(
        1.0, expected_crosswind_m
    )


def test_ground_reflection_uses_both_nondegenerate_vertical_terms() -> None:
    release_rate_kg_s = 2.4
    wind_speed_m_s = 4.5
    sigma_y_m = 30.0
    sigma_z_m = 20.0
    y_crosswind_m = 7.0
    eval_height_m = 12.0
    source_height_m = 5.0

    expected, direct_term, reflected_term = _independent_gaussian_concentration(
        release_rate_kg_s=release_rate_kg_s,
        wind_speed_m_s=wind_speed_m_s,
        sigma_y_m=sigma_y_m,
        sigma_z_m=sigma_z_m,
        y_crosswind_m=y_crosswind_m,
        eval_height_m=eval_height_m,
        source_height_m=source_height_m,
    )
    actual = gaussian_mixture_concentration(
        release_rate_kg_s=release_rate_kg_s,
        wind_speed_m_s=wind_speed_m_s,
        sigma_y_m=np.asarray([sigma_y_m]),
        sigma_z_m=np.asarray([sigma_z_m]),
        y_crosswind_m=np.asarray([y_crosswind_m]),
        eval_height_m=eval_height_m,
        effective_source_height_m=source_height_m,
    )[0]

    assert direct_term > 0.0
    assert reflected_term > 0.0
    assert direct_term != pytest.approx(reflected_term, rel=1.0e-12)
    assert actual == pytest.approx(expected, rel=1.0e-14)

    common_factor = (
        release_rate_kg_s
        / (2.0 * math.pi * wind_speed_m_s * sigma_y_m * sigma_z_m)
        * math.exp(-(y_crosswind_m**2) / (2.0 * sigma_y_m**2))
    )
    assert actual != pytest.approx(common_factor * direct_term, rel=1.0e-12)
    assert actual != pytest.approx(common_factor * reflected_term, rel=1.0e-12)


def test_evaluation_height_changes_result_and_matches_full_formula(
    standard_data: dict[str, object],
) -> None:
    source_height_m = 20.0
    eval_heights_m = (5.0, 50.0)
    x_global_m = 1000.0
    y_global_m = 50.0
    expected_values: list[float] = []
    actual_values: list[float] = []

    for index, eval_height_m in enumerate(eval_heights_m):
        scenario = dict(standard_data)
        scenario["source_height_m"] = source_height_m
        scenario["eval_height_m"] = eval_height_m
        snapshot, _ = build_snapshot(
            scenario,
            snapshot_id=f"SNAP-EVAL-HEIGHT-{index + 1}",
        )
        result = run_dispersion(snapshot)

        row = int(np.where(result.y_global_m[:, 0] == y_global_m)[0][0])
        column = int(np.where(result.x_global_m[0, :] == x_global_m)[0][0])
        sigma_y_m, sigma_z_m = _independent_open_country_d_sigma(x_global_m)
        expected, _, _ = _independent_gaussian_concentration(
            release_rate_kg_s=float(scenario["release_rate_kg_s"]),
            wind_speed_m_s=math.hypot(
                float(scenario["wind_x_m_s"]),
                float(scenario["wind_y_m_s"]),
            ),
            sigma_y_m=sigma_y_m,
            sigma_z_m=sigma_z_m,
            y_crosswind_m=y_global_m,
            eval_height_m=eval_height_m,
            source_height_m=source_height_m,
        )

        assert snapshot.eval_height_m == eval_height_m
        assert snapshot.source_height_m == source_height_m
        actual = float(result.mixture_concentration_kg_m3[row, column])
        assert actual == pytest.approx(expected, rel=1.0e-14)
        expected_values.append(expected)
        actual_values.append(actual)

    assert expected_values[0] != pytest.approx(expected_values[1], rel=1.0e-12)
    assert actual_values[0] != pytest.approx(actual_values[1], rel=1.0e-12)


def _load_approved_checkpoint() -> dict[str, Any]:
    assert APPROVED_CHECKPOINT_PATH.is_file(), (
        f"Required approved checkpoint file is missing: {APPROVED_CHECKPOINT_PATH}"
    )
    try:
        payload = json.loads(APPROVED_CHECKPOINT_PATH.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        pytest.fail(f"Approved checkpoint file cannot be read as UTF-8 JSON: {exc}")

    required_fields = {
        "point",
        "sigma_y_m",
        "sigma_z_m",
        "mixture_molar_mass_kg_mol",
        "mass_fraction_ch4",
        "mass_fraction_h2s",
        "mixture_concentration_kg_m3",
        "ch4_concentration_mg_m3",
        "h2s_concentration_mg_m3",
        "h2s_concentration_ppmv",
        "full_expression_relative_tolerance",
        "rounded_table_relative_tolerance",
    }
    missing_fields = sorted(required_fields - payload.keys())
    assert not missing_fields, f"Approved checkpoint fields are missing: {missing_fields}"
    assert isinstance(payload["point"], dict), "Approved checkpoint point must be an object"
    missing_point_fields = sorted(
        {"x_global_m", "y_global_m", "eval_height_m"} - payload["point"].keys()
    )
    assert not missing_point_fields, (
        f"Approved checkpoint point fields are missing: {missing_point_fields}"
    )

    numeric_values = [
        value
        for key, value in payload.items()
        if key != "point"
    ] + list(payload["point"].values())
    assert all(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        for value in numeric_values
    ), "Approved checkpoint numeric fields must be finite JSON numbers"
    assert float(payload["full_expression_relative_tolerance"]) > 0.0
    return payload


def test_standard_case_matches_external_approved_checkpoint(
    standard_data: dict[str, object],
) -> None:
    approved = _load_approved_checkpoint()
    point = approved["point"]
    assert float(standard_data["eval_height_m"]) == float(point["eval_height_m"])

    snapshot, _ = build_snapshot(
        standard_data,
        snapshot_id="SNAP-EXTERNAL-CHECKPOINT-REGRESSION",
    )
    result = run_dispersion(snapshot)
    x_matches = np.where(result.x_global_m[0, :] == float(point["x_global_m"]))[0]
    y_matches = np.where(result.y_global_m[:, 0] == float(point["y_global_m"]))[0]
    assert x_matches.size == 1, "Approved checkpoint X coordinate is absent or duplicated"
    assert y_matches.size == 1, "Approved checkpoint Y coordinate is absent or duplicated"
    row = int(y_matches[0])
    column = int(x_matches[0])
    component_index = {
        component_id: index for index, component_id in enumerate(result.component_ids)
    }
    assert {"CH4", "H2S"}.issubset(component_index)

    tolerance = float(approved["full_expression_relative_tolerance"])
    actual_values = {
        "mixture_concentration_kg_m3": float(
            result.mixture_concentration_kg_m3[row, column]
        ),
        "ch4_concentration_mg_m3": float(
            result.component_concentration_mg_m3[component_index["CH4"], row, column]
        ),
        "h2s_concentration_mg_m3": float(
            result.component_concentration_mg_m3[component_index["H2S"], row, column]
        ),
        "h2s_concentration_ppmv": float(
            result.component_concentration_ppmv[component_index["H2S"], row, column]
        ),
    }
    for field, actual in actual_values.items():
        assert actual == pytest.approx(float(approved[field]), rel=tolerance, abs=0.0)

    assert result.result_summary["mixture_molar_mass_kg_mol"] == pytest.approx(
        float(approved["mixture_molar_mass_kg_mol"]), rel=tolerance, abs=0.0
    )
    mass_fractions = result.result_summary["component_mass_fractions"]
    assert mass_fractions["CH4"] == pytest.approx(
        float(approved["mass_fraction_ch4"]), rel=tolerance, abs=0.0
    )
    assert mass_fractions["H2S"] == pytest.approx(
        float(approved["mass_fraction_h2s"]), rel=tolerance, abs=0.0
    )
