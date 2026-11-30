"""Desktop-only M4 adoption, Celsius conversion and immutable scene references.

No physics and no Module-1 writes. New scenes use the existing workspace's
artifact references; task inputs remain native Kelvin snapshots.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import math
from uuid import uuid4

from .scenario_sources import ScenarioSourceCatalog
from .workspace import ArtifactRef, digest
from .trial_service import raw, put, loads
from .scenario_workspace import dumps

ABSOLUTE_TEMPERATURES = ('jet_temperature_k','flame_temperature_k','ambient_temperature_k')
DELTA_TEMPERATURE = 'flame_ambient_delta_t_k'
SCHEMA = 'desktop_fire_scene_v0.1'

def temperatures_to_native(values):
    result=dict(values);trace={}
    for key in ABSOLUTE_TEMPERATURES:
        value=result.get(key)
        if value is None:continue
        if not math.isfinite(value) or value <= -273.15:
            raise ValueError('温度必须为有限数值且高于－273.15 ℃。')
        result[key]=value+273.15
        trace[key]={'celsius':value,'kelvin':result[key],'kind':'absolute'}
    if result.get(DELTA_TEMPERATURE) is not None:
        value=result[DELTA_TEMPERATURE]
        if not math.isfinite(value) or value<=0:
            raise ValueError('火焰与环境温差必须大于0 ℃。')
        trace[DELTA_TEMPERATURE]={'celsius_difference':value,'kelvin_difference':value,'kind':'difference'}
    return result,trace

def temperatures_to_display(native):
    """Only native, schema-identified K snapshots enter here; never UI values."""
    result=dict(native)
    for key in ABSOLUTE_TEMPERATURES:
        if result.get(key) is not None:result[key]=result[key]-273.15
    return result

@dataclass(frozen=True)
class AdoptedWell:
    station_id: str
    name: str
    x_m: float
    y_m: float
    coordinate_id: str
    coordinate_version: str
    record_version: int
    content_sha256: str
    ground_elevation_m: float | None

class FireSources:
    """Bounded one-project cache, invalidated by DB/WAL and project identity."""
    def __init__(self,session):
        self.session=session;self.key=None;self.regions=();self.wells={};self.monitors={};self.loads=0
    def _stamp(self):
        doc=self.session.document
        if doc is None:return None
        path=Path(doc.m1_database) if doc.m1_database else None
        stamps=[]
        if path:
            for item in (path,Path(str(path)+'-wal'),Path(str(path)+'-shm')):
                try:s=item.stat();stamps.append((str(item.resolve()),s.st_size,s.st_mtime_ns))
                except FileNotFoundError:stamps.append((str(item),'missing'))
        return (doc.workspace_id,str(self.session.path),tuple(stamps))
    def ensure(self):
        key=self._stamp()
        if key==self.key:return
        self.key=None;self.regions=();self.wells={};self.monitors={}
        if key is None:return
        catalog=ScenarioSourceCatalog(self.session)
        repo=catalog._region_repository()
        if repo is not None:
            try:
                aggregates=repo.list_aggregates(self.session.document.workspace_id)
                regions=[];wells={}
                for a in aggregates:
                    if a.state in ('withdrawn','superseded'):continue
                    region=catalog._region_source(a);regions.append(region)
                    coordinate=next(m for m in a.members if m.ref.kind=='coordinate_system')
                    rows=[]
                    for member in a.members:
                        if member.ref.kind!='well_record':continue
                        w=member.payload()
                        if (w['coordinate_system_id'],w['coordinate_system_version'])!=(coordinate.ref.record_id,str(a.version)):
                            raise ValueError('井站坐标资料与区域版本不一致，请到基础数据管理核对。')
                        xy=(float(w['x_m']),float(w['y_m']))
                        if not all(math.isfinite(v) for v in xy):raise ValueError('井站缺少有效X/Y坐标。')
                        rows.append(AdoptedWell(member.ref.record_id,w['well_name'],*xy,coordinate.ref.record_id,
                            str(a.version),member.ref.version,member.content_sha256,w.get('ground_elevation_m')))
                    wells[(a.aggregate_id,a.version)]=tuple(rows)
                self.regions=tuple(sorted(regions,key=lambda r:r.name));self.wells=wells
            finally:repo.close()
        self.loads+=1;self.key=key
    def stations(self,region):
        self.ensure();return self.wells.get((region.aggregate_id,region.version),())
    def points(self,region):
        self.ensure();identity=(region.aggregate_id,region.version)
        if region not in self.regions:raise ValueError('该区域版本不属于当前项目，不能选入监测点。')
        if identity not in self.monitors:
            self.monitors[identity]=ScenarioSourceCatalog(self.session).monitor_points(region)
        return self.monitors[identity]

def well_trace(well,region,final_xyz,owner):
    if well is None:raise ValueError('泄漏位置 → 井站名称：请先选择当前项目井站；历史手工坐标可查看，重新计算需明确来源。')
    if well.coordinate_id!=region.coordinate_record_id or well.coordinate_version!=str(region.version):
        raise ValueError('泄漏位置 → 井站名称：井站坐标系或区域版本不一致。')
    if not all(math.isfinite(v) for v in final_xyz):raise ValueError('泄漏位置：X、Y和高度必须为有限数值。')
    return dict(workspace_id=owner,station_id=well.station_id,station_name=well.name,
        original_xyz_m=[well.x_m,well.y_m,None],final_xyz_m=list(final_xyz),
        manual_adjusted=list(final_xyz[:2])!=[well.x_m,well.y_m],
        height_source='用户明确输入的局部地面相对高度；M1井站无泄漏高度字段',
        ground_elevation_m=well.ground_elevation_m,coordinate_id=well.coordinate_id,
        coordinate_version=well.coordinate_version,coordinate_system=region.coordinate_system,
        region_id=region.aggregate_id,region_version=region.version,
        base_record_version=well.record_version,base_record_sha256=well.content_sha256,
        map_sha256=region.content_sha256)

def monitor_snapshot(point,region,owner):
    return dict(point_id='monitor-'+point.point_id,name=point.name,source='基础数据',monitor_id=point.point_id,
        monitor_version=point.version,workspace_id=owner,region_id=region.aggregate_id,region_version=region.version,
        coordinate_id=region.coordinate_record_id,coordinate_system=region.coordinate_system,
        original_xyz_m=[point.x_m,point.y_m,point.height_m],final_xyz_m=[point.x_m,point.y_m,point.height_m])

def monitor_ground_position_snapshot(point,region,owner):
    """Traceably create a new 0 m receptor from a monitor's planar position."""
    height=point.height_m
    height_text=(f'{float(height):g} m' if isinstance(height,(int,float)) and
                 not isinstance(height,bool) and math.isfinite(float(height)) else '未确认')
    return dict(point_id='monitor-ground-'+point.point_id,name=point.name+'（地面评价）',
        source=f'监测点平面位置（原高度{height_text}）',monitor_id=point.point_id,
        monitor_version=point.version,workspace_id=owner,region_id=region.aggregate_id,region_version=region.version,
        coordinate_id=region.coordinate_record_id,coordinate_system=region.coordinate_system,
        original_xyz_m=[point.x_m,point.y_m,point.height_m],final_xyz_m=[point.x_m,point.y_m,0.0],
        ground_position_adoption=True,source_monitor_height_m=point.height_m)

