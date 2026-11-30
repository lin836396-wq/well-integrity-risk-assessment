"""Prepare M4 point publications for an independent risk grid, before M5.

Reuse the existing D09 publisher and its finite TNO domain. Never interpolate
monitor samples, rerun M3/flammable integration, mutate source artifacts, or
evaluate an effect inside the M5 risk kernel.
"""
import hashlib
import json
from contracts.m4_effect_field import M4EffectPublication, PublicationContext
from modules.module5_risk.contracts import GridDefinition
from modules.module5_risk.local_frame import same_frame
from modules.module5_risk.publication_boundary import read_verified_publication

POLICY = 'vce_risk_point_publication_v1'


def prepare_vce_publication(publication, target_grid, progress=None, cancel=None):
    p = read_verified_publication(publication)
    d = p.dataset
    if d.consequence_type != 'vce':
        raise ValueError('风险点值发布仅接入当前VCE来源，不能替换其他后果类型。')
    grid = GridDefinition.model_validate(target_grid)
    if not same_frame(d.grid.crs_definition, grid.crs_definition):
        raise ValueError('VCE后果与风险网格坐标定义不一致，请核对区域及坐标来源。')
    if any(point.evaluation_height_m != 0 for point in grid.points):
        raise ValueError('VCE当前地面模型仅支持评价高度0 m；请到风险网格/防护目标核对实际高度，不能替代高处后果。')
    # Reuse a complete set of requested coordinates, including explicit unknown
    # records. Do not "heal" a previously published null by interpolating it.
    if {point.coordinate for point in grid.points} <= {point.coordinate for point in d.grid.points}:
        return p
    if cancel and cancel():
        raise InterruptedError('风险点值准备已取消')
    from modules.module4_fire_explosion.contracts import VceInputSnapshot
    from modules.module4_fire_explosion.publication import publish_m4_effect_field
    snap = VceInputSnapshot.model_validate_json(p.input_snapshot_json)
    trace = d.m4_publication_trace
    identity = json.dumps([POLICY, d.artifact_sha256, grid.model_dump(mode='json')],
                          sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
    pub_id = 'risk-vce-' + hashlib.sha256(identity).hexdigest()
    context = PublicationContext(
        publication_id=pub_id, calculation_batch_id=d.source_run_id,
        scenario_id=d.source_scenario_id, physical_event_id=trace.physical_event_id,
        model_variant_id=trace.model_variant_id, source_record_id=d.source_record_id,
        input_data_origin=trace.input_data_origin,
        input_source_description=(trace.input_source_description + '; ' + POLICY
                                  + '; source_publication=' + d.result_dataset_id
                                  + '; source_field_sha256=' + d.artifact_sha256),
        coordinate_origin_xyz_m=trace.coordinate_origin_xyz_m,
        x_axis_definition=trace.x_axis_definition, y_axis_definition=trace.y_axis_definition,
        ground_reference=trace.ground_reference)
    # The requested positions are cell centres/targets, not a node raster.
    target = grid.model_copy(update={'support_type': 'point_set'})
    result = publish_m4_effect_field('vce', snap,
        input_bytes=p.input_snapshot_json.encode('utf-8'), context=context, target_grid=target,
        progress_callback=progress, cancel_check=cancel, source_publication=p)
    if json.loads(result.upstream_result_json) != json.loads(p.upstream_result_json):
        raise ValueError('当前VCE点值服务与已保存后果摘要不一致，已停止；未覆盖历史结果。')
    # Keep the exact historical input/result bytes and TNO identity. The new
    # publication owns only the requested scalar samples and their fingerprint.
    result = result.model_copy(update={'upstream_result_json': p.upstream_result_json,
                                      'upstream_result_sha256': p.upstream_result_sha256})
    return read_verified_publication(M4EffectPublication.model_validate(result.model_dump()))
