"""Desktop screening profile, versioned separately from historic user profiles.

V1.4 sections 5.2/11.4 and the existing owner-confirmed V1.3 policy agree on
coefficients, units and time cap. The document specifies no empirical
concentration interval. Bounds below describe finite numerical representation,
NOT a newly claimed experimental applicability range. Outputs stay screening.
"""
import hashlib
import json
import math
import sys

VERSION = 'h2s_owner_v14_builtin_20261017'
SOURCE = 'builtin:' + VERSION
DETAILS = ('硫化氢稳态毒性模型：Pr = −11.5 + ln(C^1.9 × t)，'
           'Pd = 0.5 × [1 + erf((Pr−5)/√2)]。C为H₂S质量浓度mg/m³，'
           't为min，本次稳态风险输入须大于0且不超过30 min；kg/m³由程序乘10⁶转换。'
           '来源：模块5技术说明书V1.4第5.2、11.4节（引用GB/T 37243—2019表H.2），'
           '与既有负责人确认V1.3参数一致。仅稳态H₂S内测筛查；'
           '文档未给出经验浓度上下界，数值边界仅为有限浮点表示范围，不代表正式工程适用域。'
           '零浓度采用零死亡概率，未知浓度仍为未知。'
           '点火分支及其频率依据见本次事故场景记录。')


def profile():
    effect = dict(effect_config_id=SOURCE, version=VERSION,
        formula_id='probit_log_dose_v1', species_id='H2S', a=-11.5,b=1.,n=1.9,
        intensity_unit='mg/m³',time_unit='min',concentration_min=0.,
        concentration_max=sys.float_info.max,duration_min_s=math.ulp(0.),
        duration_max_s=1800.,source_record_id=SOURCE,approval_status='approved',
        validity_record_id=SOURCE+':screening_numeric_domain_not_empirical_limits')
    # This is the validated model-cap configuration. The user's actual duration
    # is required separately in ToxicExposure and recorded in the exposure audit.
    exposure=dict(exposure_config_id=SOURCE+':cap',version=VERSION,
        exposure_time_s=1800.,duration_source_id=SOURCE,approval_status='approved',
        zero_exposure_evidence_id=None)
    digest=hashlib.sha256(json.dumps(dict(effect=effect,exposure=exposure),
        sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
    source=dict(record_id=SOURCE,version=VERSION,locator=DETAILS,sha256_value=digest,
        approval_status='approved',approval_record_id='owner_v14_coefficients_and_user_20261017_builtin_screening')
    return dict(effect=effect,exposure=exposure,sources=[source])
