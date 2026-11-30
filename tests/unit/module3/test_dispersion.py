from __future__ import annotations

import math
import json
from datetime import datetime

import numpy as np
import pytest
from pydantic import ValidationError

from common.issues import SnapshotContractError
from contracts import INPUT_SCHEMA_VERSION, M3InputSnapshot, load_snapshot_json
from modules.module2_scenario import build_snapshot
from modules.module3_dispersion import (
    gaussian_mixture_concentration,
    run_dispersion,
    sigma_y_z,
    transform_to_wind_coordinates,
)


def test_coordinate_rotation_uses_gas_motion_direction() -> None:
    x, y, speed = transform_to_wind_coordinates(
        np.asarray([400.0]),
        np.asarray([600.0]),
        source_x_m=100.0,
        source_y_m=200.0,
        wind_x_m_s=3.0,
        wind_y_m_s=4.0,
    )
    assert speed == pytest.approx(5.0)
    assert x[0] == pytest.approx(500.0)
    assert y[0] == pytest.approx(0.0)


@pytest.mark.parametrize("stability", list("ABCDEF"))
@pytest.mark.parametrize("surface", ["open_country", "urban"])
def test_all_surface_and_stability_sigma_branches(surface: str, stability: str) -> None:
    x = 1000.0
    sy, sz = sigma_y_z(np.asarray([x]), surface, stability)
    assert np.isfinite(sy[0]) and sy[0] > 0.0
    assert np.isfinite(sz[0]) and sz[0] > 0.0

    if surface == "open_country":
        expected = {
            "A": (0.22 * x / math.sqrt(1 + 0.0001 * x), 0.20 * x),
            "B": (0.16 * x / math.sqrt(1 + 0.0001 * x), 0.12 * x),
            "C": (0.11 * x / math.sqrt(1 + 0.0001 * x), 0.08 * x / math.sqrt(1 + 0.0002 * x)),
            "D": (0.08 * x / math.sqrt(1 + 0.0001 * x), 0.06 * x / math.sqrt(1 + 0.0015 * x)),
            "E": (0.06 * x / math.sqrt(1 + 0.0001 * x), 0.03 * x / (1 + 0.0003 * x)),
            "F": (0.04 * x / math.sqrt(1 + 0.0001 * x), 0.016 * x / (1 + 0.0003 * x)),
        }[stability]
    else:
        expected = {
            "A": (0.32 * x / math.sqrt(1 + 0.0004 * x), 0.24 * x * math.sqrt(1 + 0.001 * x)),
            "B": (0.32 * x / math.sqrt(1 + 0.0004 * x), 0.24 * x * math.sqrt(1 + 0.001 * x)),
            "C": (0.22 * x / math.sqrt(1 + 0.0004 * x), 0.20 * x),
            "D": (0.16 * x / math.sqrt(1 + 0.0004 * x), 0.14 * x / math.sqrt(1 + 0.0003 * x)),
            "E": (0.11 * x / math.sqrt(1 + 0.0004 * x), 0.08 * x / math.sqrt(1 + 0.0015 * x)),
            "F": (0.11 * x / math.sqrt(1 + 0.0004 * x), 0.08 * x / math.sqrt(1 + 0.0015 * x)),
        }[stability]
    assert sy[0] == pytest.approx(expected[0], rel=1e-14)
    assert sz[0] == pytest.approx(expected[1], rel=1e-14)


def test_ground_reflection_term_is_included() -> None:
    sigma_y = np.asarray([10.0])
    sigma_z = np.asarray([5.0])
    concentration = gaussian_mixture_concentration(
        release_rate_kg_s=1.0,
        wind_speed_m_s=2.0,
        sigma_y_m=sigma_y,
        sigma_z_m=sigma_z,
        y_crosswind_m=np.asarray([0.0]),
        eval_height_m=0.0,
        effective_source_height_m=0.0,
    )
    expected = 1.0 / (2.0 * math.pi * 2.0 * 10.0 * 5.0) * 2.0
    assert concentration[0] == pytest.approx(expected, rel=1e-14)


def test_standard_grid_and_documented_checkpoint(standard_data: dict[str, object]) -> None:
    snapshot, _ = build_snapshot(standard_data, snapshot_id="SNAP-TEST-0001")
    result = run_dispersion(snapshot)
    assert result.x_global_m.shape == (21, 41)
    assert result.y_global_m.shape == (21, 41)
    assert result.mixture_concentration_kg_m3.shape == (21, 41)
    assert result.component_concentration_kg_m3.shape == (2, 21, 41)
    assert result.nx * result.ny == 861

    i = int(np.where(result.y_global_m[:, 0] == 0.0)[0][0])
    j = int(np.where(result.x_global_m[0, :] == 1000.0)[0][0])
    assert result.mixture_concentration_kg_m3[i, j] == pytest.approx(
        2.19940512402576e-05, rel=1e-6
    )
    component_index = {component_id: index for index, component_id in enumerate(result.component_ids)}
    assert result.component_concentration_mg_m3[component_index["CH4"], i, j] == pytest.approx(
        17.7939746981368, rel=1e-6
    )
    assert result.component_concentration_mg_m3[component_index["H2S"], i, j] == pytest.approx(
        4.20007654212083, rel=1e-6
    )
    assert result.component_concentration_ppmv[component_index["H2S"], i, j] == pytest.approx(
        3.01506904608293, rel=1e-6
    )


