"""V23 diagnostic result organization, not a frozen export contract.

03C §10.2's short R is display rounding (engineering decision V23).
Only the V19 property constant is used in production calculations.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import numpy as np

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot, GAS_CONSTANT_J_MOL_K
from contracts.gaussian_puff_validation import ValidationIssue


class DynamicRunError(ValueError):
    def __init__(self, field, message, code="calculation_error"):
        self.issues = (ValidationIssue(code=code, field=field, message=message,
            severity="error", suggested_action="核对快照及数值可表示性；不得裁剪、补零或放宽物理验收容差。"),)
        super().__init__(f"{code}: {field}: {message}")


def readonly(a):
    # Immutable bytes backing also prevents setflags(write=True) by callers.
    a = np.ascontiguousarray(a)
    return np.frombuffer(a.tobytes(), dtype=a.dtype).reshape(a.shape)


def checked_values(a, field):
    if not isinstance(a, np.ndarray) or a.dtype != np.float64 or a.size == 0:
        raise DynamicRunError(field, "必须为非空float64数组", "input_error")
    if not np.all(np.isfinite(a)) or np.any(a < 0):
        raise DynamicRunError(field, "浓度必须有限且非负")
    return a


@dataclass(frozen=True, slots=True)
class ClosureMetric:
    name: str
    max_absolute_error: float
    max_relative_error: float
    relative_points: int
    machine_limited_points: int
    max_absolute_roundoff_bound: float
    passed: bool


def closure(name, actual, expected, *, propagated_subnormal=0.0, input_allowance=None):
    """Arithmetic check, NOT the model's 2%/5% engineering acceptance.

    32 ulps of relative roundoff plus explicitly propagated subnormal error.
    Relative metrics exclude only machine-limited values, not a physical cutoff.
    The accepted input mole-sum discrepancy is reported, never normalized away.
    """
    checked_values(actual, name); checked_values(expected, name)
    delta = np.abs(actual - expected)
    scale = np.maximum(actual, expected)
    floor = max(float(propagated_subnormal), float(np.nextafter(0.0, 1.0)))
    bound = 32 * np.finfo(float).eps * scale + floor
    if input_allowance is not None:
        bound = bound + input_allowance
    eligible = scale > floor / np.finfo(float).eps
    relative = np.divide(delta, scale, out=np.zeros_like(delta), where=eligible)
    passed = bool(np.all(delta <= bound))
    metric = ClosureMetric(name, float(delta.max()), float(relative.max()),
        int(eligible.sum()), int((~eligible).sum()), float(bound.max()), passed)
    if not passed:
        raise DynamicRunError(name, f"代数闭合失败：{metric}")
    return metric


@dataclass(frozen=True, slots=True)
class Concentrations:
    kg_m3: np.ndarray
    mg_m3: np.ndarray
    ppmv: np.ndarray


@dataclass(frozen=True, slots=True)
class ComponentConcentrations:
    component_id: str
    component_name: str
    mole_fraction: float
    mass_fraction: float
    molar_mass_kg_mol: float
    values: Concentrations
    conversion_underflow_count: int


@dataclass(frozen=True, slots=True)
class ConvertedConcentrations:
    mixture: Concentrations
    components: tuple[ComponentConcentrations, ...]
    numerical_underflow: np.ndarray
    mixture_molar_mass_kg_mol: float
    mole_fraction_sum: float
    ambient_temperature_k: float
    ambient_pressure_pa: float
    closure_checks: tuple[ClosureMetric, ...]


def convert_mixture(snapshot, mixture_kg_m3, numerical_underflow):
    """One transported mixture; components are allocations, NOT new solves."""
    data = GaussianPuffInputSnapshot.model_validate(snapshot)
    C = checked_values(mixture_kg_m3, "mixture_kg_m3")
    if (not isinstance(numerical_underflow, np.ndarray)
        or numerical_underflow.dtype != np.bool_ or numerical_underflow.shape != C.shape
        or np.any(numerical_underflow & (C != 0))):
        raise DynamicRunError("numerical_underflow", "下溢掩码与混合物浓度不一致", "input_error")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise", under="ignore"):
            M = math.fsum(c.mole_fraction*c.molar_mass_kg_mol for c in data.components)
            sx = math.fsum(c.mole_fraction for c in data.components)
            factor = GAS_CONSTANT_J_MOL_K*data.ambient_temperature_k/data.ambient_pressure_pa
            if not math.isfinite(M) or M <= 0 or not math.isfinite(factor) or factor <= 0:
                raise DynamicRunError("properties", "物性派生值非有限或非正")
            mix_ppm = (C / M) * factor * 1e6
            mix_mg = C * 1e6
            checked_values(mix_ppm, "mixture_ppmv"); checked_values(mix_mg, "mixture_mg_m3")
            species, checks = [], []
            kg_sum, ppm_sum = np.zeros_like(C), np.zeros_like(C)
            # Compensated sums use the existing V22 arithmetic implementation.
            from .single_time import _add_neumaier
            kg_corr, ppm_corr = np.zeros_like(C), np.zeros_like(C)
            subnormal = float(np.nextafter(0.0, 1.0))
            propagated_ppm = 0.0
            for c in data.components:
                w = c.mole_fraction*c.molar_mass_kg_mol/M
                kg = C*w
                mg = kg*1e6
                ppm = (kg/c.molar_mass_kg_mol)*factor*1e6
                other = mix_ppm*c.mole_fraction
                for name, values in (("kg_m3",kg),("mg_m3",mg),("ppmv",ppm)):
                    checked_values(values, f"{c.component_id}.{name}")
                # Roundoff lost in kg allocation propagates through unit factors.
                floor = subnormal * (1 + factor*1e6/c.molar_mass_kg_mol + factor*1e6/M)
                if not math.isfinite(floor):
                    raise DynamicRunError("conversion", "舍入误差传播系数不可表示")
                propagated_ppm += floor
                checks.append(closure(c.component_id+".ppmv_two_paths", ppm, other,
                                      propagated_subnormal=floor))
                checks.append(closure(c.component_id+".mg_roundtrip", mg/1e6, kg,
                                      propagated_subnormal=subnormal))
                kg_sum = _add_neumaier(kg_sum, kg_corr, kg)
                ppm_sum = _add_neumaier(ppm_sum, ppm_corr, ppm)
                species.append(ComponentConcentrations(c.component_id,c.component_name,
                    c.mole_fraction,w,c.molar_mass_kg_mol,
                    Concentrations(readonly(kg),readonly(mg),readonly(ppm)),
                    int(np.count_nonzero((C>0)&(w>0)&((kg==0)|(ppm==0))))))
            kg_sum += kg_corr; ppm_sum += ppm_corr
            checks.append(closure("component_mass_sum", kg_sum, C,
                propagated_subnormal=subnormal*len(species)))
            # Non-exact mole sums are allowed by V19; expose their effect instead
            # of altering fractions or pretending exact molar closure.
            checks.append(closure("component_ppmv_sum", ppm_sum, mix_ppm,
                propagated_subnormal=propagated_ppm,
                input_allowance=mix_ppm*abs(sx-1.0)))
            checks.append(closure("ppmv_sum_with_declared_composition", ppm_sum, mix_ppm*sx,
                propagated_subnormal=propagated_ppm))
            return ConvertedConcentrations(Concentrations(readonly(C),readonly(mix_mg),readonly(mix_ppm)),
                tuple(species),readonly(numerical_underflow),M,sx,data.ambient_temperature_k,
                data.ambient_pressure_pa,tuple(checks))
    except (FloatingPointError, OverflowError) as exc:
        raise DynamicRunError("component_conversion", str(exc)) from exc


@dataclass(frozen=True, slots=True)
class SampledPeak:
    value: float
    unit: str
    scope: str
    species_id: str | None
    output_time_s: float
    evaluation_height_index: int
    evaluation_height_m: float
    global_x_m: float
    global_y_m: float
    grid_i: int
    grid_j: int


def select_sampled_peak(values, X, Y, *, time_s, height_index, height_m,
                        unit="kg/m3", scope="mixture", species_id=None):
    """Exact ties only; larger actual result always precedes time,z,X,Y."""
    checked_values(values, "sampled_peak")
    if values.ndim != 2 or X.shape != values.shape or Y.shape != values.shape:
        raise DynamicRunError("coordinates", "峰值坐标与[Ny,Nx]矩阵形状不一致")
    if not np.all(np.isfinite(X)) or not np.all(np.isfinite(Y)):
        raise DynamicRunError("coordinates", "峰值坐标非有限")
    for name,v in (("time_s",time_s),("height_m",height_m)):
        if type(v) not in (int,float) or not math.isfinite(v) or v < 0:
            raise DynamicRunError(name,"必须为有限非负实数", "input_error")
    if type(height_index) is not int or height_index < 0:
        raise DynamicRunError("height_index","必须为非负整数", "input_error")
    max_value = float(values.max())
    indices = np.argwhere(values == max_value)
    i,j = min(indices, key=lambda ij: (float(X[tuple(ij)]),float(Y[tuple(ij)])))
    return SampledPeak(max_value,unit,scope,species_id,float(time_s),height_index,float(height_m),
        float(X[i,j]),float(Y[i,j]),int(i),int(j))


def peak_order(peak):
    return (-peak.value,peak.output_time_s,peak.evaluation_height_m,
            peak.global_x_m,peak.global_y_m)
