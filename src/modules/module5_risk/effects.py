"""Pure human-effect conversions. Never calls a consequence solver."""
from __future__ import annotations

import math
from typing import Literal
from pydantic import Field

from .contracts import Contract, ConsequenceDataset, EffectConfig, ExposureConfig, Probability, Real, RiskError, Text, number

EFFECT_MODEL_VERSION = "m5_effect_v0.1"
OWNER_PARAMETER_VERSION = "owner_rules_2026_09_26"
THERMAL_EXPOSURE_SECONDS = 20.0
THERMAL_A, THERMAL_B, THERMAL_N = -36.38, 2.56, 4.0 / 3.0
BLAST_A, BLAST_B = -77.1, 6.91


class EffectResult(Contract):
    death_probability: Probability
    probit: Real | None
    converted_intensity: Real | None
    input_unit: Text
    formula_unit: Text
    conversion_factor: Real
    exposure_time_s: Real | None
    model_name: Text
    model_version: Literal["m5_effect_v0.1"] = EFFECT_MODEL_VERSION
    parameter_version: Text
    value_status: Text
    ln_converted_intensity: Real | None = Field(default=None, exclude_if=lambda v: v is None)


def logged_toxic_effect(d, effect, ln_value, value, status, duration, seconds, name):
    """Evaluate a resolved positive concentration too small for the input float unit."""
    if (d.consequence_type != 'toxic_dispersion' or d.result_basis != 'concentration'
            or status != 'natural_underflow' or value != 0 or not math.isfinite(ln_value)
            or ln_value >= 0 or math.exp(ln_value) != 0):
        raise RiskError('input_contract_error', 'ln_value', 'Invalid logged H₂S concentration', stage='effect')
    factor = conversion_factor(d.unit, effect.intensity_unit)
    log_c = ln_value + math.log(factor)
    if ((effect.concentration_min > 0 and log_c < math.log(effect.concentration_min))
            or effect.concentration_max <= 0 or log_c > math.log(effect.concentration_max)):
        raise RiskError('effect_out_of_range','concentration','H₂S浓度超出已批准参数适用范围。',stage='effect')
    probit = (effect.a + effect.b * (effect.n * log_c + math.log(duration))
              if duration > 0 else None)
    return EffectResult(death_probability=probit_to_probability(probit) if probit is not None else 0.,
                        probit=probit, converted_intensity=math.exp(log_c), ln_converted_intensity=log_c,
                        input_unit=d.unit, formula_unit=effect.intensity_unit, conversion_factor=factor,
                        exposure_time_s=seconds, model_name=name, parameter_version=effect.version,
                        value_status=status)


def probit_to_probability(probit: float) -> float:
    """Phi(Pr-5), finite inputs only; double-precision tail saturation is natural."""
    p = number(probit)
    result = 0.5 * math.erfc((5 - p) / math.sqrt(2))
    if not math.isfinite(result) or not 0 <= result <= 1:
        raise RiskError("numerical_error", "death_probability", "Invalid Probit conversion", stage="effect")
    return result


def log_dose_probit(intensity: float, duration: float, a: float, b: float, n: float) -> float:
    """Evaluate ln(C**n*t) in log space, without overflowing a dose intermediate.
    Nonpositive arguments are errors. Explicit physical zero is handled separately
    by evaluate_fatality, before this logarithmic calculation (V1.2 §11.1).
    """
    c,t,a,b,n = (number(v) for v in (intensity,duration,a,b,n))
    if c <= 0 or t <= 0 or b <= 0 or n <= 0:
        raise RiskError("nonpositive_log_argument", "effect", "Intensity, duration, b and n must be positive", stage="effect")
    result = a + b * (n * math.log(c) + math.log(t))
    if not math.isfinite(result):
        raise RiskError("numerical_error", "probit", "Derived Probit is non-finite", stage="effect")
    return result


def conversion_factor(source: str, target: str) -> float:
    units = {"kg/m³": ("mass",1.0),"mg/m³": ("mass",1e-6),"ppmv": ("mole",1.0),"W/m²": ("heat",1.0),"kW/m²": ("heat",1000.0),"Pa": ("pressure",1.0),"kPa": ("pressure",1000.0),"1": ("probability",1.0)}
    if source not in units or target not in units or units[source][0] != units[target][0]:
        raise RiskError("unit_mismatch", "unit", f"No approved conversion {source} -> {target}; use upstream concentration in the configured basis", stage="effect")
    return units[source][1]/units[target][1]


