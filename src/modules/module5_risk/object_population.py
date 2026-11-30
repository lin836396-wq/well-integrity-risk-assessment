"""Versioned object-to-cell allocation; historical v1 remains replayable."""
from __future__ import annotations
import math
from typing import Literal
from pydantic import model_serializer
from .contracts import Contract, Text, Nonnegative, Real
from .population_geometry import PopulationPolygon, coverage, area_cells

class PopulationObject(Contract):
    object_id: Text
    name: Text
    source_version: Text
    total: Nonnegative
    x: Real
    y: Real
    polygons: tuple[PopulationPolygon,...]=()

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        if not self.polygons:value.pop('polygons',None)
        return value

class ObjectAllocation(Contract):
    source: PopulationObject
    grid_sha256: Text
    method: Literal['uniform','manual','area']
    cells: dict[str, Nonnegative]
    area_m2: Nonnegative | None=None
    covered_area_m2: Nonnegative | None=None
    target_people: Nonnegative | None=None
    outside_people: Nonnegative | None=None
    scope: str | None=None

    @model_serializer(mode='wrap')
    def compatible(self,handler):
        value=handler(self)
        for key in ('area_m2','covered_area_m2','target_people','outside_people','scope'):
            if value[key] is None:value.pop(key)
        return value

class PopulationPlan(Contract):
    policy: Literal['object_cells_v1','object_area_v2']='object_area_v2'
    objects: tuple[PopulationObject,...]=()
    allocations: tuple[ObjectAllocation,...]=()
    inventory_confirmed: bool=False

def tolerance(total):
    return max(1e-9,abs(total)*1e-12)

def inside(grid,obj):
    return grid.xmin<=obj.x<=grid.xmax and grid.ymin<=obj.y<=grid.ymax

def allocate(grid,obj,cells=None,method='area',manual_target=None):
    """Area allocation or explicitly scoped manual draft, never equal-cell fallback."""
    obj=PopulationObject.model_validate(obj)
    if method not in ('area','manual'):raise ValueError('旧均分方式已停用，请按区域面积重新分配；原记录保留。')
    valid={c[0] for c in grid.cells()}
    if obj.polygons:
        metadata=coverage(grid,obj)
        scope='local_metre_polygon_overlap_v1'
    else:
        if method=='area':raise ValueError('缺少人口区域边界，无法按面积自动分配。')
        if type(manual_target) not in (float,int) or not math.isfinite(manual_target) or not 0<=manual_target<=obj.total:
            raise ValueError('无边界对象 → 范围内目标人口：请明确填写0至对象总人数之间的有限数；分配范围为当前风险网格。')
        metadata=dict(target_people=manual_target,outside_people=obj.total-manual_target)
        scope='user_confirmed_current_risk_extent'
    if method=='area':values=area_cells(grid,obj)
    else:
        if not cells and metadata['target_people']>0:raise ValueError('请点选网格并填写当前对象人数。')
        values=dict(cells)
        for pid,value in values.items():
            if type(value) not in (float,int) or not math.isfinite(value) or value<0:raise ValueError(f'网格 {pid} → 网格分配人口（人）：请填写有限非负数，空值不是零。')
    if not set(values)<=valid:raise ValueError('所选网格已失效，请重新选择。')
    a=ObjectAllocation(source=obj,grid_sha256=grid.sha256(),method=method,cells=values,scope=scope,**metadata)
    delta=math.fsum(a.cells.values())-a.target_people
    if abs(delta)>tolerance(obj.total):raise ValueError(f'网格分配人口合计与范围内目标不一致，差额 {delta:+.12g} 人；请调整至 {a.target_people:.12g} 人，范围外 {a.outside_people:.12g} 人保持不变。')
    return a

