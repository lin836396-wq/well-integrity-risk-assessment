"""M4 thermal point publication before M5; no monitor interpolation.

Historical inputs/results remain immutable. Only the requested point values
and their publication identity are new; M5 consumes the verified publication.
"""
import hashlib
import json
from contracts.m4_effect_field import M4EffectPublication, PublicationContext
from modules.module5_risk.contracts import GridDefinition
from modules.module5_risk.local_frame import same_frame
from modules.module5_risk.publication_boundary import read_verified_publication

POLICY = 'thermal_risk_point_publication_v1'


def prepare_thermal_publication(publication, target_grid, progress=None, cancel=None):
    p = read_verified_publication(publication)
    d = p.dataset
    if d.consequence_type not in ('jet_fire', 'fireball'):
        raise ValueError('热辐射风险点值发布仅支持喷射火和火球。')
    label = '喷射火' if d.consequence_type == 'jet_fire' else '火球'
    grid = GridDefinition.model_validate(target_grid)
    if not same_frame(d.grid.crs_definition, grid.crs_definition):
        raise ValueError(f'{label}后果与风险网格坐标定义不一致，请核对区域及坐标来源。')
    if any(point.evaluation_height_m != 0 for point in grid.points):
        raise ValueError(f'{label}当前空间模型仅支持评价高度0 m，不能替代高处后果。')
    from modules.module4_fire_explosion.contracts import JetFireInputSnapshot, FireballInputSnapshot
    cls = JetFireInputSnapshot if d.consequence_type == 'jet_fire' else FireballInputSnapshot
    snap = cls.model_validate_json(p.input_snapshot_json)
    if snap.source_z_m != 0:
        raise ValueError(f'{label}当前空间模型仅支持源高0 m，请核对原计算输入。')
    if d.consequence_type == 'jet_fire' and snap.jet_direction != 'vertical':
        raise ValueError('水平喷射火尚无获准的二维空间映射，不能生成整域风险点值。')
    # Existing unknown values stay unknown; a complete set is never healed.
    if {point.coordinate for point in grid.points} <= {point.coordinate for point in d.grid.points}:
        return p
    if cancel and cancel():
        raise InterruptedError('风险点值准备已取消')
    trace = d.m4_publication_trace
    identity = json.dumps([POLICY, d.artifact_sha256, grid.model_dump(mode='json')],
                          sort_keys=True, ensure_ascii=False, allow_nan=False).encode('utf-8')
    context = PublicationContext(
        publication_id='risk-thermal-' + hashlib.sha256(identity).hexdigest(),
        calculation_batch_id=d.source_run_id, scenario_id=d.source_scenario_id,
        physical_event_id=trace.physical_event_id, model_variant_id=trace.model_variant_id,
        source_record_id=d.source_record_id, input_data_origin=trace.input_data_origin,
        input_source_description=(trace.input_source_description + '; ' + POLICY
                                  + '; source_publication=' + d.result_dataset_id
                                  + '; source_field_sha256=' + d.artifact_sha256),
        coordinate_origin_xyz_m=trace.coordinate_origin_xyz_m,
        x_axis_definition=trace.x_axis_definition, y_axis_definition=trace.y_axis_definition,
        ground_reference=trace.ground_reference)
    from modules.module4_fire_explosion.publication import publish_m4_effect_field
    result = publish_m4_effect_field(d.consequence_type, snap,
        input_bytes=p.input_snapshot_json.encode('utf-8'), context=context,
        target_grid=grid.model_copy(update={'support_type': 'point_set'}),
        progress_callback=progress, cancel_check=cancel, source_publication=p)
    if json.loads(result.upstream_result_json) != json.loads(p.upstream_result_json):
        raise ValueError(f'当前{label}点值服务与已保存后果摘要不一致，已停止；未覆盖历史结果。')
    result = result.model_copy(update={'upstream_result_json': p.upstream_result_json,
                                      'upstream_result_sha256': p.upstream_result_sha256})
    return read_verified_publication(M4EffectPublication.model_validate(result.model_dump()))
