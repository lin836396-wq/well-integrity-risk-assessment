"""Diagnostic-only component conversion for reconstructed DEGADIS results.

The native DEGADIS solver transports one pseudo-component representing the
complete source gas.  This module partitions that source-gas mass by fixed
internal component mass fractions and restores local source-gas mole fraction
with the native constant-Gamma relation.  It does not perform independent
component dispersion solves.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

import numpy as np

from .properties import R_DEGADIS_SI
from .reconstruction import (
    BELOW_OUTPUT_THRESHOLD,
    RECONSTRUCTED,
    GridReconstruction,
    ReconstructionProfile,
    interpolate_profile,
)


COMPONENT_CONVERSION_VERSION = "degadis_diagnostic_component_conversion_v0.1"
MODEL_VERSION = "degadis_v2.1_epa_12260"
MIXTURE_SPECIES_ID = "MIXTURE"
VALID_NUMERIC_STATES = frozenset({RECONSTRUCTED, BELOW_OUTPUT_THRESHOLD})
MOLE_FRACTION_TOLERANCE = 1.0e-6


@dataclass(frozen=True)
class ComponentDefinition:
    species_id: str
    mole_fraction: float
    molar_mass_kg_mol: float
    mass_fraction: float


@dataclass(frozen=True)
class DiagnosticComponentResult:
    source_run_id: str
    model_version: str
    reconstruction_version: str
    conversion_version: str
    evaluation_height_m: float
    x_axis_m: np.ndarray
    y_axis_m: np.ndarray
    global_x_m: np.ndarray
    global_y_m: np.ndarray
    downwind_m: np.ndarray
    crosswind_m: np.ndarray
    status: np.ndarray
    mixture_kg_m3: np.ndarray
    mixture_mg_m3: np.ndarray
    mixture_ppmv: np.ndarray
    component_kg_m3: dict[str, np.ndarray]
    component_mg_m3: dict[str, np.ndarray]
    component_ppmv: dict[str, np.ndarray]
    component_ppmv_mass_check: dict[str, np.ndarray]
    local_source_mole_fraction: np.ndarray
    local_temperature_k: np.ndarray
    local_mixture_density_kg_m3: np.ndarray
    local_mixture_molar_mass_kg_mol: np.ndarray
    components: tuple[ComponentDefinition, ...]
    ambient_pressure_pa_a: float
    ppmv_primary_method: str
    ppmv_crosscheck_method: str


def component_definitions(
    mole_fractions: Mapping[str, float],
    molar_masses_kg_mol: Mapping[str, float],
) -> tuple[ComponentDefinition, ...]:
    """Validate composition and independently derive source-gas mass fractions."""

    if not mole_fractions:
        raise ValueError("At least one source-gas component is required.")
    ids = tuple(sorted(str(key).upper() for key in mole_fractions))
    if len(set(ids)) != len(ids):
        raise ValueError("Component identifiers must be unique ignoring case.")
    normalized_moles = {str(key).upper(): float(value) for key, value in mole_fractions.items()}
    normalized_masses = {str(key).upper(): float(value) for key, value in molar_masses_kg_mol.items()}
    if set(normalized_moles) != set(normalized_masses):
        raise ValueError("Mole-fraction and molar-mass component identifiers must match.")
    values = tuple(normalized_moles[key] for key in ids)
    masses = tuple(normalized_masses[key] for key in ids)
    if not all(math.isfinite(value) and value >= 0.0 for value in values):
        raise ValueError("Component mole fractions must be finite and non-negative.")
    if not all(math.isfinite(value) and value > 0.0 for value in masses):
        raise ValueError("Component molar masses must be finite and positive.")
    total_mole = math.fsum(values)
    if abs(total_mole - 1.0) > MOLE_FRACTION_TOLERANCE:
        raise ValueError("Component mole fractions must sum to 1 within 1e-6.")
    mixture_molar_mass = math.fsum(
        normalized_moles[key] * normalized_masses[key] for key in ids
    )
    definitions = tuple(
        ComponentDefinition(
            species_id=key,
            mole_fraction=normalized_moles[key],
            molar_mass_kg_mol=normalized_masses[key],
            mass_fraction=normalized_moles[key]
            * normalized_masses[key]
            / mixture_molar_mass,
        )
        for key in ids
    )
    if abs(math.fsum(item.mass_fraction for item in definitions) - 1.0) > 1.0e-12:
        raise ValueError("Derived component mass fractions do not close to one.")
    return definitions


def _empty(shape: tuple[int, int]) -> np.ndarray:
    return np.full(shape, np.nan, dtype=float)


def _local_native_state(
    profile: ReconstructionProfile,
    concentration_kg_m3: float,
    gamma: float,
    ambient_pressure_pa_a: float,
) -> tuple[float, float, float, float]:
    """Restore yc, T, density and mixture MW using native single-gas semantics.

    This follows TPROP.FOR ADIABAT(-1): rho=rhoa+Gamma*C, wc=C/rho,
    humid-air/source-water mass bookkeeping, and yc=(WM/GASMW)*wc.  With the
    validated no-condensation ideal-gas path, local temperature follows from
    the same native absolute pressure and gas constant.
    """

    density = profile.ambient_air_density_kg_m3 + gamma * concentration_kg_m3
    if not math.isfinite(density) or density <= 0.0:
        raise ValueError("Local mixture density is invalid.")
    wc = concentration_kg_m3 / density
    wa = (1.0 - (1.0 + profile.source_water_per_contaminant_mass) * wc) / (
        1.0 + profile.humidity_kg_water_per_kg_dry_air
    )
    ww = 1.0 - wc - wa
    if min(wc, wa, ww) < -1.0e-12:
        raise ValueError("Local native mass fractions are invalid.")
    gas_mw_kg_mol = profile.gas_molecular_weight_kg_kmol / 1000.0
    air_mw_kg_mol = profile.dry_air_molecular_weight_kg_kmol / 1000.0
    water_mw_kg_mol = profile.water_molecular_weight_kg_kmol / 1000.0
    reciprocal_mw = wc / gas_mw_kg_mol + wa / air_mw_kg_mol + ww / water_mw_kg_mol
    if not math.isfinite(reciprocal_mw) or reciprocal_mw <= 0.0:
        raise ValueError("Local mixture molecular weight is invalid.")
    mixture_mw_kg_mol = 1.0 / reciprocal_mw
    source_mole_fraction = mixture_mw_kg_mol / gas_mw_kg_mol * wc
    local_temperature_k = (
        ambient_pressure_pa_a * mixture_mw_kg_mol / (R_DEGADIS_SI * density)
    )
    values = (source_mole_fraction, local_temperature_k, density, mixture_mw_kg_mol)
    if not all(math.isfinite(value) and value >= 0.0 for value in values):
        raise ValueError("Restored local native state is non-finite or negative.")
    if local_temperature_k <= 0.0 or source_mole_fraction > 1.0 + 1.0e-12:
        raise ValueError("Restored local native state is outside physical bounds.")
    return values


def convert_diagnostic_components(
    grid: GridReconstruction,
    profile: ReconstructionProfile,
    *,
    mole_fractions: Mapping[str, float],
    molar_masses_kg_mol: Mapping[str, float],
    ambient_pressure_pa_a: float,
    source_run_id: str,
    model_version: str = MODEL_VERSION,
) -> DiagnosticComponentResult:
    """Convert a V08 grid without changing its concentration or state mask."""

    if not math.isfinite(ambient_pressure_pa_a) or ambient_pressure_pa_a <= 0.0:
        raise ValueError("Ambient absolute pressure must be finite and positive Pa(a).")
    definitions = component_definitions(mole_fractions, molar_masses_kg_mol)
    mixture_mw_kg_mol = math.fsum(
        item.mole_fraction * item.molar_mass_kg_mol for item in definitions
    )
    if not math.isclose(
        mixture_mw_kg_mol * 1000.0,
        profile.gas_molecular_weight_kg_kmol,
        rel_tol=0.0,
        abs_tol=1.0e-12,
    ):
        raise ValueError("Component mixture molecular weight conflicts with the native profile.")

    concentration = np.asarray(grid.concentration_kg_m3, dtype=float)
    status = np.asarray(grid.status, dtype=object)
    downwind = np.asarray(grid.downwind_m, dtype=float)
    crosswind = np.asarray(grid.crosswind_m, dtype=float)
    shape = concentration.shape
    if len(shape) != 2 or status.shape != shape or downwind.shape != shape or crosswind.shape != shape:
        raise ValueError("V08 concentration, status and coordinate matrices must have one shape.")
    if shape != (len(grid.y_coordinates_m), len(grid.x_coordinates_m)):
        raise ValueError("V08 matrix shape must be [Ny,Nx].")

    finite = np.isfinite(concentration)
    invalid_finite = finite & ~np.isin(status, tuple(VALID_NUMERIC_STATES))
    if np.any(invalid_finite):
        raise ValueError("A finite V08 concentration has a non-numeric state.")
    if np.any(concentration[finite] < 0.0):
        raise ValueError("V08 finite concentrations must be non-negative.")

    x_mesh, y_mesh = np.meshgrid(
        np.asarray(grid.x_coordinates_m, dtype=float),
        np.asarray(grid.y_coordinates_m, dtype=float),
    )
    mixture_kg = concentration.copy()
    mixture_mg = concentration * 1.0e6
    mixture_ppmv = _empty(shape)
    local_source_mole = _empty(shape)
    local_temperature = _empty(shape)
    local_density = _empty(shape)
    local_mixture_mw = _empty(shape)
    component_kg = {item.species_id: _empty(shape) for item in definitions}
    component_mg = {item.species_id: _empty(shape) for item in definitions}
    component_ppmv = {item.species_id: _empty(shape) for item in definitions}
    component_ppmv_check = {item.species_id: _empty(shape) for item in definitions}

    for row, column in zip(*np.nonzero(finite)):
        native = interpolate_profile(profile, float(downwind[row, column]))
        if native is None:
            raise ValueError("Finite V08 concentration lies outside the native station range.")
        yc, temperature_k, density, local_mw = _local_native_state(
            profile,
            float(concentration[row, column]),
            native.gamma,
            ambient_pressure_pa_a,
        )
        total_molar_concentration_mol_m3 = ambient_pressure_pa_a / (
            R_DEGADIS_SI * temperature_k
        )
        local_source_mole[row, column] = yc
        local_temperature[row, column] = temperature_k
        local_density[row, column] = density
        local_mixture_mw[row, column] = local_mw
        mixture_ppmv[row, column] = yc * 1.0e6
        for item in definitions:
            mass = concentration[row, column] * item.mass_fraction
            component_kg[item.species_id][row, column] = mass
            component_mg[item.species_id][row, column] = mass * 1.0e6
            component_ppmv[item.species_id][row, column] = (
                yc * item.mole_fraction * 1.0e6
            )
            component_ppmv_check[item.species_id][row, column] = (
                (mass / item.molar_mass_kg_mol)
                / total_molar_concentration_mol_m3
                * 1.0e6
            )

    # All V08 NaNs remain NaN in every derived numeric layer.  The status
    # matrix is copied, never recomputed or normalized here.
    nan_source = ~finite
    arrays = [mixture_mg, mixture_ppmv, local_source_mole, local_temperature, local_density, local_mixture_mw]
    arrays.extend(component_kg.values())
    arrays.extend(component_mg.values())
    arrays.extend(component_ppmv.values())
    arrays.extend(component_ppmv_check.values())
    if any(np.any(np.isfinite(array[nan_source])) for array in arrays):
        raise ValueError("A derived layer failed to preserve a V08 NaN.")

    return DiagnosticComponentResult(
        source_run_id=source_run_id,
        model_version=model_version,
        reconstruction_version=grid.reconstruction_version,
        conversion_version=COMPONENT_CONVERSION_VERSION,
        evaluation_height_m=grid.evaluation_height_m,
        x_axis_m=np.asarray(grid.x_coordinates_m, dtype=float).copy(),
        y_axis_m=np.asarray(grid.y_coordinates_m, dtype=float).copy(),
        global_x_m=x_mesh,
        global_y_m=y_mesh,
        downwind_m=downwind.copy(),
        crosswind_m=crosswind.copy(),
        status=status.copy(),
        mixture_kg_m3=mixture_kg,
        mixture_mg_m3=mixture_mg,
        mixture_ppmv=mixture_ppmv,
        component_kg_m3=component_kg,
        component_mg_m3=component_mg,
        component_ppmv=component_ppmv,
        component_ppmv_mass_check=component_ppmv_check,
        local_source_mole_fraction=local_source_mole,
        local_temperature_k=local_temperature,
        local_mixture_density_kg_m3=local_density,
        local_mixture_molar_mass_kg_mol=local_mixture_mw,
        components=definitions,
        ambient_pressure_pa_a=ambient_pressure_pa_a,
        ppmv_primary_method="local_source_mole_fraction_times_internal_mole_fraction",
        ppmv_crosscheck_method="component_mass_over_molar_mass_divided_by_P_over_RT_local",
    )


__all__ = [
    "COMPONENT_CONVERSION_VERSION",
    "ComponentDefinition",
    "DiagnosticComponentResult",
    "MIXTURE_SPECIES_ID",
    "MODEL_VERSION",
    "component_definitions",
    "convert_diagnostic_components",
]