def point_grid(rows,region,owner):
    from modules.module5_risk.contracts import GridDefinition
    if not rows:raise ValueError('地面效应评价点：请添加至少一个有效评价点。')
    points=[];traces=[];coordinates={}
    for row in rows:
        row=dict(row);name=row['name'];xyz=row['final_xyz_m']
        if not all(isinstance(v,(float,int)) and math.isfinite(v) for v in xyz):
            raise ValueError(f'地面效应评价点 → {name}：请填写有效X、Y和评价高度。')
        if row.get('monitor_id'):
            if (row.get('workspace_id'),row.get('region_id'),row.get('region_version'),row.get('coordinate_id'),row.get('coordinate_system'))!=(owner,region.aggregate_id,region.version,region.coordinate_record_id,region.coordinate_system):
                raise ValueError(f'地面效应评价点 → {name}：监测点项目、区域版本或坐标系不匹配。')
            if row.get('ground_position_adoption'):
                original=row['original_xyz_m']
                adjusted=list(xyz[:2])!=list(original[:2])
                row['source']='监测点平面位置（已调整）' if adjusted else row.get('source','监测点平面位置')
            else:
                row['source']='基础数据（已调整）' if xyz!=row['original_xyz_m'] else '基础数据'
        if xyz[2]!=0:raise ValueError(f'地面效应评价点 → {name} → 评价高度：当前仅支持0 m地面点；不会自动替换监测高度。')
        if tuple(xyz) in coordinates:
            raise ValueError(f'地面效应评价点 → {name}：与“{coordinates[tuple(xyz)]}”坐标相同。当前计算不支持同坐标重复评价点；两行均已保留，请明确调整本次坐标或删除其中一行，不会自动合并。')
        coordinates[tuple(xyz)]=name
        points.append(dict(point_id=row['point_id'],global_x_m=xyz[0],global_y_m=xyz[1],evaluation_height_m=xyz[2]));traces.append(row)
    grid=GridDefinition(grid_id=uuid4().hex,grid_version='1',crs_definition=dumps(region.coordinate_system),
        length_unit='m',support_type='point_set',points=tuple(points))
    return grid,traces

