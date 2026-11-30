"""Independent cell-centred risk geometry and conservative population transfer.

No M3/M4 input is mutated. Population atoms retain their original spatial
support across regridding, avoiding cumulative diffusion or duplication.
"""
from __future__ import annotations
import math
from typing import Literal
from pydantic import Field, model_validator, model_serializer
from .contracts import Contract, Text, Real, Positive, Nonnegative, GridDefinition, RiskPoint

# Bounded desktop capacity: includes a 1390 x 686 m region at 1 m spacing.
# Scenario-point work has its own guard; no automatic coarsening of inputs.
MAX_RISK_CELLS = 1_000_000
MAX_RISK_WORK = 2_000_000


class RiskGridConfig(Contract):
    schema_version: Literal['risk_grid_v1.0'] = 'risk_grid_v1.0'
    grid_id: Text
    revision: int = Field(ge=1)
    project_id: Text
    region_id: Text
    region_version: int = Field(ge=1)
    crs_definition: Text
    xmin: Real
    xmax: Real
    ymin: Real
    ymax: Real
    dx: Positive
    dy: Positive
    height_m: Nonnegative = 0.0
    confirmed: Literal[True]

    @model_validator(mode='after')
    def ranges(self):
        if self.xmax <= self.xmin or self.ymax <= self.ymin:
            raise ValueError('风险网格 → X/Y上界：必须大于对应下界。')
        if not math.isfinite((self.xmax-self.xmin)/self.dx) or not math.isfinite((self.ymax-self.ymin)/self.dy):
            raise ValueError('风险网格规模过大，请缩小范围或增大网格尺寸。')
        if self.count > MAX_RISK_CELLS:
            raise ValueError(f'风险网格预计{self.count:,}个单元，超过当前预算{MAX_RISK_CELLS:,}；请明确调整范围或网格尺寸。')
        return self

    @property
    def shape(self):
        return math.ceil((self.ymax-self.ymin)/self.dy),math.ceil((self.xmax-self.xmin)/self.dx)

    @property
    def count(self):
        ny,nx=self.shape
        return nx*ny

    def cells(self):
        ny,nx=self.shape
        return tuple((f'cell:{j}:{i}',self.xmin+i*self.dx,min(self.xmax,self.xmin+(i+1)*self.dx),
                      self.ymin+j*self.dy,min(self.ymax,self.ymin+(j+1)*self.dy))
                     for j in range(ny) for i in range(nx))

    def definition(self, targets=()):
        points=[RiskPoint(point_id=pid,global_x_m=(x0+x1)/2,global_y_m=(y0+y1)/2,
                          evaluation_height_m=self.height_m) for pid,x0,x1,y0,y1 in self.cells()]
        coordinates={p.coordinate:p.point_id for p in points}
        target_ids={}
        for target in targets:
            xyz=(target.x_m,target.y_m,target.height_m)
            if xyz in coordinates:target_ids[target.target_id]=coordinates[xyz]
            else:
                pid='target:'+target.target_id
                points.append(RiskPoint(point_id=pid,global_x_m=xyz[0],global_y_m=xyz[1],evaluation_height_m=xyz[2]))
                coordinates[xyz]=pid;target_ids[target.target_id]=pid
        return GridDefinition(grid_id=self.grid_id,grid_version=str(self.revision),crs_definition=self.crs_definition,
                              length_unit='m',support_type='point_set',points=tuple(points)),target_ids


class PopulationAtom(Contract):
    atom_id: Text
    region_id: Text
    region_version: int
    xmin: Real
    xmax: Real
    ymin: Real
    ymax: Real
    people: Nonnegative
    basis: Text
    source_id: Text
    @model_validator(mode='after')
    def area(self):
        if self.xmax<=self.xmin or self.ymax<=self.ymin:raise ValueError('人口空间范围必须具有正面积。')
        return self


class RiskTarget(Contract):
    target_id: Text
    name: Text
    x_m: Real
    y_m: Real
    height_m: Nonnegative
    category: str | None = None
    facility_status: Literal['new','existing'] | None = None
    basis: str = ''
    population_inclusion: str = 'uncertain_confirm_later'
    source_id: str = ''
    population_count: Nonnegative | None = None
    population_source_version: str | None = None
    included_population_id: str | None = None
    population_source_issue: str | None = None

    @model_serializer(mode='wrap')
    def preserve_legacy(self,handler):
        value=handler(self)
        for key in ('population_count','population_source_version','included_population_id','population_source_issue'):
            if value[key] is None:value.pop(key)
        return value


