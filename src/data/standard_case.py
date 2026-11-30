from __future__ import annotations

from copy import deepcopy


STANDARD_SNAPSHOT_ID = "SNAP-TEST-0001"
STANDARD_VALIDATED_AT = "2026-09-08T09:00:00+08:00"

_STANDARD_SCENARIO: dict[str, object] = {
    "scenario_id": "SCN-TEST-0001",
    "scenario_version": 1,
    "coordinate_system": {
        "coordinate_system_id": "LOCAL-XY-M",
        "coordinate_system_name": "试算局部直角坐标系",
        "origin_description": "井口地面投影点为(0,0)",
        "x_axis_direction": "正东方向",
        "y_axis_direction": "正北方向",
        "length_unit": "m",
        "epsg_code": None,
    },
    "gas_mixture_id": "TEST-GAS-001",
    "gas_mixture_version": "V1",
    "source_x_m": 0.0,
    "source_y_m": 0.0,
    "release_rate_kg_s": 1.0,
    "source_height_m": 0.0,
    "wind_x_m_s": 5.0,
    "wind_y_m_s": 0.0,
    "wind_reference_height_m": 10.0,
    "stability_class": "D",
    "surface_category": "open_country",
    "domain_x_min_m": -500.0,
    "domain_x_max_m": 1500.0,
    "domain_y_min_m": -500.0,
    "domain_y_max_m": 500.0,
    "grid_dx_m": 50.0,
    "grid_dy_m": 50.0,
    "eval_height_m": 0.0,
    "components": [
        {
            "component_id": "CH4",
            "component_name": "甲烷",
            "mole_fraction": 0.9,
            "molar_mass_kg_mol": 0.016043,
        },
        {
            "component_id": "H2S",
            "component_name": "硫化氢",
            "mole_fraction": 0.1,
            "molar_mass_kg_mol": 0.034081,
        },
    ],
    "ambient_temperature_k": 298.15,
    "ambient_pressure_pa": 101325.0,
    "confirmed_warning_codes": [],
    "source_data_versions": [
        {
            "source_type": "coordinate_system",
            "record_id": "LOCAL-XY-M",
            "version": "V1",
        },
        {
            "source_type": "gas_mixture",
            "record_id": "TEST-GAS-001",
            "version": "V1",
        },
    ],
}


def standard_scenario() -> dict[str, object]:
    return deepcopy(_STANDARD_SCENARIO)

