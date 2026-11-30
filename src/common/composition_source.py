"""Additive composition provenance contract; frozen solver inputs are unchanged."""
from enum import StrEnum
from types import SimpleNamespace
from common.gas_identity import canonical_components, fingerprint, ALIASES

class CompositionSource(StrEnum):
    LINKED_DISPERSION='linked_dispersion'
    CURRENT_BASE_DATA='current_base_data'
    CUSTOM_COMPOSITION='custom_composition'

VERSION='composition_source_v1'

def rows_from_percent(percent, c6_mass=None):
    from common.fuel_composition import MOLAR_MASS
    masses={**MOLAR_MASS,'CH4':MOLAR_MASS['C1'],'O2':31.9988,'C6+':c6_mass}
    rows=[]
    for code,value in percent.items():
        stable=ALIASES.get(code,code)
        mass=masses.get(stable)
        rows.append(dict(component_id=stable,mol_percent=value,molar_mass_kg_mol=None if mass is None else mass/1000))
    canonical=canonical_components(rows,unit='mol%')
    return [dict(component_id=r['component_id'],component_name=r['component_id'],mole_fraction=r['mol_percent']/100,
                 molar_mass_kg_mol=r['molar_mass_kg_mol']) for r in canonical['components']]

def percent_from_rows(rows):
    value=canonical_components(rows)
    return {('C1' if r['component_id']=='CH4' else r['component_id']):r['mol_percent'] for r in value['components']}

def derived(rows):
    from contracts.m3_input import GasComponent
    from services.mixture_flammability import mixture_trace
    from common.fuel_composition import properties, VERSION as FUEL_VERSION
    values=percent_from_rows(rows)
    trace=mixture_trace(SimpleNamespace(components=tuple(GasComponent.model_validate(r) for r in rows)))
    return dict(**properties(values),flammability=trace,fuel_method_version=FUEL_VERSION,
                flammability_method_version=trace['dataset_version'])

def source_snapshot(mode,rows,*,record_id=None,record_version=None,source_task_id=None,
                    workspace_id,region_id,region_version,station_id,normalization='none',record=None):
    mode=CompositionSource(mode).value
    identity=canonical_components(rows)
    if mode=='linked_dispersion' and not source_task_id:raise ValueError('扩散继承必须有不可变任务ID。')
    if mode!='linked_dispersion' and source_task_id:raise ValueError('独立组成不能绑定扩散浓度场。')
    return dict(contract_version=VERSION,source_mode=mode,components=rows,physical_fingerprint=fingerprint(identity),
                canonical=identity,normalization=normalization,source_record_id=record_id,source_record_version=record_version,
                source_task_id=source_task_id,workspace_id=workspace_id,region_id=region_id,region_version=region_version,
                station_id=station_id,derived_parameters=derived(rows),record=record)

def validate_snapshot(value,*,workspace_id,region_id,region_version,station_id):
    if not isinstance(value,dict) or value.get('contract_version')!=VERSION:
        raise ValueError('历史来源信息不完整，请明确选择天然气组成来源。')
    for key,expected in dict(workspace_id=workspace_id,region_id=region_id,region_version=region_version,station_id=station_id).items():
        if value.get(key)!=expected:raise ValueError('天然气组成不属于当前项目、区域或井站，请重新选择来源。')
    CompositionSource(value['source_mode'])
    if fingerprint(canonical_components(value['components']))!=value['physical_fingerprint']:
        raise ValueError('天然气组成内容指纹不一致。')
    if derived(value['components'])!=value['derived_parameters']:raise ValueError('组分派生参数与实际组成不一致。')
    return value

def describe_saved(request):
    """Read-only result description. Never fills historical gaps from current M1."""
    source=request.get('metadata',{}).get('composition_source')
    if source:
        rows=source['components'];mode=source['source_mode']
        labels={'linked_dispersion':'所选稳态扩散结果','current_base_data':'计算时的基础数据','custom_composition':'用户自定义'}
        return '\n本次计算采用的天然气组成（'+labels[mode]+'）：'+ '；'.join(f"{r['component_id']}={r['mole_fraction']*100:.12g} mol%" for r in rows)+'。\n组分指纹：'+source['physical_fingerprint']
    inputs=request.get('inputs',{});fuel=inputs.get('fuel_composition')
    if fuel:
        return '\n本次计算采用的天然气组成（由历史计算输入核对）：'+'；'.join(f'{k}={v:.12g} mol%' for k,v in fuel['adopted_mol_percent'].items() if v>0)
    rows=inputs.get('components') or inputs.get('snapshot',{}).get('components')
    if rows:
        try:value=canonical_components(rows)
        except ValueError:return '\n历史来源信息不完整。'
        return '\n本次计算采用的天然气组成（由历史计算输入核对）：'+'；'.join(f"{r['component_id']}={r['mol_percent']:.12g} mol%" for r in value['components'])
    if inputs.get('input_schema_version')=='m4_jet_fire_input_v1.0':
        return f"\n本次计算采用的天然气组成（历史二元输入）：CH4={inputs['ch4_mole_percent']} mol%；H2S={inputs['h2s_mole_percent']} mol%。历史来源模式未记录。"
    return '\n历史来源信息不完整；未以当前基础数据反推。'
