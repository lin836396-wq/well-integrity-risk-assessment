"""Population accounting extension: exact point targets, no spatial spreading.

Old input hashes and old calculation replay are preserved by an opt-in policy.
Target classes are used for IR comparison, never as a population/FN gate.
"""
import math
from .object_population import evaluate_plan
from .independent_grid import population_on_grid

POLICY='area_and_exact_target_population_v1'

def population_account(config,plan,atoms,targets):
    """Return the authoritative input population and a source-by-source audit."""
    if plan is not None:
        counts,base=evaluate_plan(config,plan)
        objects={o.object_id:o for o in plan.objects}
    else:
        counts,base=population_on_grid(config,atoms)
        base=dict(base,issues=(['风险网格与人口：旧空间人口未完整覆盖，请核对原始资料。'] if base['unknown_cells'] else []),states={})
        objects={a.source_id:a for a in atoms}
    _,ids=config.definition(targets)
    issues=list(base['issues']);rows=[];extra={}
    for t in targets:
        inside=config.xmin<=t.x_m<=config.xmax and config.ymin<=t.y_m<=config.ymax
        row=dict(object_id=t.target_id,name=t.name,mode=t.population_inclusion,source_version=t.population_source_version,
                 total=t.population_count,x=t.x_m,y=t.y_m,z=t.height_m,risk_point_id=ids[t.target_id],counted=None,outside=None,reason=None)
        if t.population_source_issue:row['reason']=t.population_source_issue
        elif t.population_inclusion=='included_no_repeat':
            if not t.included_population_id or t.included_population_id not in objects:
                row['reason']='已计入其他人口，但未明确关联人口对象；请在防护目标页选择已包含对象'
            else:
                row.update(counted=0.,included_population_id=t.included_population_id,reason=None)
                source=objects[t.included_population_id]
                total=getattr(source,'total',getattr(source,'people',None))
                if t.population_count is not None and total is not None and t.population_count>total:
                    row['reason']='目标人数大于所关联人口对象总人数，请核对人数及对象关联'
                if plan is not None and base['states'].get(t.included_population_id) not in ('已分配','部分覆盖，已分配','评价范围外','已明确为零'):
                    row['reason']='关联人口对象的分配未有效应用，请到风险网格与人口核对'
        elif t.population_inclusion=='not_included_separate':
            if t.population_count is None:row['reason']='基础数据管理 → 人口与敏感目标 → 人数：未填写'
            elif not t.population_source_version:row['reason']='基础人口来源版本缺失，请重新读取已保存基础资料'
            elif not inside:row.update(counted=0.,outside=t.population_count)
            else:
                row.update(counted=t.population_count,outside=0.)
                extra['target-population:'+t.target_id]=(t.population_count,ids[t.target_id],t)
        else:row['reason']='基础数据管理 → 人口与敏感目标 → 人数统计方式：尚不确定，请确认独立统计或已包含对象'
        if row['reason']:issues.append(f'敏感目标“{t.name}”[{t.target_id}]：'+row['reason'])
        rows.append(row)
    return counts,extra,dict(area=base,targets=rows,issues=issues,complete=not issues,
        area_counted=base.get('allocated_people',base.get('in_scope_people')),
        point_counted=math.fsum(v[0] for v in extra.values()))