def overlap(a,b):
    return max(0.,min(a[1],b[1])-max(a[0],b[0]))*max(0.,min(a[3],b[3])-max(a[2],b[2]))


def population_on_grid(config,atoms):
    """Area-overlap under explicit uniform density within each original atom.

    Cells with uncovered population support remain None, including empty input.
    Overlapping atoms are rejected rather than double counted.
    """
    atoms=tuple(PopulationAtom.model_validate(a) for a in atoms)
    work=config.count*len(atoms)+len(atoms)*(len(atoms)-1)//2
    if work>2_000_000:raise ValueError(f'人口空间映射预计{work:,}次相交检查，超过当前预算；请合并有同一密度依据的相邻人口范围或明确调整风险网格。')
    if len({a.atom_id for a in atoms})!=len(atoms):raise ValueError('人口资料标识重复。')
    bounds=lambda a:(a.xmin,a.xmax,a.ymin,a.ymax)
    for i,a in enumerate(atoms):
        if (a.region_id,a.region_version)!=(config.region_id,config.region_version):
            raise ValueError('人口资料区域或版本与风险网格不一致，请重新核对基础资料。')
        for b in atoms[:i]:
            if overlap(bounds(a),bounds(b))>0:raise ValueError(f'人口资料“{a.atom_id}”与“{b.atom_id}”空间重叠；请核对去重。')
    values={};covered_parts=[];unknown=[]
    for pid,x0,x1,y0,y1 in config.cells():
        area=(x1-x0)*(y1-y0);parts=[];areas=[]
        for a in atoms:
            common=overlap((x0,x1,y0,y1),bounds(a))
            if common:
                areas.append(common);parts.append(a.people*common/((a.xmax-a.xmin)*(a.ymax-a.ymin)))
        value=math.fsum(parts);covered_parts.append(value)
        if math.isclose(math.fsum(areas),area,rel_tol=1e-10,abs_tol=1e-9):values[pid]=value
        else:values[pid]=None;unknown.append(pid)
    total=math.fsum(a.people for a in atoms)
    covered_total=math.fsum(covered_parts)
    return values,dict(source_people=total,in_scope_people=covered_total,outside_people=max(0.,total-covered_total),
                       unknown_cells=unknown,mapping='original_support_area_overlap_uniform_density')


def regrid_population(old,new,atoms):
    if (old.project_id,old.region_id,old.region_version,old.crs_definition)!=(new.project_id,new.region_id,new.region_version,new.crs_definition):
        raise ValueError('不同项目、区域、版本或坐标资料的人口不能自动迁移。')
    _,before=population_on_grid(old,atoms);values,after=population_on_grid(new,atoms)
    after.update(previous_in_scope_people=before['in_scope_people'],
                 net_people_change=after['in_scope_people']-before['in_scope_people'])
    return values,after


def replace_population_cell(config,atoms,replacement):
    """Explicit user edit, retaining outside portions at their original density.

    Regridding alone never invokes this operation. Each split retains its basis
    and source identity; only the selected cell is replaced by the entered count.
    """
    a=PopulationAtom.model_validate(replacement);result=[]
    for old in atoms:
        x0,x1=max(old.xmin,a.xmin),min(old.xmax,a.xmax)
        y0,y1=max(old.ymin,a.ymin),min(old.ymax,a.ymax)
        if x0>=x1 or y0>=y1:result.append(old);continue
        rectangles=((old.xmin,x0,old.ymin,old.ymax),(x1,old.xmax,old.ymin,old.ymax),
                    (x0,x1,old.ymin,y0),(x0,x1,y1,old.ymax))
        for index,(left,right,bottom,top) in enumerate(rectangles):
            if left>=right or bottom>=top:continue
            result.append(old.model_copy(update=dict(atom_id=old.atom_id+':'+a.sha256()[:12]+f':{index}',
                xmin=left,xmax=right,ymin=bottom,ymax=top,
                people=old.people*(right-left)*(top-bottom)/((old.xmax-old.xmin)*(old.ymax-old.ymin)))))
    result.append(a);population_on_grid(config,result)
    return result
