"""Read-only model-selection advice. Never supplies input to a solver.

Reuse the frozen ideal-gas property assessment and diagnostic admissibility
checks. The displayed rounding boundary is NOT an engineering threshold.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
from types import SimpleNamespace

from contracts.gaussian_transient_plume_input import GasComponent, _compute_regime, _component_errors
from modules.module3_dispersion.degadis.properties import (
    SPECIES, VALIDATED_STATE_VECTORS, _matches_validated_vector, preprocess_single_phase,
)
from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput
from .scenario_workspace import DEGADIS

HEAVY = '建议考虑重气扩散'
LIGHT = '不建议使用重气扩散'
BOUNDARY = '处于临界状态，建议人工判断'
MISSING = '资料不足，无法判断'
OUTSIDE = '当前工况超出现有重气模型适用范围'
AIR_MOLAR_MASS_G_MOL = 28.97


def composition_advice(record):
    """Screen only the formally adopted mol% vector, with the existing property library.

    No state, density, source term or solver applicability is inferred here. The
    saved composition has already passed the existing normalisation workflow.
    """
    from .scenario_sources import gas_components
    from common.gas_identity import canonical_components, fingerprint
    rows = gas_components(record)
    canonical = canonical_components(rows)
    total = math.fsum(row['mole_fraction'] for row in rows)
    mass = math.fsum(row['mole_fraction'] / total * row['molar_mass_kg_mol'] * 1000
                     for row in rows)
    return dict(molar_mass_g_mol=mass, heavy=mass > AIR_MOLAR_MASS_G_MOL,
                fingerprint=fingerprint(canonical))


def composition_mass_text(mass):
    text = f'{mass:.2f}'
    if mass > AIR_MOLAR_MASS_G_MOL and float(text) <= AIR_MOLAR_MASS_G_MOL:
        text = repr(mass)
    return text


def composition_notice(result):
    return (f'该气体平均摩尔质量为 {composition_mass_text(result["molar_mass_g_mol"])} g/mol，'
            f'高于空气参考值{AIR_MOLAR_MASS_G_MOL:g} g/mol。该气体按重气处理。'
            '新建该井站的泄漏扩散场景时，系统将自动选择“重气扩散”。')


def composition_changed(previous, saved):
    from .scenario_sources import gas_components
    from common.gas_identity import compare_components
    if previous is None:
        return True
    return compare_components(gas_components(previous), gas_components(saved)).status != 'compatible'

SCOPE_NOTICE = '当前工况超出DEGADIS受限诊断的适用范围，建议采用其他方法进一步分析。'
KEYS = ('components','source_temperature_k','ambient_temperature_k','ambient_pressure_pa',
        'ambient_pressure_pa_a','surface_temperature_k','relative_humidity_percent',
        'source_height_m','source_geometry','phase_state','contains_liquid','contains_droplets',
        'contains_aerosol','contains_condensate','phase_change_allowed','premixed_air_mass_fraction',
        'ground_water_transfer_enabled','release_start_time_s','release_end_time_s')


def signature(values):
    # A reference to the adopted composition, not a second composition table.
    payload={k:values[k] for k in KEYS if k in values}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,allow_nan=False).encode()).hexdigest()


def positive(value):
    return type(value) in (int,float) and math.isfinite(value) and value>0


def density_advice(ratio,precision):
    if precision is not True or round(ratio,4)==1.0:return BOUNDARY
    return HEAVY if ratio>1 else LIGHT


def assess(values, conditions, *, source='当前场景保存的气质', mode=None):
    """Conservative advice with explicit unknowns and no ambient defaults."""
    v=deepcopy(values); c=deepcopy(conditions)
    evidence=[]; missing=[]; outside=[]
    result=dict(status=MISSING, recommended_model=None, evidence=evidence, missing=missing,
                conditions=c, source=source, input_signature=signature(v),
                assessed_at=datetime.now(timezone.utc).isoformat(), method='existing_property_screen_v1',
                density_ratio=None, preliminary=False)
    ts=v.get('source_temperature_k',c.get('release_temperature_k'))
    ta=v.get('ambient_temperature_k'); pressure=v.get('ambient_pressure_pa_a',v.get('ambient_pressure_pa'))
    result['state']={k:x for k,x in dict(release_temperature_k=ts,ambient_temperature_k=ta,
                        ambient_pressure_pa=pressure).items() if x is not None}
    evidence.append('气质来源：'+source)
    evidence.append('现有模型：DEGADIS受限诊断；仅覆盖已登记的组分与状态，不能据密度大小扩大适用范围。')
    for key,title in [('site','平坦开阔、无明显障碍物影响'),('uniform_wind','风场可近似为均匀风'),
                      ('supported_release','释放形式符合现有受限诊断支持范围'),('single_gas','不涉及液滴、两相闪蒸或相变')]:
        if c.get(key) is False:outside.append(title+'：不符合')
        elif c.get(key) is not True:missing.append(title+'的确认')
        else:evidence.append(title+'：已确认')
    if v.get('phase_state') not in (None,'single_gas') or any(v.get(k) is True for k in
            ('contains_liquid','contains_droplets','contains_aerosol','contains_condensate','phase_change_allowed','ground_water_transfer_enabled')):
        outside.append('释放过程涉及当前诊断不支持的相态或地表水传递。')
    if positive(v.get('source_height_m')):outside.append('当前为高架释放，尚未得到现有地面受限诊断的支持确认。')
    if v.get('premixed_air_mass_fraction') not in (None,0):outside.append('当前诊断不支持预混环境空气。')
    if c.get('post_release') is not True:missing.append('温度对应释放后、接近环境压力状态的确认')
    if not positive(ts):missing.append('释放后的气体温度')
    if not positive(ta):missing.append('环境温度')
    if not positive(pressure):missing.append('环境绝对压力')
    if c.get('source_current') is False:missing.append('当前气质来源核对（基础资料已更新，请先重新采用）')
    rows=v.get('components')
    try:
        if not rows:raise ValueError('missing composition')
        components=[]
        for row in rows:
            code=row.get('component_id')
            mass=row.get('molar_mass_kg_mol')
            if mass is None and code in SPECIES:mass=SPECIES[code].molecular_weight_kg_mol
            components.append(GasComponent(component_id=code,component_name=row.get('component_name') or code,
                              mole_fraction=row.get('mole_fraction'),molar_mass_kg_mol=mass))
        components=tuple(components)
        if _component_errors(components):raise ValueError('invalid composition')
    except (ValueError,TypeError,KeyError):
        components=None;missing.append('完整有效的摩尔组分及已有物性资料（不自动补零或归一化）')
    ratio=None
    if components and positive(ta) and positive(pressure):
        ambient=_compute_regime(components,ta,pressure)
        result['mixture_molar_mass_kg_mol']=ambient.mixture_molar_mass_kg_mol
        evidence.append(f'混合气体分子量：{ambient.mixture_molar_mass_kg_mol*1000:.6g} g/mol。')
        reliable=positive(ts) and c.get('post_release') is True
        gas=_compute_regime(components,ts if reliable else ta,pressure)
        ratio=gas.source_density_kg_m3/ambient.air_density_kg_m3
        result.update(density_ratio=ratio,gas_density_kg_m3=gas.source_density_kg_m3,
                      air_density_kg_m3=ambient.air_density_kg_m3,preliminary=not reliable)
        evidence.append(f'环境温度：{ta-273.15:.2f} ℃；环境绝对压力：{pressure:.8g} Pa。')
        if reliable:evidence.append(f'释放后温度：{ts-273.15:.2f} ℃；气体按环境压力计算。')
        else:evidence.append('仅按组分初步筛选：气体和空气均取环境温度、环境压力；不是释放后状态的最终判断。')
        evidence.append(f'密度比 = 气体密度 {gas.source_density_kg_m3:.8g} kg/m³ ÷ 干空气密度 {ambient.air_density_kg_m3:.8g} kg/m³ = {ratio:.8g}（判界显示值：{ratio:.4f}）。')
        evidence.append('复用现有理想气体物性计算；干空气参照。判界采用显示到小数点后4位的分辨率，舍入为1.0000时仅提示人工判断；不另设经验系数。')
    # Do not invent a general DEGADIS envelope: retain its actual discrete scope.
    if components and positive(ts) and positive(ta) and positive(pressure):
        composition={x.component_id:x.mole_fraction for x in components if x.mole_fraction>0}
        if set(composition)-set(SPECIES):outside.append('所含组分超出现有DEGADIS已登记物性范围。')
        else:
            state=dict(v,source_temperature_k=ts,ambient_temperature_k=ta,ambient_pressure_pa_a=pressure)
            for k in ('surface_temperature_k','relative_humidity_percent'):
                if k not in state and k in c:state[k]=c[k]
            absent=[k for k in ('surface_temperature_k','relative_humidity_percent') if type(state.get(k)) not in (int,float) or not math.isfinite(state[k])]
            if absent:missing.append('重气诊断范围核对所需的地表温度、相对湿度')
            else:
                matched=any(_matches_validated_vector(SimpleNamespace(**dict(state,case_id=key)),composition)
                            for key in VALIDATED_STATE_VECTORS)
                if not matched:outside.append('组分与温度、压力、湿度组合不在现有受限诊断已验证范围内。')
    if mode==DEGADIS:
        try:
            check=preprocess_single_phase(DiagnosticProjectInput.from_dict(v))
            for issue in check.errors:
                if issue.code in ('water_condensation_detected','water_condensation_margin_insufficient'):
                    outside.append('现有物性检查发现凝结风险或凝结裕量不足。')
                elif issue.category in ('input','input_error'):missing.append('现有重气输入尚未通过完整性检查')
        except (ValueError,TypeError,KeyError,AttributeError):missing.append('完整的现有重气诊断输入')
    if outside:result['status']=OUTSIDE;evidence.extend(outside);evidence.append(SCOPE_NOTICE)
    elif missing:result['status']=MISSING
    elif ratio is not None:
        result['status']=density_advice(ratio,c.get('precision'))
        if result['status']==HEAVY:result['recommended_model']=DEGADIS
    if result['status']==BOUNDARY:evidence.append('输入精度未确认，或密度比在显示分辨率下不能与1区分，请人工判断。')
    if ratio is not None and ratio<=1:evidence.append('按上述密度条件不建议使用重气扩散；稳态高斯或动态烟羽仍由用户按泄漏过程选择。')
    result['missing']=list(dict.fromkeys(missing))
    return result
