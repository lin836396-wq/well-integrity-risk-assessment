"""Create a saved 2-D total-heavy-gas field from one DEGADIS project run."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .component_conversion import convert_diagnostic_components
from .properties import SPECIES
from .reconstruction import (
    ProfileStation,
    ReconstructionProfile,
    diagnostic_axis,
    extract_alpha_from_tr2,
    reconstruct_grid,
)


FIELD_SCHEMA_VERSION = "degadis_total_gas_field_v1"


def _nullable_matrix(values) -> list[list[float | None]]:
    array = np.asarray(values, dtype=float)
    return [[float(value) if math.isfinite(float(value)) else None for value in row]
            for row in array]


def _tr2_alpha(execution: dict[str, Any]) -> tuple[float, str]:
    from common.windows_io import io_path
    paths = execution.get("raw_artifact_paths") or {}
    candidates = [Path(path) for name, path in paths.items()
                  if str(name).lower().endswith(".tr2")]
    if len(candidates) != 1 or not io_path(candidates[0]).is_file():
        raise ValueError("本次DEGADIS任务缺少唯一、完整的TR2剖面定义文件。")
    text = io_path(candidates[0]).read_text(encoding="ascii", errors="strict")
    return extract_alpha_from_tr2(text.splitlines()), str(candidates[0])


def _profile_from_project_payload(payload: dict[str, Any], *, alpha: float) -> ReconstructionProfile:
    """Build one display profile from this task's parsed listing and input."""
    execution = payload.get("execution") or {}
    rows = (execution.get("parsed_profile") or {}).get("rows") or ()
    if not rows:
        raise ValueError("本次DEGADIS任务没有可重建的沿程剖面。")
    stations = tuple(
        ProfileStation(
            distance_m=float(row["distance_m"]),
            centerline_mole_fraction=float(row["centerline_mole_fraction"]),
            centerline_mass_concentration_kg_m3=float(row["mass_concentration_kg_m3"]),
            mixture_density_kg_m3=float(row["mixture_density_kg_m3"]),
            gamma=float(row["gamma"]),
            temperature_k=float(row["temperature_k"]),
            core_half_width_m=float(row["core_half_width_m"]),
            sz_m=float(row["sz_m"]),
            sy_m=float(row["sy_m"]),
        )
        for row in rows
    )
    native = payload["native_parameters"]
    properties = payload["preprocessing"]["properties"]
    project = payload["project_input"]
    return ReconstructionProfile(
        stations=stations,
        alpha1=float(alpha) + 1.0,
        source_radius_m=float(project["equivalent_source_radius_m"]),
        ambient_air_density_kg_m3=float(properties["native_humid_air_density_kg_m3"]),
        humidity_kg_water_per_kg_dry_air=float(native["humid_kg_water_per_kg_dry_air"]),
        gas_molecular_weight_kg_kmol=float(native["gas_molecular_weight_kg_kmol"]),
        solver_stop_mole_fraction=float(native["solver_stop_mole_fraction"]),
    )


def build_total_gas_field(payload: dict[str, Any], *, task_id: str) -> dict[str, Any]:
    """Reconstruct and serialize only data belonging to ``task_id``.

    The two displayed quantities share one mask: native total-gas mass
    concentration and the local total-source-gas mole fraction restored by
    the existing DEGADIS native-state conversion.
    """
    project = payload["project_input"]
    execution = payload.get("execution") or {}
    if execution.get("execution_status") != "succeeded":
        raise ValueError("只有本次成功的DEGADIS结果可以生成浓度场。")
    if not execution.get("run_id"):
        raise ValueError("本次DEGADIS结果缺少运行编号。")
    alpha, tr2_path = _tr2_alpha(execution)
    profile = _profile_from_project_payload(payload, alpha=alpha)
    required = ("domain_x_min_m", "domain_x_max_m", "domain_y_min_m",
                "domain_y_max_m", "grid_dx_m", "grid_dy_m")
    if any(project.get(name) is None for name in required):
        raise ValueError("普通重气场景缺少二维显示范围或网格间距。")
    xs = diagnostic_axis(project["domain_x_min_m"], project["domain_x_max_m"], project["grid_dx_m"])
    ys = diagnostic_axis(project["domain_y_min_m"], project["domain_y_max_m"], project["grid_dy_m"])
    if xs.size * ys.size > 2_000_000:
        raise ValueError("重气二维显示网格超过2,000,000点，请增大网格间距。")
    grid = reconstruct_grid(
        profile, xs, ys,
        evaluation_height_m=float(project["evaluation_height_m"]),
        source_x_m=float(project["source_x_m"]),
        source_y_m=float(project["source_y_m"]),
        wind_speed_x_m_s=float(project["wind_x_m_s"]),
        wind_speed_y_m_s=float(project["wind_y_m_s"]),
    )
    composition = {str(row["component_id"]).upper(): float(row["mole_fraction"])
                   for row in project["components"]}
    masses = {key: SPECIES[key].molecular_weight_kg_mol for key in composition}
    converted = convert_diagnostic_components(
        grid, profile,
        mole_fractions=composition,
        molar_masses_kg_mol=masses,
        ambient_pressure_pa_a=float(project["ambient_pressure_pa_a"]),
        source_run_id=str(execution["run_id"]),
    )
    return {
        "schema_version": FIELD_SCHEMA_VERSION,
        "task_id": task_id,
        "source_run_id": str(execution["run_id"]),
        "scenario_id": str(project.get("source_scenario_id") or project["case_id"]),
        "scenario_version": int(project.get("source_scenario_version") or 1),
        "coordinate_system": project["coordinate_system"],
        "source_xy_m": [float(project["source_x_m"]), float(project["source_y_m"])],
        "wind_xy_m_s": [float(project["wind_x_m_s"]), float(project["wind_y_m_s"])],
        "evaluation_height_m": float(project["evaluation_height_m"]),
        "x_axis_m": [float(value) for value in xs],
        "y_axis_m": [float(value) for value in ys],
        "x_m": _nullable_matrix(converted.global_x_m),
        "y_m": _nullable_matrix(converted.global_y_m),
        "total_mass_concentration_kg_m3": _nullable_matrix(converted.mixture_kg_m3),
        "total_volume_concentration_vol_percent": _nullable_matrix(converted.local_source_mole_fraction * 100.0),
        "status": [[str(value) for value in row] for row in np.asarray(converted.status, dtype=object)],
        "native_profile_station_count": len(profile.stations),
        "coverage_attempts": payload.get("coverage_attempts", []),
        "native_profile_distances_m": [float(item.distance_m) for item in profile.stations],
        "alpha_source_path": tr2_path,
        "profile_alpha": alpha,
        "basis": (
            "质量浓度读取本次DEGADIS整体伪组分结果；体积浓度按同一剖面的"
            "局部密度、Gamma和混合摩尔质量关系恢复。无效域保持空值。"
        ),
    }


__all__ = ["FIELD_SCHEMA_VERSION", "build_total_gas_field"]