def validate_effect_inputs(dataset: ConsequenceDataset, effect: EffectConfig | None, exposure: ExposureConfig | None) -> None:
    d = ConsequenceDataset.model_validate(dataset)
    effect = EffectConfig.model_validate(effect) if effect is not None else None
    exposure = ExposureConfig.model_validate(exposure) if exposure is not None else None
    if d.consequence_type in ("jet_fire","fireball") and exposure is not None and exposure.exposure_time_s != THERMAL_EXPOSURE_SECONDS:
        raise RiskError("thermal_exposure_mismatch", "exposure_time_s", "Both thermal consequences use exactly 20 seconds, including upstream Pd", stage="effect")
    if d.consequence_type == "toxic_dispersion" and d.time_mode != "steady":
        raise RiskError("dynamic_toxicity_not_enabled", "time_mode", "当前版本未启用动态毒性正式计算", entity_id=d.result_dataset_id, stage="effect")
    if d.result_basis == "death_probability":
        if effect is None or exposure is None or effect.formula_id != "upstream_pd" or effect.approval_status != "approved" or exposure.approval_status != "approved":
            raise RiskError("effect_config_unapproved", "effect_config", "Upstream Pd requires approved matching effect and exposure", stage="effect")
        if d.effect_config_id != effect.effect_config_id or d.exposure_config_id != exposure.exposure_config_id or d.species_id != effect.species_id:
            raise RiskError("traceability_mismatch", "effect_config_id", "Upstream Pd effect/exposure/species mismatch", stage="effect")
        return
    if d.consequence_type == "toxic_dispersion":
        if d.result_basis != "concentration" or d.species_id != "H2S" or d.quantity not in ("mass_concentration","volume_concentration"):
            raise RiskError("unit_mismatch", "quantity", "H2S concentration required, not mixture concentration", stage="effect")
        if effect is None or exposure is None or effect.formula_id != "probit_log_dose_v1" or effect.approval_status != "approved" or exposure.approval_status != "approved":
            raise RiskError("effect_config_unapproved", "effect_config", "Approved H2S coefficients, units, applicability and exposure are required", stage="effect")
        if not effect.duration_min_s <= exposure.exposure_time_s <= effect.duration_max_s:
            raise RiskError("effect_out_of_range", "exposure_time_s", "Exposure outside approved applicability", stage="effect")
        conversion_factor(d.unit,effect.intensity_unit)
        if (d.quantity == "volume_concentration") != (d.unit == "ppmv"):
            raise RiskError("unit_mismatch", "quantity", "Concentration quantity and unit disagree", stage="effect")
    elif d.consequence_type in ("jet_fire","fireball"):
        if d.result_basis != "intensity" or d.quantity != "heat_flux" or d.physical_definition != "incident_heat_flux_at_receptor" or d.time_mode not in ("steady","event_peak"):
            raise RiskError("unit_mismatch", "physical_definition", "Requires published incident receptor heat flux, not surface emission or radii", stage="effect")
        if exposure is not None and exposure.exposure_time_s != THERMAL_EXPOSURE_SECONDS:
            raise RiskError("thermal_exposure_mismatch", "exposure_time_s", "Both thermal consequences use exactly 20 seconds", stage="effect")
        conversion_factor(d.unit,"W/m²")
    elif d.consequence_type == "vce":
        if (d.result_basis,d.quantity,d.physical_definition,d.pressure_basis,d.pressure_phase,d.pressure_statistic,d.pressure_orientation,d.time_mode) != ("intensity","overpressure","positive_phase_peak_side_on_overpressure","gauge","positive","peak","side_on","event_peak"):
            raise RiskError("pressure_semantics_invalid", "pressure_basis", "VCE requires positive-phase peak side-on gauge overpressure", stage="effect")
        conversion_factor(d.unit,"Pa")


def evaluate_fatality(dataset: ConsequenceDataset, value: float, *, value_status: str, effect: EffectConfig | None = None, exposure: ExposureConfig | None = None, ln_value: float | None = None) -> EffectResult:
    d = ConsequenceDataset.model_validate(dataset)
    effect = EffectConfig.model_validate(effect) if effect is not None else None
    exposure = ExposureConfig.model_validate(exposure) if exposure is not None else None
    validate_effect_inputs(d,effect,exposure)
    value = number(value)
    if value < 0 or value_status not in ("valid","exact_zero","natural_underflow") or (value == 0) != (value_status in ("exact_zero","natural_underflow")):
        raise RiskError("input_contract_error", "value", "Inconsistent intensity and value status", stage="effect")
    if d.result_basis == "death_probability":
        if value > 1:
            raise RiskError("range_error", "death_probability", "Pd exceeds one", stage="effect")
        return EffectResult(death_probability=value,probit=None,converted_intensity=None,input_unit="1",formula_unit="1",conversion_factor=1,exposure_time_s=exposure.exposure_time_s,model_name="upstream_pd_no_second_conversion",parameter_version=effect.version,value_status=value_status)
    if d.consequence_type == "toxic_dispersion":
        a,b,n = effect.a,effect.b,effect.n
        unit = effect.intensity_unit
        duration_s = exposure.exposure_time_s
        duration = duration_s/(60 if effect.time_unit == "min" else 1)
        parameter_version = effect.version
        name = "h2s_steady_probit"
        if ln_value is not None:
            return logged_toxic_effect(d,effect,ln_value,value,value_status,duration,duration_s,name)
    elif d.consequence_type in ("jet_fire","fireball"):
        a,b,n = THERMAL_A,THERMAL_B,THERMAL_N
        unit,duration_s,duration = "W/m²",THERMAL_EXPOSURE_SECONDS,THERMAL_EXPOSURE_SECONDS
        parameter_version,name = OWNER_PARAMETER_VERSION,f"{d.consequence_type}_thermal_probit"
    else:
        a,b,n = BLAST_A,BLAST_B,1.0
        unit,duration_s,duration = "Pa",None,1.0
        parameter_version,name = OWNER_PARAMETER_VERSION,"vce_peak_overpressure_probit"
    factor = conversion_factor(d.unit,unit)
    converted = value*factor
    if not math.isfinite(converted):
        raise RiskError("numerical_error", "converted_intensity", "Unit conversion overflow", stage="effect")
    if value > 0 and converted == 0:
        raise RiskError("numerical_error", "converted_intensity", "Positive intensity underflowed during unit conversion; cannot treat as known zero", stage="effect")
    if d.consequence_type == "toxic_dispersion" and converted > 0 and not effect.concentration_min <= converted <= effect.concentration_max:
        raise RiskError("effect_out_of_range", "concentration", "Concentration outside approved applicability; no extrapolation", stage="effect")
    probit = None if converted == 0 else log_dose_probit(converted,duration,a,b,n)
    return EffectResult(death_probability=0 if probit is None else probit_to_probability(probit),probit=probit,converted_intensity=converted,input_unit=d.unit,formula_unit=unit,conversion_factor=factor,exposure_time_s=duration_s,model_name=name,parameter_version=parameter_version,value_status=value_status)
