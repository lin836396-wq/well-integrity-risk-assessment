"""Risk-position H2S publication from an immutable steady M3 snapshot.

Uses the existing M3 point evaluator, not a new dispersion run or display field.
No persistent/global cache: prepared samples belong to one versioned request.
"""
import hashlib
import json
import numpy as np
from contracts.m3_input import M3InputSnapshot, LOW_WIND_THRESHOLD_M_S
from modules.module3_dispersion.kernel import (transform_to_wind_coordinates,
    IDEAL_GAS_CONSTANT_J_MOL_K, NEAR_SOURCE_DISTANCE_M)
from modules.module5_risk.contracts import ConsequenceValue
from modules.module5_risk.local_frame import same_frame
from modules.module5_risk.prepared_mapping import PreparedMapper
from services.module3_vce_adapter import evaluate_steady_mixture_kg_m3

METHOD = 'm3_snapshot_h2s_point_query_v1'


def prepare_steady_h2s(dataset, snapshot_bytes, grid, *, progress=None, cancel=None):
    """Reuse valid same-height samples; query missing supported positions only."""
    s=M3InputSnapshot.model_validate_json(snapshot_bytes)
    if (dataset.model_version!='gaussian_briggs_v1.1' or dataset.species_id!='H2S'
            or dataset.unit!='kg/m³' or dataset.source_scenario_id!=s.scenario_id
            or dataset.input_sha256!=hashlib.sha256(snapshot_bytes).hexdigest()):
        raise ValueError('H₂S高度对齐：来源结果与保存的稳态输入快照不匹配。')
    crs=json.dumps(s.coordinate_system.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':'))
    if not same_frame(crs,grid.crs_definition) or not same_frame(crs,dataset.grid.crs_definition):
        raise ValueError('H₂S高度对齐：项目坐标基准不一致，不能直接采用坐标和高度。')
    components=list(s.components)
    if sum(c.component_id=='H2S' for c in components)!=1:
        raise ValueError('H₂S高度对齐：原输入快照缺少唯一硫化氢组分。')
    fractions=np.array([c.mole_fraction for c in components]); masses=np.array([c.molar_mass_kg_mol for c in components])
    molar_mass=float(np.sum(fractions*masses))
    h2s=next(i for i,c in enumerate(components) if c.component_id=='H2S')
    mass_fraction=float(fractions[h2s]*masses[h2s]/molar_mass)
    mapper=PreparedMapper(dataset,grid,'bilinear_valid')
    records=[];pending=[];reused=0
    for p in grid.points:
        if cancel and cancel():raise InterruptedError('H₂S浓度取值已取消')
        m=mapper.map(p)
        if m.value is not None:
            records.append(ConsequenceValue(point_id=p.point_id,value=m.value,value_status=m.value_status,source_state=m.source_state));reused+=1
        elif not (s.domain_x_min_m<=p.global_x_m<=s.domain_x_max_m and s.domain_y_min_m<=p.global_y_m<=s.domain_y_max_m):
            records.append(ConsequenceValue(point_id=p.point_id,value=None,value_status='unknown',source_state='outside_m3_domain'))
        elif p.coordinate in mapper.by_coord and mapper.by_coord[p.coordinate] is not None:
            # Explicit unknown saved sample is not silently repaired by a query.
            records.append(ConsequenceValue(point_id=p.point_id,value=None,value_status='unknown',source_state=m.source_state))
        else:
            pending.append((len(records),p));records.append(None)
    total=len(pending)
    for start in range(0,total,512):
        if cancel and cancel():raise InterruptedError('H₂S浓度取值已取消')
        batch=pending[start:start+512];xyz=np.array([p.coordinate for _,p in batch])
        x,y,z=xyz.T
        mixture=evaluate_steady_mixture_kg_m3(s,x,y,z)
        values=mixture*mass_fraction
        downwind,_,speed=transform_to_wind_coordinates(x,y,source_x_m=s.source_x_m,source_y_m=s.source_y_m,wind_x_m_s=s.wind_x_m_s,wind_y_m_s=s.wind_y_m_s)
        states=np.full(len(batch),'valid',dtype='<U32');states[downwind<=0]='no_downwind'
        near=(downwind>0)&(downwind<NEAR_SOURCE_DISTANCE_M);states[near]='near_source_warning'
        if speed<LOW_WIND_THRESHOLD_M_S:states[(downwind>0)&~near]='low_wind_warning'
        # Same ideal gas applicability flag as the frozen M3 implementation.
        volume_ratio=mixture*IDEAL_GAS_CONSTANT_J_MOL_K*s.ambient_temperature_k/(s.ambient_pressure_pa*molar_mass)
        states[(downwind>0)&(volume_ratio>1)]='physical_limit_warning'
        for (index,p),v,state in zip(batch,values,states):
            status='valid' if v>0 else 'exact_zero' if state=='no_downwind' else 'natural_underflow'
            records[index]=ConsequenceValue(point_id=p.point_id,value=float(v),value_status=status,source_state=str(state))
        if progress:progress(min(start+len(batch),total),total)
    if cancel and cancel():raise InterruptedError('H₂S浓度取值已取消')
    heights=sorted({p.evaluation_height_m for p in grid.points})
    audit=dict(method=METHOD,source_dataset_id=dataset.result_dataset_id,source_run_id=dataset.source_run_id,
        snapshot_id=s.snapshot_id,source_input_sha256=dataset.input_sha256,source_artifact_sha256=dataset.artifact_sha256,
        source_height_m=s.source_height_m,saved_plane_height_m=s.eval_height_m,evaluation_heights_m=heights,
        ground_reference='与M3局部坐标同一地面基准，高度单位m',reused_positions=reused,queried_positions=total,
        unknown_positions=sum(v.value is None for v in records),grid_id=grid.grid_id,grid_version=grid.grid_version,
        grid_sha256=hashlib.sha256(grid.model_dump_json().encode()).hexdigest())
    if total==0 and reused==len(grid.points):return dataset,audit
    payload=json.dumps(dict(audit=audit,values=[v.model_dump(mode='json') for v in records]),sort_keys=True,ensure_ascii=False).encode()
    fingerprint=hashlib.sha256(payload).hexdigest()
    derived=dataset.model_copy(update=dict(result_dataset_id=dataset.result_dataset_id+':risk-height:'+fingerprint[:16],
        grid=grid,values=tuple(records),artifact_sha256=fingerprint,implementation_revision=METHOD))
    return type(dataset).model_validate(derived.model_dump()),audit
