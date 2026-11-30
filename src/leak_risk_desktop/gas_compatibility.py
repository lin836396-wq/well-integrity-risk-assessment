"""Compatibility facade; all modules share common.gas_identity."""
from common.gas_identity import *

def model_components(model, rows):
    """Resolve masses from the DEGADIS fixed library, never from current M1."""
    if model != 'degadis_diagnostic_v0.1.2' or not rows:
        return rows
    from modules.module3_dispersion.degadis.properties import SPECIES
    return [dict(row, molar_mass_kg_mol=SPECIES[row['component_id']].molecular_weight_kg_mol)
            if row.get('component_id') in SPECIES and 'molar_mass_kg_mol' not in row else row
            for row in rows]


def request_compatibility(session,request,region=None,well=None):
    """Use verified request.inputs only; never infer history from current M1."""
    from .scenario_sources import ScenarioSourceCatalog,gas_components
    if session.document is None or request.get('workspace_id')!=session.document.workspace_id:
        return Compatibility('unverifiable','任务不属于当前项目。')
    refs=[x for x in request.get('metadata',{}).get('source_records',[]) if x.get('source_type')=='m1_region_selection']
    if len(refs)!=1:return Compatibility('unverifiable','缺少唯一项目/区域/井站来源。')
    ref=refs[0]
    try:
        catalog=ScenarioSourceCatalog(session)
        region=region or catalog.region(ref['record_id'],int(ref['version']))
        station=ref['station_id']
        if (ref['record_id'],int(ref['version']))!=(region.aggregate_id,region.version) or (well is not None and station!=well.station_id):
            return Compatibility('unverifiable','所选结果的区域、版本或井站不属于当前选择。')
        if not any(s.station_id==station for s in region.stations):return Compatibility('unverifiable','井站不属于当前区域。')
        gas=catalog.current_gas(region,station)
        if gas.record is None:return Compatibility('unverifiable','当前气质无法核验：'+gas.message)
        return compare_components(gas_components(gas.record),
            model_components(request.get('model'),request.get('inputs',{}).get('components')))
    except (ValueError,KeyError,TypeError,OSError) as e:
        return Compatibility('unverifiable',str(e))
