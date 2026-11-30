"""New desktop jet-fire inputs: derive CT once from saved M1 gas data.

The frozen M4 input and solver remain readable for historical calculations.
New multi-component snapshots carry a separate schema/model version.
"""
from __future__ import annotations

import math
from common.fuel_composition import FuelComposition, properties, LIMITATION

AIR_OXYGEN_MOLE_FRACTION = 0.21
METHOD_VERSION = 'jet_ct_stoichiometric_v1'
# M1 component codes, never translated labels or table positions.
OXYGEN_DEMAND = {
    'C1': 2.0, 'C2': 3.5, 'C3': 5.0, 'iC4': 6.5, 'nC4': 6.5,
    'iC5': 8.0, 'nC5': 8.0, 'nC6': 9.5, 'H2S': 1.5, 'H2': 0.5,
    'CO2': 0.0, 'N2': 0.0, 'He': 0.0, 'H2O': 0.0,
}


def fuel_coefficient(mol_percent):
    """Return unrounded stoichiometry and its full composition provenance."""
    prefix = '无法自动计算燃料摩尔系数：'
    properties(mol_percent)  # Reject premixed O2 and uncharacterised C6+ explicitly.
    if not isinstance(mol_percent, dict) or not mol_percent:
        raise ValueError(prefix + '天然气组成不存在，请先在基础数据管理保存并关联井站。')
    for code, value in mol_percent.items():
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value < 0 or value > 100):
            raise ValueError(prefix + f'组分 {code} 的含量必须为0～100之间的有限数值。')
    if abs(math.fsum(mol_percent.values()) - 100.0) > 1e-8:
        raise ValueError(prefix + '实际采用的天然气组成合计必须为100 mol%，请检查基础数据。')
    unsupported = [code for code, value in mol_percent.items()
                   if value > 0 and code not in OXYGEN_DEMAND]
    if unsupported:
        raise ValueError(prefix + '天然气组成中包含尚未支持的组分 ' + '、'.join(unsupported)
                         + '；C6+平均摩尔质量不能确定完全燃烧反应，请先检查基础数据中的天然气组成。')
    oxygen = math.fsum(value / 100.0 * OXYGEN_DEMAND.get(code, 0.0)
                       for code, value in mol_percent.items())
    if oxygen <= 0:
        raise ValueError(prefix + '天然气组成中没有可燃组分，请检查基础数据。')
    ct = 1.0 / (1.0 + oxygen / AIR_OXYGEN_MOLE_FRACTION)
    if not math.isfinite(ct) or ct <= 0:
        raise ValueError(prefix + '计算结果不是有限正数，请检查天然气组成。')
    return dict(method_version=METHOD_VERSION, adopted_mol_percent=dict(mol_percent),
                oxygen_demand_mol_per_mol_fuel=oxygen,
                air_oxygen_mole_fraction=AIR_OXYGEN_MOLE_FRACTION,
                fuel_molar_coefficient=ct, formula='CT=1/(1+sum(y_i*nu_O2_i)/0.21)')


def resolve_gas(session, region, well, preferred_id=None):
    from .scenario_sources import ScenarioSourceCatalog
    if well is None:
        raise ValueError('无法自动计算燃料摩尔系数：请先选择已关联天然气组成的井站。')
    catalog = ScenarioSourceCatalog(session)
    if preferred_id and not any(r.composition_id == preferred_id
                                for r in catalog.gas_records(region, well.station_id)):
        raise ValueError('无法自动计算燃料摩尔系数：原采用天然气组成已不再关联当前井站，请在基础数据管理核对并重新选择井站。')
    resolution = catalog.current_gas(region, well.station_id, preferred_id)
    if resolution.record is None:
        raise ValueError('无法自动计算燃料摩尔系数：' + resolution.message)
    return resolution.record


def composition_snapshot(record):
    return FuelComposition(composition_id=record.composition_id,composition_version=record.version,
        composition_sha256=record.content_sha256,composition_name=record.name,
        workspace_id=record.owner_workspace_id,region_id=record.region_record_id,
        region_version=record.region_version,station_ids=record.station_ids,
        adopted_mol_percent=dict(record.adopted_mol_percent))


def assemble_jet_fuel(values, record):
    """Only new scene preparation calls this; legacy CT is unconditionally replaced."""
    trace = fuel_coefficient(record.adopted_mol_percent)
    extra = [code for code, value in record.adopted_mol_percent.items()
             if value > 0 and code not in ('C1', 'H2S')]
    composition=composition_snapshot(record)
    trace.update(composition_id=record.composition_id, composition_version=record.version,
                 composition_sha256=record.content_sha256, composition_name=record.name,
                 workspace_id=record.owner_workspace_id, region_id=record.region_record_id,
                 region_version=record.region_version, station_ids=list(record.station_ids))
    result = dict(values)
    result.update(fuel_molar_coefficient=trace['fuel_molar_coefficient'],
                  ch4_mole_percent=record.adopted_mol_percent['C1'],
                  h2s_mole_percent=record.adopted_mol_percent['H2S'])
    result.update(fuel_name=record.name,fuel_composition=composition.model_dump(mode='json'),
                  input_schema_version='m4_jet_fire_input_v1.1',
                  model_version='m4_jet_fire_multicomponent_v1.1')
    trace.update(whole_stream_properties=composition.properties(),limitation=LIMITATION,
                 heat_basis='kJ per kg of whole released stream; manually supplied')
    return result, trace


def coefficient_basis(trace):
    return (f"天然气组成：{trace['composition_name']}（第{trace['composition_version']}版）；"
            f"理论耗氧量 {trace['oxygen_demand_mol_per_mol_fuel']:.12g} mol/mol；"
            f"空气氧气摩尔分数0.21；自动 CT={trace['fuel_molar_coefficient']:.12g}。"
            f"{trace['formula']}；方法 {trace['method_version']}。")
