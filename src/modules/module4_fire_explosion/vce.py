from __future__ import annotations

import math

from .contracts import VCE_MODEL_VERSION, VceCellResult, VceInputSnapshot, VceResult
from .errors import Module4CalculationError
from .tno import TnoCurveDataset, rbar_from_dpbar


IDEAL_GAS_CONSTANT_J_MOL_K = 8.31446261815324
COMBUSTION_ENERGY_DENSITY_J_M3 = 3.5e6
FLAMMABILITY_COMPARISON_ABS_TOL_VOL_PERCENT = 1.0e-12


def mass_concentration_to_volume_percent(
    mass_concentration_kg_m3: float,
    temperature_k: float,
    molar_mass_kg_mol: float,
    absolute_pressure_pa_a: float,
) -> float:
    values = (mass_concentration_kg_m3, temperature_k, molar_mass_kg_mol, absolute_pressure_pa_a)
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in values):
        raise Module4CalculationError("input_type_error", "concentration_conversion", "All conversion values must be finite numbers.")
    if mass_concentration_kg_m3 < 0.0 or temperature_k <= 0.0 or molar_mass_kg_mol <= 0.0 or absolute_pressure_pa_a <= 0.0:
        raise Module4CalculationError("range_error", "concentration_conversion", "Concentration must be non-negative and T, M and absolute pressure positive.")
    result = 100.0 * mass_concentration_kg_m3 * IDEAL_GAS_CONSTANT_J_MOL_K * temperature_k / (molar_mass_kg_mol * absolute_pressure_pa_a)
    if not math.isfinite(result):
        raise Module4CalculationError("non_finite_calculation", "volume_fraction_percent", "Concentration conversion produced a non-finite value.")
    return result


def calculate_vce(snapshot: VceInputSnapshot, dataset: TnoCurveDataset) -> VceResult:
    if type(snapshot) is not VceInputSnapshot:
        raise Module4CalculationError("input_contract_error", "snapshot", "VceInputSnapshot is required.")
    snapshot = VceInputSnapshot.model_validate(snapshot.model_dump(mode="python"))
    cell_results: list[VceCellResult] = []
    if snapshot.vs_method == "direct_input":
        vs = snapshot.direct_vs_m3
    else:
        vs = 0.0
        for cell in snapshot.grid_cells:
            volume_percent = mass_concentration_to_volume_percent(
                cell.mass_concentration_kg_m3,
                snapshot.ambient_temperature_k,
                snapshot.fuel_molar_mass_kg_mol,
                snapshot.ambient_pressure_pa_a,
            )
            at_or_above_lfl = volume_percent >= snapshot.lfl_vol_percent or math.isclose(
                volume_percent,
                snapshot.lfl_vol_percent,
                rel_tol=0.0,
                abs_tol=FLAMMABILITY_COMPARISON_ABS_TOL_VOL_PERCENT,
            )
            at_or_below_ufl = volume_percent <= snapshot.ufl_vol_percent or math.isclose(
                volume_percent,
                snapshot.ufl_vol_percent,
                rel_tol=0.0,
                abs_tol=FLAMMABILITY_COMPARISON_ABS_TOL_VOL_PERCENT,
            )
            flammable = at_or_above_lfl and at_or_below_ufl
            included = cell.cell_volume_m3 if flammable else 0.0
            vs += included
            cell_results.append(VceCellResult(
                cell_id=cell.cell_id,
                volume_fraction_percent=volume_percent,
                flammable=flammable,
                included_volume_m3=included,
            ))
        if vs <= 0.0:
            raise Module4CalculationError("no_flammable_volume", "grid_cells", "No grid volume lies within the inclusive LFL/UFL range.")
    if vs is None or vs <= 0.0:
        raise Module4CalculationError("vs_invalid", "direct_vs_m3", "Vs must be greater than zero.")
    energy = vs * COMBUSTION_ENERGY_DENSITY_J_M3
    scale = (energy / snapshot.ambient_pressure_pa_a) ** (1.0 / 3.0)
    thresholds = snapshot.overpressure_thresholds
    dpbars = tuple(value * 1000.0 / snapshot.ambient_pressure_pa_a for value in (
        thresholds.minor_injury_kpa,
        thresholds.severe_injury_kpa,
        thresholds.fatality_kpa,
    ))
    distances = tuple(scale * rbar_from_dpbar(dataset, snapshot.r0, value) for value in dpbars)
    if not (distances[0] >= distances[1] >= distances[2]):
        raise Module4CalculationError("damage_distance_nonmonotonic", "damage_distances", "VCE injury distances are not monotonic.")
    return VceResult(
        scenario_id=snapshot.scenario_id,
        explosion_source_id=snapshot.explosion_source_id,
        calculation_status="success",
        model_version=VCE_MODEL_VERSION,
        source_x_m=snapshot.source_x_m,
        source_y_m=snapshot.source_y_m,
        source_z_m=snapshot.source_z_m,
        r0=snapshot.r0,
        flammable_volume_m3=vs,
        combustion_energy_j=energy,
        sachs_length_scale_m=scale,
        cell_results=tuple(cell_results),
        minor_injury_radius_m=distances[0],
        severe_injury_radius_m=distances[1],
        fatality_radius_m=distances[2],
        tno_dataset_version=dataset.version,
    )


__all__ = ["calculate_vce", "mass_concentration_to_volume_percent"]
