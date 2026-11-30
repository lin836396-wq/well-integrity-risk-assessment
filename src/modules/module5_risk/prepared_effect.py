"""V1.4 per-source scalar evaluator, validated once before point iteration.

Uses the existing coefficients, conversion and Probit primitives. The complete
dataset/publication is checked by the request boundary, not copied per cell.
"""
import math
from .contracts import RiskError,number
from .effects import (EffectResult,conversion_factor,log_dose_probit,probit_to_probability,logged_toxic_effect,
    THERMAL_A,THERMAL_B,THERMAL_N,BLAST_A,BLAST_B,OWNER_PARAMETER_VERSION)
from .phase2_effects import validate_phase2_effect


class PreparedEffect:
    def __init__(self,d,effect=None,exposure=None,thermal=None):
        effective=validate_phase2_effect(d,effect,exposure)
        self.d=d;self.effect=effect;self.thermal=thermal
        if d.consequence_type=='toxic_dispersion':
            self.a,self.b,self.n=effect.a,effect.b,effect.n
            self.unit=effect.intensity_unit;self.seconds=min(exposure.exposure_time_s,1800.)
            self.duration=self.seconds/60.;self.version=effect.version
            self.name='h2s_proven_zero_exposure' if self.seconds==0 else 'h2s_steady_probit'
        elif d.consequence_type in ('jet_fire','fireball'):
            if thermal is None:raise ValueError('缺少V1.4显式热暴露配置。')
            self.a,self.b,self.n=THERMAL_A,THERMAL_B,THERMAL_N
            self.unit='W/m²';self.seconds=thermal.effective_time_s;self.duration=self.seconds
            self.version='owner_v1.4_explicit_capped_20s';self.name=d.consequence_type+'_explicit_exposure'
        else:
            self.a,self.b,self.n=BLAST_A,BLAST_B,1.
            self.unit='Pa';self.seconds=None;self.duration=1.
            self.version=OWNER_PARAMETER_VERSION;self.name='vce_peak_overpressure_probit'
        self.factor=conversion_factor(d.unit,self.unit)

    def evaluate(self,value,status,ln_value=None):
        value=number(value)
        if value<0 or status not in ('valid','exact_zero','natural_underflow') or ((value==0)!=(status in ('exact_zero','natural_underflow'))):
            raise RiskError('input_contract_error','value','后果数值与有效状态不一致。')
        if ln_value is not None:
            return logged_toxic_effect(self.d,self.effect,ln_value,value,status,self.duration,self.seconds,self.name)
        c=value*self.factor
        if not math.isfinite(c) or (value>0 and c==0):raise RiskError('numerical_error','converted_intensity','后果单位换算溢出，不能作为零值。')
        if self.d.consequence_type=='toxic_dispersion' and c>0 and not self.effect.concentration_min<=c<=self.effect.concentration_max:
            raise RiskError('effect_out_of_range','concentration','H₂S浓度超出已批准参数适用范围，不外推。')
        probit=None if c==0 or self.duration==0 else log_dose_probit(c,self.duration,self.a,self.b,self.n)
        return EffectResult(death_probability=0. if probit is None else probit_to_probability(probit),probit=probit,
            converted_intensity=c,input_unit=self.d.unit,formula_unit=self.unit,conversion_factor=self.factor,
            exposure_time_s=self.seconds,model_name=self.name,parameter_version=self.version,value_status=status)