def test_module2_preview_matches_module3_decimal_grid(
    standard_data: dict[str, object]
) -> None:
    standard_data.update(
        {
            "domain_x_min_m": 0.0,
            "domain_x_max_m": 0.3,
            "domain_y_min_m": -0.1,
            "domain_y_max_m": 0.1,
            "grid_dx_m": 0.1,
            "grid_dy_m": 0.1,
        }
    )
    snapshot, report = build_snapshot(standard_data)
    result = run_dispersion(snapshot)

    assert report.derived_preview is not None
    assert report.derived_preview.estimated_nx == result.nx == 4
    assert report.derived_preview.estimated_ny == result.ny == 3
    assert report.derived_preview.estimated_grid_points == result.nx * result.ny == 12
    assert result.x_global_m[0].tolist() == [0.0, 0.1, 0.2, 0.3]
    assert result.y_global_m[:, 0].tolist() == [-0.1, 0.0, 0.1]


def test_upwind_and_source_points_are_zero(standard_data: dict[str, object]) -> None:
    snapshot, _ = build_snapshot(standard_data)
    result = run_dispersion(snapshot)
    mask = result.x_downwind_m <= 0.0
    assert np.all(result.mixture_concentration_kg_m3[mask] == 0.0)
    assert np.all(result.applicability_flag[mask] == "no_downwind")


def test_low_wind_warning_is_returned_by_module3(standard_data: dict[str, object]) -> None:
    standard_data["wind_x_m_s"] = 0.3
    standard_data["confirmed_warning_codes"] = ["low_wind_warning"]
    snapshot, _ = build_snapshot(standard_data)
    result = run_dispersion(snapshot)
    assert "low_wind_warning" in {item.code for item in result.warnings}


def _snapshot_payload(standard_data: dict[str, object]) -> dict[str, object]:
    return {
        **standard_data,
        "input_schema_version": INPUT_SCHEMA_VERSION,
        "snapshot_id": "SNAP-LOW-WIND-TEST",
        "validated_at": datetime.fromisoformat("2026-09-08T09:00:00+08:00").isoformat(),
    }


def test_module3_rejects_direct_unconfirmed_low_wind_snapshot(
    standard_data: dict[str, object]
) -> None:
    standard_data["wind_x_m_s"] = 0.3
    standard_data["confirmed_warning_codes"] = ["low_wind_warning"]
    valid_snapshot = M3InputSnapshot.model_validate(_snapshot_payload(standard_data))
    unconfirmed_snapshot = valid_snapshot.model_copy(update={"confirmed_warning_codes": ()})

    with pytest.raises(SnapshotContractError) as captured:
        run_dispersion(unconfirmed_snapshot)

    assert {issue.code for issue in captured.value.issues} == {"low_wind_warning"}


def test_unconfirmed_low_wind_snapshot_json_is_rejected(
    standard_data: dict[str, object], tmp_path: object
) -> None:
    standard_data["wind_x_m_s"] = 0.3
    payload = _snapshot_payload(standard_data)
    path = tmp_path / "unconfirmed-low-wind.json"  # type: ignore[operator]
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(SnapshotContractError) as captured:
        load_snapshot_json(path)

    assert {issue.code for issue in captured.value.issues} == {"low_wind_warning"}


def test_zero_wind_snapshot_still_rejected_at_module3_boundary(
    standard_data: dict[str, object]
) -> None:
    standard_data["wind_x_m_s"] = 0.0
    standard_data["wind_y_m_s"] = 0.0

    with pytest.raises(ValidationError) as captured:
        M3InputSnapshot.model_validate(_snapshot_payload(standard_data))

    assert {error["type"] for error in captured.value.errors()} == {"model_not_applicable"}


def test_threshold_wind_does_not_require_confirmation(
    standard_data: dict[str, object]
) -> None:
    standard_data["wind_x_m_s"] = 0.5
    standard_data["confirmed_warning_codes"] = []
    snapshot = M3InputSnapshot.model_validate(_snapshot_payload(standard_data))

    result = run_dispersion(snapshot)

    assert "low_wind_warning" not in {item.code for item in result.warnings}


def test_module3_public_calculation_rejects_non_snapshot() -> None:
    with pytest.raises(TypeError, match="M3InputSnapshot"):
        run_dispersion({})  # type: ignore[arg-type]
