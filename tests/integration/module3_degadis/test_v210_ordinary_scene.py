"""Ordinary-project DEGADIS chain: saved scene -> native run -> 2-D total gas."""
from dataclasses import replace
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from leak_risk_desktop.trial_service import DEGADIS, TrialRuns, WorkspaceSession
from leak_risk_desktop.concentration_hover import ConcentrationQuery
from leak_risk_desktop.m6_result_layers import TrialM3StaticResultProvider
from leak_risk_desktop.m6_spatial import CoordinateFrame
from modules.module3_dispersion.degadis.native_input import parse_native_input
from modules.module3_dispersion.degadis.project_input import fixed_v01_heavy_diagnostic_input


CRS = {
    "coordinate_system_id": "LOCAL-TEST",
    "coordinate_system_name": "local XY",
    "origin_description": "synthetic safety test",
    "x_axis_direction": "east",
    "y_axis_direction": "north",
    "length_unit": "m",
    "epsg_code": None,
}


def ordinary_input(**changes):
    values = dict(
        case_id="SCN-ORDINARY-HEAVY-01",
        trace_id="ordinary_heavy_01",
        diagnostic_only=False,
        coordinate_system=CRS,
        source_x_m=50.0,
        source_y_m=40.0,
        mass_release_rate_kg_s=18.0,
        equivalent_source_radius_m=2.5,
        source_temperature_k=305.0,
        wind_speed_at_reference_height_m_s=4.0,
        wind_x_m_s=4.0,
        wind_y_m_s=0.0,
        release_duration_s=900.0,
        evaluation_height_m=0.0,
        domain_x_min_m=0.0,
        domain_x_max_m=800.0,
        domain_y_min_m=0.0,
        domain_y_max_m=160.0,
        grid_dx_m=10.0,
        grid_dy_m=10.0,
        source_scenario_id="SCN-ORDINARY-HEAVY-01",
        source_scenario_version=3,
    )
    values.update(changes)
    return replace(fixed_v01_heavy_diagnostic_input(), **values)


def workspace(tmp_path):
    path = tmp_path / "中文 普通重气场景" / "project.json"
    path.parent.mkdir()
    session = WorkspaceSession(); session.create("普通重气测试"); session.save(path)
    return path


def test_ordinary_scene_uses_its_input_and_builds_total_gas_field(tmp_path):
    project = ordinary_input()
    folder = tmp_path / "中文 任务一"; folder.mkdir()
    task_id = "1" * 32
    result, views, extra = TrialRuns(workspace(tmp_path))._compute(
        {"kind": "m3", "model": DEGADIS, "inputs": project.to_dict(),
         "options": {}, "task_id": task_id}, folder)
    assert result["run_status"] == "succeeded"
    assert not views and set(extra) == {"degadis_field.json"}
    execution = result["payload"]["execution"]
    native = parse_native_input(Path(execution["raw_artifact_paths"]["dgdiag1.inp"]).read_bytes())
    assert native["wind"][0] == 4.0
    assert native["source_rows"][0][:3] == [0.0, 18.0, 2.5]
    assert native["source_rows"][0][4] == 305.0
    assert native["source_rows"][1][0] == 900.0
    field = extra["degadis_field.json"]
    assert field["task_id"] == task_id
    assert field["source_run_id"] == execution["run_id"]
    mass = np.asarray(field["total_mass_concentration_kg_m3"], dtype=float)
    volume = np.asarray(field["total_volume_concentration_vol_percent"], dtype=float)
    assert mass.shape == volume.shape == (17, 81)
    assert np.isfinite(mass).any() and np.isfinite(volume).any()
    assert np.isnan(mass[:, 0]).all()  # upwind/outside coverage stays unknown
    assert np.array_equal(np.isfinite(mass), np.isfinite(volume))
    assert float(np.nanmax(volume)) <= 100.0


def test_two_ordinary_tasks_keep_distinct_native_inputs(tmp_path):
    path = workspace(tmp_path)
    runs = TrialRuns(path)
    records = []
    for index, project in enumerate((ordinary_input(), ordinary_input(
            case_id="SCN-ORDINARY-HEAVY-02", trace_id="ordinary_heavy_02",
            mass_release_rate_kg_s=22.0, equivalent_source_radius_m=3.0,
            source_scenario_id="SCN-ORDINARY-HEAVY-02")), 1):
        folder = tmp_path / f"task-{index}"; folder.mkdir()
        result, _views, extra = runs._compute(
            {"kind": "m3", "model": DEGADIS, "inputs": project.to_dict(),
             "options": {}, "task_id": str(index) * 32}, folder)
        records.append((result, extra))
    first_native = parse_native_input(Path(records[0][0]["payload"]["execution"]["raw_artifact_paths"]["dgdiag1.inp"]).read_bytes())
    second_native = parse_native_input(Path(records[1][0]["payload"]["execution"]["raw_artifact_paths"]["dgdiag1.inp"]).read_bytes())
    assert first_native["source_rows"][0][1:3] == [18.0, 2.5]
    assert second_native["source_rows"][0][1:3] == [22.0, 3.0]
    assert records[0][1]["degadis_field.json"]["source_run_id"] != records[1][1]["degadis_field.json"]["source_run_id"]


