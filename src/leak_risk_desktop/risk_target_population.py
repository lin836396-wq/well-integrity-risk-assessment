"""Refresh M1 point-population snapshots without guessing deduplication."""
from modules.module5_risk.independent_grid import RiskTarget

def sync_targets(context,existing):
    old={t.target_id:t for t in existing};result=[];seen=set()
    for t in context.targets:
        prior=old.get(t.target_id);seen.add(t.target_id)
        if t.geometry.shape!='point':
            if prior:result.append(prior.model_copy(update={'population_source_issue':'基础目标为面对象，尚未建立其人口区域关联，不能用中心代替'}))
            continue
        p=t.geometry.points[0]
        values=dict(target_id=t.target_id,name=t.name,x_m=p.x_m,y_m=p.y_m,height_m=t.evaluation_height_m,
            category=t.category,source_id=t.target_id,population_inclusion=t.population_inclusion,
            population_count=t.capacity_people,population_source_version=f'{t.version}:{t.etag}:{t.content_sha256}',population_source_issue=None)
        result.append(prior.model_copy(update=values) if prior else RiskTarget(**values))
    for t in existing:
        if t.target_id not in seen:
            if not t.source_id:result.append(t)  # User-entered targets have no M1 owner.
    return result