class FireSceneStore:
    """Append-only M4 UI inputs in the existing workspace artifact registry."""
    def __init__(self,session):self.session=session
    def items(self):
        if self.session.document is None:return []
        rows=[]
        for ref in self.session.document.scenario_refs:
            if not ref.artifact_id.startswith('ui-m4-'):continue
            rows.append((ref,self.load(ref)))
        return rows
    def load(self,ref):
        if ref not in self.session.document.scenario_refs:raise ValueError('火灾场景未登记在当前项目。')
        path=Path(ref.path);data=path.read_bytes()
        if digest(data)!=ref.sha256:raise ValueError('火灾场景输入内容已改变，拒绝读取。')
        value=loads(data.decode('utf-8'))
        if value.get('schema')!=SCHEMA or value.get('workspace_id')!=self.session.document.workspace_id:
            raise ValueError('火灾场景版本或项目归属不匹配。')
        if str(value['revision'])!=ref.version:raise ValueError('火灾场景保存版本不一致。')
        return value
    def save(self,body):
        session=self.session
        if session.document is None or session.path is None:raise ValueError('请先保存当前项目。')
        if session.readonly:raise ValueError('当前项目只读，不能保存火灾场景。')
        history=[(ref,item) for ref,item in self.items() if item['scene_id']==body['scene_id']]
        revision=max((item['revision'] for _,item in history),default=0)+1
        def comparison(d):
            metadata=dict(d['metadata']);metadata.pop('scene_revision',None)
            options=dict(d['options'] or {})
            if options.get('grid'):
                options['grid']=dict(options['grid']);options['grid'].pop('grid_id',None)
            return dict(scene_id=d['scene_id'],model=d['model'],inputs=d['inputs'],options=options,metadata=metadata)
        if history:
            ref,latest=max(history,key=lambda row:row[1]['revision'])
            if raw(comparison(latest))==raw(comparison(body)):return ref,latest
            if body.get('revision',0)!=latest['revision']:raise ValueError('请先打开该火灾场景最新保存版本，再保存本次修改；输入已保留。')
        # Canonical JSON representation before write/read comparison (region
        # dataclass tuples serialise to arrays; native numeric values unchanged).
        value=loads(raw(dict(body,schema=SCHEMA,workspace_id=session.document.workspace_id,revision=revision)).decode('utf-8'))
        folder=session.path.parent/(session.path.stem+'.scenarios');folder.mkdir(exist_ok=True)
        token=uuid4().hex;path=folder/(token+'.fire.json');put(path,value)
        if loads(path.read_text(encoding='utf-8'))!=value:raise ValueError('火灾场景保存回读不一致。')
        ref=ArtifactRef(artifact_id='ui-m4-'+token,path=str(path.resolve()),version=str(revision),sha256=digest(path.read_bytes()))
        previous=session.document
        try:session.revise(scenario_refs=(*previous.scenario_refs,ref));session.save()
        except Exception:session.document=previous;session.state='save_failed';raise
        return ref,value

def fire_failure(error):
    if isinstance(error,OSError):return '文件读写未完成，请检查保存位置、磁盘空间和权限；未生成成功结果。'
    code=getattr(error,'code',None)
    if code in ('unsupported_composition','composition_error','no_combustible_components','flammability_limits_invalid'):
        return 'VCE天然气组成/可燃限校验未通过：'+getattr(error,'message',str(error))
    messages={
        'no_flammable_volume':'稳态扩散结果在继承网格及有效高度内未形成达到混合气体可燃下限的有效区域，无法进行VCE计算。',
        'model_domain_error':'当前工况不满足模型适用条件，请核对温度、湿度及源项。',
        'threshold_intersection_not_found':'最大评价距离内未找到阈值交点，请核对评价距离和工况。',
        'tno_query_out_of_range':'评价距离超出正式TNO曲线允许范围，不进行外推。',
        'artifact_integrity_error':'结果或引用资料完整性核对不一致，请检查原资料。',
        'input_contract_error':'当前模型输入缺少必要参数或不符合输入约束。',
    }
    if code:return messages.get(code,'模型计算未完成，具体原因已记录到诊断日志。')
    from pydantic import ValidationError
    if isinstance(error,ValidationError):return '当前模型输入缺少必要参数或超出允许范围，请检查场景参数。'
    return str(error)