def test_saved_task_reopens_as_total_gas_layers_without_h2s(tmp_path):
    path = workspace(tmp_path)
    runs = TrialRuns(path)
    metadata = {
        "name": "普通重气场景结果",
        "source_records": [{"source_type": "m1_region_selection",
                            "record_id": "REGION-HEAVY", "version": 1}],
        # Avoid unrelated M1 raster lookup in this result-adapter test.
        "map_binding": {"test_fixture": True},
    }
    task = runs.submit("m3", DEGADIS, ordinary_input().to_dict(), metadata=metadata)
    _request, state = runs.execute(task)
    assert state["status"] == "succeeded"

    reopened = TrialRuns(path)
    context = SimpleNamespace(
        region_id="REGION-HEAVY", version=1, crs=CRS,
        frame=CoordinateFrame(100, 100, 0., 800., 0., 160.),
    )
    result = TrialM3StaticResultProvider(reopened).read_task(task, context)
    assert set(result.layers) == {"gas", "gas_mass"}
    assert result.layers["gas"].unit == "vol%"
    assert result.layers["gas_mass"].unit == "kg/m³"
    assert "h2s" not in result.layers
    field = json.loads((reopened.root / task / "degadis_field.json").read_text(encoding="utf-8"))
    np.testing.assert_allclose(result.layers["gas"].values,
                               np.asarray(field["total_volume_concentration_vol_percent"], float),
                               equal_nan=True)
    np.testing.assert_allclose(result.layers["gas_mass"].values,
                               np.asarray(field["total_mass_concentration_kg_m3"], float),
                               equal_nan=True)
    finite = np.argwhere(np.isfinite(result.layers["gas"].values))
    row, column = finite[len(finite)//2]
    x = float(result.layers["gas"].x_m[row, column])
    y = float(result.layers["gas"].y_m[row, column])
    text = ConcentrationQuery(result).text(x, y)
    assert "重气总体体积浓度" in text and "重气总体质量浓度" in text
    assert "硫化氢" not in text


def test_source_radius_mapping_and_temperature_transfer():
    from leak_risk_desktop.model_advice_panel import transferred_parameters
    from modules.module2_scenario.scenario import STEADY
    area = math.pi * 0.08**2
    values = {
        "release_rate_kg_s": 2.4,
        "release_area_m2": area,
        "gas_temperature_k": 315.15,
        "release_duration_s": 600.0,
        "wind_x_m_s": 0.0,
        "wind_y_m_s": 3.0,
        "ambient_temperature_k": 300.0,
        "ambient_pressure_pa": 101325.0,
        "eval_height_m": 0.0,
        "components": [{"component_id": "CH4", "component_name": "methane", "mole_fraction": .2, "molar_mass_kg_mol": .0160425},
                       {"component_id": "H2S", "component_name": "hydrogen sulfide", "mole_fraction": .8, "molar_mass_kg_mol": .034081}],
    }
    result = transferred_parameters(values, STEADY, DEGADIS)
    assert result["mass_release_rate_kg_s"] == 2.4
    assert math.isclose(result["equivalent_source_radius_m"], .08)
    assert result["source_temperature_k"] == 315.15
    assert result["wind_speed_at_reference_height_m_s"] == 3.0
    assert result["diagnostic_only"] is False


def test_ordinary_profile_extends_to_map_without_filling_uncovered_source(tmp_path):
    from modules.module3_dispersion.degadis.project_service import run_project_diagnostic_case
    from modules.module3_dispersion.degadis.executable_locator import diagnostic_resource_paths
    from modules.module3_dispersion.degadis.workspace import isolated_native_directory
    from modules.module3_dispersion.degadis.project_field import build_total_gas_field
    project = ordinary_input(domain_x_max_m=1600.,domain_y_max_m=200.,
        grid_dx_m=10.,grid_dy_m=10.,mass_release_rate_kg_s=80.,
        equivalent_source_radius_m=5.,source_temperature_k=298.15)
    with isolated_native_directory(tmp_path) as scratch:
        result = run_project_diagnostic_case(project,native_input_path=tmp_path/"dgdiag1.inp",
            workspace_base=scratch,artifact_root=tmp_path/"raw",**diagnostic_resource_paths())
    assert result.status == "succeeded", result.errors
    assert result.coverage_attempts[0]["last_station_m"] < 1550.
    assert result.coverage_attempts[-1]["last_station_m"] >= 1550.
    assert len(result.coverage_attempts) > 1
    field = build_total_gas_field(result.to_dict(),task_id="coverage")
    mass = np.asarray(field["total_mass_concentration_kg_m3"],float)
    volume = np.asarray(field["total_volume_concentration_vol_percent"],float)
    assert np.array_equal(np.isfinite(mass),np.isfinite(volume))
    assert np.isnan(mass[:,0]).all()
    assert "beyond_last_station" not in np.asarray(field["status"]).ravel()
    old_end=result.coverage_attempts[0]["last_station_m"]
    columns=[int((project.source_x_m+old_end+offset)/10) for offset in (-20,0,20)]
    center=mass[4,columns]
    assert np.isfinite(center).all() and (center>0).all()
    assert center.max()/center.min() < 2.
