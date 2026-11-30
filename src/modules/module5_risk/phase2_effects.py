"""Restricted V1.3 effect policy over the existing pure Probit implementation."""
import math
from .contracts import ConsequenceDataset, EffectConfig, ExposureConfig, RiskError, number
from .effects import (EffectResult, evaluate_fatality, validate_effect_inputs,
                      conversion_factor, logged_toxic_effect, THERMAL_EXPOSURE_SECONDS)
from .phase2_contracts import ExposureV13, ExposureAudit

H2S_PARAMETER_VERSION = 'gbt37243_2019_h2s_owner_20260926'
H2S_MAX_DURATION_S = 1800.0


def validate_phase2_effect(d: ConsequenceDataset, effect: EffectConfig | None,
                           exposure: ExposureV13 | None) -> ExposureConfig | None:
    """Return an explicit effective-duration legacy value object, not new physics."""
    d = ConsequenceDataset.model_validate(d)
    effect = EffectConfig.model_validate(effect) if effect is not None else None
    exposure = ExposureV13.model_validate(exposure) if exposure is not None else None
    if d.result_basis not in ('concentration','intensity'):
        raise RiskError('unsupported_result_basis','result_basis','V1.3 does not accept external dose or death probability',stage='effect')
    if d.time_mode == 'series' or 'transient' in d.model_version or 'puff' in d.model_version:
        raise RiskError('dynamic_toxicity_not_enabled','time_mode','Dynamic toxicity, including screening, is not enabled',stage='effect')
    effective = None
    if d.consequence_type == 'toxic_dispersion':
        if effect is None or exposure is None:
            raise RiskError('exposure_missing','exposure_config','Explicit H2S effect and exposure are required',stage='effect')
        if (effect.formula_id,effect.a,effect.b,effect.n,effect.intensity_unit,effect.time_unit) != (
                'probit_log_dose_v1',-11.5,1.0,1.9,'mg/m³','min'):
            raise RiskError('effect_config_unapproved','effect_config','Only the confirmed H2S mg/m3/min parameter profile is enabled',stage='effect')
        if d.species_id!='H2S' or d.result_basis!='concentration' or d.quantity!='mass_concentration' or d.time_mode!='steady' or d.physical_definition!='H2S_mass_concentration_at_receptor':
            raise RiskError('unit_mismatch','quantity','Only steady H2S mass concentration is supported',stage='effect')
        if effect.approval_status!='approved' or exposure.approval_status!='approved':
            raise RiskError('effect_config_unapproved','approval_status','Effect/exposure approval is required',stage='effect')
        conversion_factor(d.unit,'mg/m³')
        duration = min(exposure.exposure_time_s,H2S_MAX_DURATION_S)
        if duration == 0:
            # This path has its own positive evidence and never enters ln(0).
            if not exposure.zero_exposure_evidence_id:
                raise RiskError('exposure_missing','zero_exposure_evidence_id','Zero exposure evidence required')
            return None
        effective = ExposureConfig(exposure_config_id=exposure.exposure_config_id,version=exposure.version,
            exposure_time_s=duration,duration_source_id=exposure.duration_source_id,approval_status=exposure.approval_status)
    elif exposure is not None:
        if d.consequence_type in ('jet_fire','fireball') and exposure.exposure_time_s != THERMAL_EXPOSURE_SECONDS:
            raise RiskError('thermal_exposure_mismatch','exposure_time_s','Thermal duration is fixed to 20 seconds',stage='effect')
        if exposure.exposure_time_s>0:
            effective = ExposureConfig(**exposure.model_dump(exclude={'zero_exposure_evidence_id'}))
    validate_effect_inputs(d,effect,effective)
    return effective


def evaluate_phase2_fatality(d: ConsequenceDataset, value: float, *, value_status: str,
                             effect: EffectConfig | None, exposure: ExposureV13 | None,
                             ln_value: float | None = None) -> EffectResult:
    effective = validate_phase2_effect(d,effect,exposure)
    value = number(value)
    if value<0 or value_status not in ('valid','exact_zero','natural_underflow') or ((value==0)!=(value_status in ('exact_zero','natural_underflow'))):
        raise RiskError('input_contract_error','value','Value and physical validity status disagree',stage='effect')
    if d.consequence_type=='toxic_dispersion' and exposure.exposure_time_s==0:
        if ln_value is not None:
            return logged_toxic_effect(d,effect,ln_value,value,value_status,0.,0.,'h2s_proven_zero_exposure')
        factor = conversion_factor(d.unit,'mg/m³')
        c = value*factor
        if not math.isfinite(c) or (value>0 and c==0):
            raise RiskError('numerical_error','concentration','Conversion overflow/underflow',stage='effect')
        if c>0 and not effect.concentration_min<=c<=effect.concentration_max:
            raise RiskError('effect_out_of_range','concentration','Concentration outside explicit applicability',stage='effect')
        return EffectResult(death_probability=0,probit=None,converted_intensity=c,input_unit=d.unit,
            formula_unit='mg/m³',conversion_factor=factor,exposure_time_s=0,model_name='h2s_proven_zero_exposure',
            parameter_version=effect.version,value_status=value_status)
    return evaluate_fatality(d,value,value_status=value_status,effect=effect,exposure=effective,ln_value=ln_value)


def exposure_audit(scenario_id: str, kind: str, exposure: ExposureV13 | None) -> ExposureAudit:
    raw = exposure.exposure_time_s if exposure else None
    if kind=='toxic_dispersion':
        return ExposureAudit(scenario_id=scenario_id,exposure_config_id=exposure.exposure_config_id,
            raw_duration_s=raw,effective_duration_s=min(raw,H2S_MAX_DURATION_S),
            reason='h2s_30min_model_cap' if raw>H2S_MAX_DURATION_S else 'proven_zero_exposure' if raw==0 else 'explicit_duration',
            evidence_id=exposure.zero_exposure_evidence_id if raw==0 else exposure.duration_source_id)
    return ExposureAudit(scenario_id=scenario_id,exposure_config_id=exposure.exposure_config_id if exposure else None,
        raw_duration_s=raw,effective_duration_s=20 if kind in ('jet_fire','fireball') else None,
        reason='owner_fixed_20s' if kind in ('jet_fire','fireball') else 'vce_duration_not_applicable',
        evidence_id='owner_rules_2026_09_26')