def evaluate_plan(grid,plan):
    plan=PopulationPlan.model_validate(plan)
    if plan.policy=='object_area_v2':return evaluate_area_plan(grid,plan)
    # Read-only replay of historical inputs. The editor explicitly upgrades
    # the plan policy before new calculation; it never rewrites old results.
    objects={p.object_id:p for p in plan.objects}
    if len(objects)!=len(plan.objects):raise ValueError('基础人口对象标识重复。')
    records={a.source.object_id:a for a in plan.allocations}
    if len(records)!=len(plan.allocations):raise ValueError('同一人口对象存在重复分配。')
    valid={c[0] for c in grid.cells()};parts={k:[] for k in valid};states={};issues=[]
    for oid,p in objects.items():
        if not inside(grid,p):states[oid]='评价范围外';continue
        a=records.get(oid)
        if a is None:reason='未分配（总人数为零也需明确确认）' if p.total==0 else '未分配'
        elif a.source!=p:reason='基础人口资料已更新，请重新分配'
        elif a.grid_sha256!=grid.sha256() or not set(a.cells)<=valid:reason='网格已更新，请重新分配'
        elif not a.cells:reason='未选择分配网格'
        elif abs(math.fsum(a.cells.values())-p.total)>tolerance(p.total):reason='分配人数不守恒，请调整'
        else:
            states[oid]='已明确为零' if p.total==0 else '已分配'
            for pid,value in a.cells.items():parts[pid].append(value)
            continue
        states[oid]=reason;issues.append(p.name+'：'+reason)
    for oid in records.keys()-objects.keys():issues.append(records[oid].source.name+'：基础对象已移除，原分配保留待核对')
    if not plan.inventory_confirmed:issues.append('尚未确认人口对象清单完整；社会风险不能按零人口补齐')
    # Only an explicitly confirmed complete inventory gives zero to unassigned
    # cells. Incomplete population affects societal risk, never valid IR.
    values={k:math.fsum(v) if not issues else None for k,v in parts.items()}
    return values,dict(complete=not issues,issues=issues,states=states,
        source_people=math.fsum(p.total for p in plan.objects),
        allocated_people=math.fsum(math.fsum(v) for v in parts.values()),
        outside_people=math.fsum(p.total for p in plan.objects if not inside(grid,p)))

def snapshot_objects(context):
    """M1 stores local metres. Use actual vertices, not a centroid/bounding box."""
    result=[]
    for p in context.populations:
        pts=p.geometry.points
        if not pts:continue
        result.append(PopulationObject(object_id=p.population_id,name=p.name,
            source_version=f'{p.version}:{p.content_sha256}',
            total=p.maximum_people,x=math.fsum(v.x_m for v in pts)/len(pts),y=math.fsum(v.y_m for v in pts)/len(pts),
            polygons=(PopulationPolygon(exterior=tuple((v.x_m,v.y_m) for v in pts)),) if p.geometry.shape in ('polygon','rectangle') else ()))
    return tuple(sorted(result,key=lambda p:p.object_id))


def evaluate_area_plan(grid,plan):
    objects={p.object_id:p for p in plan.objects};records={a.source.object_id:a for a in plan.allocations}
    if len(objects)!=len(plan.objects) or len(records)!=len(plan.allocations):raise ValueError('人口对象或分配标识重复。')
    valid={c[0] for c in grid.cells()};parts={k:[] for k in valid};states={};issues=[];outside=[];targets={}
    grid_hash=grid.sha256()
    for oid,p in objects.items():
        a=records.get(oid);reason=None
        try:
            target=coverage(grid,p) if p.polygons else None
        except ValueError as exc:reason=str(exc);target=None
        if target:outside.append(target['outside_people']);targets[oid]=target
        if reason:pass
        elif a is None:reason='未分配' if p.polygons else '缺少人口区域边界，需明确范围内目标并手动分配'
        elif a.method=='uniform' or a.target_people is None:reason='旧分配保留待追溯，请按区域面积重新分配或重新确认手动目标'
        elif a.source!=p:reason='基础人口边界或人数已更新，请重新分配'
        elif a.grid_sha256!=grid_hash or not set(a.cells)<=valid:reason='网格已更新，请重新分配'
        else:
            if target is None:
                if a.scope!='user_confirmed_current_risk_extent' or not 0<=a.target_people<=p.total:reason='无边界对象的分配范围和守恒目标未确认'
                target=dict(target_people=a.target_people,outside_people=p.total-a.target_people)
                targets[oid]=target;outside.append(target['outside_people'])
            if not reason and (a.outside_people is None or abs(a.target_people-target['target_people'])>tolerance(p.total) or abs(a.outside_people-target['outside_people'])>tolerance(p.total)):
                reason='范围内目标或范围外人数与当前区域不一致，请重新分配'
            if not reason and abs(math.fsum(a.cells.values())-target['target_people'])>tolerance(p.total):reason='分配人数不守恒，请调整'
            if not reason:
                states[oid]='已明确为零' if p.total==0 else ('评价范围外' if target['target_people']==0 else ('部分覆盖，已分配' if target['outside_people']>tolerance(p.total) else '已分配'))
                for pid,value in a.cells.items():parts[pid].append(value)
                continue
        states[oid]=reason;issues.append(p.name+'：'+reason)
    for oid in records.keys()-objects.keys():issues.append(records[oid].source.name+'：基础对象已移除，原分配保留待核对')
    if not plan.inventory_confirmed:issues.append('尚未确认人口对象清单完整；社会风险不能按零人口补齐')
    return {k:math.fsum(v) if not issues else None for k,v in parts.items()},dict(
        complete=not issues,issues=issues,states=states,targets=targets,
        source_people=math.fsum(p.total for p in plan.objects),
        allocated_people=math.fsum(math.fsum(v) for v in parts.values()),outside_people=math.fsum(outside) if len(targets)==len(objects) else None)
