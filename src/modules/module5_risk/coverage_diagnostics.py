"""Read-only diagnostics shared by preparation, results and export; no solve."""
from collections import Counter
import json
import math
from .prepared_mapping import PreparedMapper

REASONS={
    'outside_m3_domain':'位置超出所关联稳态扩散快照的计算域（未外推）',
    'valid':'有效后果', 'tno_near':'TNO近场域外（模型限制）',
    'tno_far':'TNO远场域外（模型限制）', 'source_singularity':'事故源点奇点（模型限制）',
    'unsupported_receptor_height':'评价高度不支持（地面模型仅0 m）',
    'unsupported_source_elevation':'源高度不支持（地面模型仅0 m）',
    'outside_configured_distance':'位置超出原喷射火输入的最大计算距离（未外推）',
    'horizontal_jet_spatial_mapping_unapproved':'水平喷射火二维空间映射尚未获准',
    'outside_exact_support':'未发布该坐标的点值（数据覆盖缺失）',
    'missing_record':'已发布位置缺少数值记录（数据缺失）',
    'outside_coverage':'位置或高度超出已发布场覆盖',
    'height_mismatch':'风险评价高度与已保存H₂S浓度平面不同（缺少对应高度后果）',
    'unknown_neighbor':'插值邻域存在未知值，不能跨越',
    'state_discontinuity':'邻域状态不连续，不能插值',
    'insufficient_neighborhood':'缺少有效插值邻域',
    'tno_query_out_of_range':'TNO曲线域外（模型限制）',
}


def explain_point(dataset, point, mapped, publication=None):
    reason='valid' if mapped.value is not None else mapped.source_state or 'unknown'
    details={}
    if (dataset.consequence_type=='toxic_dispersion' and dataset.model_version=='gaussian_briggs_v1.1'
            and dataset.grid.points and reason=='outside_coverage'
            and point.evaluation_height_m!=dataset.grid.points[0].evaluation_height_m):
        reason='height_mismatch'
        details=dict(source_height_m=dataset.grid.points[0].evaluation_height_m,
                     requested_height_m=point.evaluation_height_m)
    if dataset.consequence_type=='vce' and publication:
        snap=json.loads(publication['input_snapshot_json'])
        native=json.loads(publication['upstream_result_json'])
        radius=math.hypot(point.global_x_m-snap['source_x_m'],point.global_y_m-snap['source_y_m'])
        scale=native['sachs_length_scale_m'];lo=publication['normalized_distance_min'];hi=publication['normalized_distance_max']
        rb=radius/scale
        details=dict(center_x_m=snap['source_x_m'],center_y_m=snap['source_y_m'],radius_m=radius,
                     rbar=rb,rbar_min=lo,rbar_max=hi,distance_min_m=lo*scale,distance_max_m=hi*scale)
        # Keep the primary failure (e.g. missing published sample) distinct
        # from the model-domain assessment. Never count one point twice.
        domain=('unsupported_source_elevation' if snap['source_z_m']!=0 else
                'unsupported_receptor_height' if point.evaluation_height_m!=0 else
                'source_singularity' if radius==0 else 'tno_near' if rb<lo else 'tno_far' if rb>hi else 'within_tno')
        details['model_domain']=domain
        if reason in ('tno_query_out_of_range','source_singularity') and domain!='within_tno':reason=domain
        elif reason=='outside_exact_support' and point.evaluation_height_m not in {p.evaluation_height_m for p in dataset.grid.points}:
            reason='unsupported_receptor_height'
    return dict(reason=reason,reason_cn=REASONS.get(reason,'上游未知或异常：'+reason),**details)


def coverage_report(request,cancel=None,progress=None):
    r=request.base
    publications={p['dataset']['result_dataset_id']:p for raw in r.m4_publications_json for p in [json.loads(raw)]}
    names={s.record_id:s.locator for s in r.sources};reports=[];rows=[]
    total=len(r.datasets)*len(r.risk_grid.points);done=0
    scenario_ids={s.result_dataset_id:s.scenario_id for s in getattr(r,'scenarios',())}
    for d in r.datasets:
        counts=Counter();mapper=PreparedMapper(d,r.risk_grid,'identity' if d.producer_module=='module4' else r.mapping_method)
        for point in r.risk_grid.points:
            if cancel and cancel():raise InterruptedError('后果覆盖检查已取消')
            mapped=mapper.map(point);details=explain_point(d,point,mapped,publications.get(d.result_dataset_id))
            counts[details['reason']]+=1
            rows.append(dict(scenario_id=scenario_ids.get(d.result_dataset_id,d.source_scenario_id),source_task=d.source_run_id,dataset_id=d.result_dataset_id,
                point_id=point.point_id,x_m=point.global_x_m,y_m=point.global_y_m,z_m=point.evaluation_height_m,
                value=mapped.value,unit=d.unit,value_status=mapped.value_status,source_state=mapped.source_state,**details))
            if mapped.ln_value is not None:
                rows[-1]['ln_value'] = mapped.ln_value
            done+=1
            if progress and (done==total or done%max(1,total//80)==0):progress(done,total)
        valid=counts.get('valid',0);n=len(r.risk_grid.points)
        label=names.get(d.source_record_id,d.source_scenario_id)
        breakdown='；'.join(f'{REASONS.get(k,k)} {v}处' for k,v in counts.items() if k!='valid')
        text=f'{label}：总评价位置{n}，有效{valid}，未知{n-valid}。'
        if breakdown:text+=breakdown+'。'
        if counts.get('height_mismatch'):
            text+=f'已保存H₂S浓度高度{d.grid.points[0].evaluation_height_m:g} m；当前风险位置高度不同。请在扩散场景/气体扩散分析补充实际评价高度的后果；不能把另一高度平面当作地面浓度。无需为毒性参数初始化重算扩散。'
        if counts.get('outside_exact_support') or counts.get('missing_record'):
            text+='当前保存结果缺少这些点值；具有完整原计算发布的VCE、竖直喷射火和火球，请到个人与社会风险重新检查并计算，将按原输入准备本风险网格点值。历史结果不改写；不完整旧来源须补充对应上游点值发布。'
        if d.consequence_type=='vce' and any(counts.get(k) for k in ('tno_near','tno_far','source_singularity','tno_query_out_of_range')):
            row=next(v for v in rows if v['dataset_id']==d.result_dataset_id and 'distance_min_m' in v)
            text+=f'TNO有效地面距离{row["distance_min_m"]:.6g}～{row["distance_max_m"]:.6g} m；域外保持未知。请在风险网格/防护目标核对位置；需要域外评价时另补有依据后果，不自动改变范围或强度。'
        reports.append(dict(scenario_id=scenario_ids.get(d.result_dataset_id,d.source_scenario_id),source_task=d.source_run_id,dataset_id=d.result_dataset_id,
                            total=n,valid=valid,unknown=n-valid,counts=dict(counts),message=text))
    return dict(scenarios=reports,points=rows)
