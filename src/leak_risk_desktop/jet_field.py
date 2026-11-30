"""V0.1 derived jet display resource. Frozen D09 evaluator, no new physics.

Only the approved vertical, zero-height flat-ground mapping is exposed. Files
are independent of native task artifacts and never registered for M5 use.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
import math
import logging
from pathlib import Path
from typing import Any
from uuid import uuid4
import numpy as np
from contracts.m4_effect_field import M4EffectPublication, PublicationContext
from modules.module4_fire_explosion.contracts import JetFireInputSnapshot, JetFireResult
from modules.module5_risk.contracts import GridDefinition
from .m6_spatial import require_same_local_frame
from .trial_service import raw, loads, sha, put, atomic
from .workspace import publish_new_file

VERSION = 'desktop_jet_field_v0.1'
MAX_POINTS = 40401


@dataclass(frozen=True)
class FieldSettings:
    """Display-only spatial sampling; lengths m, fixed D09 ground height m."""
    automatic: bool = True
    initial_half_width_m: float | None = None
    max_half_width_m: float = 500.0
    nodes_per_axis: int = 81
    max_expansions: int = 6
    evaluation_height_m: float = 0.0

    def validate(self) -> None:
        if type(self.automatic) is not bool:
            raise ValueError('请选择自动或手动计算范围。')
        for value in (self.max_half_width_m, self.evaluation_height_m, self.initial_half_width_m):
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError('计算范围及高度必须为有限数值。')
        if self.max_half_width_m <= 0 or self.evaluation_height_m != 0:
            raise ValueError('当前仅支持0 m平坦地面；最大计算范围必须大于0。')
        if self.initial_half_width_m is not None and not 0 < self.initial_half_width_m <= self.max_half_width_m:
            raise ValueError('初始半宽须大于0且不超过最大半宽。')
        if not self.automatic and self.initial_half_width_m is None:
            raise ValueError('手动范围需要明确半宽。')
        if (type(self.nodes_per_axis) is not int or not 11 <= self.nodes_per_axis <= 201
                or self.nodes_per_axis % 2 != 1 or self.nodes_per_axis**2 > MAX_POINTS):
            raise ValueError('每轴采样数须为11～201的奇数，最多40401点。')
        if type(self.max_expansions) is not int or not 0 <= self.max_expansions <= 8:
            raise ValueError('最大扩展次数须为0～8。')


def verify_binding(runs: Any, task: str, context: Any, *, allow_partial_vce=False) -> tuple[dict, str]:
    """Re-read the task's exact project/region/map binding without evaluating it."""
    request, state = runs.read(task)
    partial=(allow_partial_vce and state['status']=='partial' and
             (request.get('kind'),request.get('model')) in (('link','steady_vce'),('m4','vce')))
    if state['status'] != 'succeeded' and not partial:
        raise ValueError('原后果计算未成功或资料已改变，不能生成或查看空间场。')
    meta = request['metadata']; trace = meta.get('well_adoption', {})
    if (meta.get('region_id'), meta.get('region_version')) != (context.region_id, context.version):
        raise ValueError('结果与当前区域或资料版本不匹配。')
    require_same_local_frame(meta.get('crs'), context.crs)
    require_same_local_frame(trace.get('coordinate_system'), context.crs)
    if (trace.get('workspace_id'), trace.get('region_id'), trace.get('region_version')) != (runs.owner, context.region_id, context.version):
        raise ValueError('泄漏点来源与当前项目或区域不匹配。')
    image_hash = sha(Path(context.map_path).read_bytes())
    if meta.get('map_binding', {}).get('sha256') != image_hash:
        raise ValueError('底图与计算采用资料不一致，请选择原区域资料。')
    m=meta['map_binding'];f=context.frame
    if (m.get('pixel_width'),m.get('pixel_height'),m.get('xmin'),m.get('xmax'),m.get('ymin'),m.get('ymax')) != (
            f.pixel_width,f.pixel_height,*f.extent):
        raise ValueError('底图计算范围与原定位信息不一致。')
    return request, image_hash


def verify_source(runs: Any, task: str, context: Any, *, model: str = 'jet_fire',
                  input_type: type = JetFireInputSnapshot, result_type: type = JetFireResult) -> tuple:
    """Re-read native identity and exact region/map version, never guess origin."""
    request, image_hash = verify_binding(runs, task, context)
    if (request['kind'], request['model']) != ('m4', model):
        raise ValueError('结果类型与当前热辐射页面不匹配。')
    trace = request['metadata'].get('well_adoption', {})
    snap = input_type.model_validate(request['inputs'])
    if list(trace.get('final_xyz_m', [])) != [snap.source_x_m, snap.source_y_m, snap.source_z_m]:
        raise ValueError('泄漏点与计算输入不一致。')
    if model == 'jet_fire' and snap.jet_direction != 'vertical':
        raise ValueError('水平喷射当前仅有距离结果；二维空间映射未获支持，不能旋转图形替代计算。')
    if snap.source_z_m != 0:
        raise ValueError('当前二维接口仅支持源高0 m，不能替换或忽略实际源高。')
    result_data = loads((runs.root/task/'result.json').read_text(encoding='utf-8'))
    result = result_type.model_validate(result_data.get('payload', result_data))
    if (result.scenario_id, result.model_version,
        result.source_x_m, result.source_y_m, result.source_z_m) != (
        snap.scenario_id, snap.model_version, snap.source_x_m, snap.source_y_m, snap.source_z_m):
        raise ValueError('热辐射结果与原输入身份不一致。')
    if model == 'jet_fire' and result.jet_direction != snap.jet_direction:
        raise ValueError('喷射火结果与原输入身份不一致。')
    return request, snap, result, image_hash


def boundary_info(values: np.ndarray, levels: tuple[float, ...]) -> dict:
    """Sampled boundary check only, not a proof of infinite-space enclosure."""
    edge = np.concatenate((values[0], values[-1], values[1:-1,0], values[1:-1,-1]))
    unknown = int(np.count_nonzero(~np.isfinite(edge)))
    hits = {str(t):int(np.count_nonzero(edge >= t)) for t in levels}
    return dict(status='possibly_truncated' if unknown or any(hits.values()) else 'sampled_boundaries_clear',
                unknown_boundary_nodes=unknown, threshold_hits=hits)


class JetFieldStore:
    """Independent immutable derived files; read never calls an evaluator."""
    model = 'jet_fire'
    version = VERSION
    suffix = '.jet_fields'
    input_type = JetFireInputSnapshot
    result_type = JetFireResult
    default_max_half_width_m = 500.0
    quantity = 'heat_flux'
    unit = 'W/m²'
    physical_definition = 'incident_heat_flux_at_receptor'
    display_divisor = 1000.0
    values_key = 'values_kw_m2'
    thresholds_key = 'thresholds_kw_m2'
    effect_name = '热辐射'

    def verify(self, task: str, context: Any) -> tuple:
        return verify_source(self.runs, task, context, model=self.model,
                             input_type=self.input_type, result_type=self.result_type)

    def initial_radius(self, result: Any) -> float:
        return 1.1 * result.minor_injury_distance_from_leak_m

    def thresholds(self, snapshot: Any) -> tuple[float, float, float]:
        values = snapshot.thermal_thresholds
        return values.minor_injury_kw_m2, values.severe_injury_kw_m2, values.fatality_kw_m2

    def publication_input_bytes(self, request: dict, snapshot: Any) -> bytes:
        return raw(request['inputs'])

    def publication_context(self, task: str, binding: dict, request: dict,
                            snapshot: Any, radius: float) -> PublicationContext:
        return PublicationContext(
            publication_id=sha(raw([binding,radius])), calculation_batch_id=task,
            scenario_id=snapshot.scenario_id, physical_event_id=snapshot.scenario_id,
            model_variant_id=snapshot.model_version, source_record_id=task,
            input_data_origin='development_synthetic',
            input_source_description='用户内测任务派生地面采样；保留内测/筛查属性，不授予工程资格',
            coordinate_origin_xyz_m=(0.,0.,0.), x_axis_definition='局部X向东',
            y_axis_definition='局部Y向北', ground_reference='D09批准的平坦地面0 m；非海拔、非地形')

    def source_metadata(self, task: str, request: dict, snapshot: Any, result: Any) -> dict:
        return {}

    def geometry(self, result: Any) -> dict:
        return dict(height_basis='D09冻结平坦地面接收平面，0 m；输入源高亦须0 m',
                    direction='vertical_no_horizontal_azimuth')

    def __init__(self, runs: Any):
        self.runs = runs
        self.root = runs.path.parent/(runs.path.stem+self.suffix)

    def remember_settings(self, task: str, context: Any, settings: FieldSettings) -> None:
        """Separate display choice; native request and any derived field stay immutable."""
        binding,*_=self.identity(task,context,settings)
        self.runs.session();self.root.mkdir(exist_ok=True)
        atomic(self.root/(task+'.selection.json'),dict(binding=binding))

    def selected_settings(self, task: str, context: Any) -> FieldSettings:
        path=self.root/(task+'.selection.json')
        if not path.exists():return FieldSettings(max_half_width_m=self.default_max_half_width_m)
        binding=loads(path.read_text(encoding='utf-8'))['binding']
        settings=FieldSettings(**binding['settings'])
        if self.identity(task,context,settings)[0]!=binding:
            raise ValueError('原资料已变化，请重新确认展示范围。')
        return settings

    def identity(self, task: str, context: Any, settings: FieldSettings) -> tuple[dict, dict, JetFireInputSnapshot, JetFireResult]:
        settings.validate()
        request, snap, result, image_hash = self.verify(task, context)
        binding = dict(version=self.version, workspace_id=self.runs.owner, task_id=task,
                       request_sha256=sha(raw(request)), region_id=context.region_id, region_version=context.version,
                       map_sha256=image_hash, result_sha256=sha((self.runs.root/task/'result.json').read_bytes()),
                       settings=asdict(settings))
        return binding, request, snap, result

    def load(self, task: str, context: Any, settings: FieldSettings) -> dict | None:
        binding, request, snap, native = self.identity(task, context, settings)
        path = self.root/(sha(raw(binding))+'.json')
        if not path.exists(): return None
        envelope = loads(path.read_text(encoding='utf-8')); body = envelope['body']
        if envelope['sha256'] != sha(raw(body)) or body['binding'] != binding:
            raise ValueError(f'{self.effect_name}展示数据已改变，拒绝查看。')
        publication = M4EffectPublication.model_validate(body['publication'])
        d = publication.dataset
        if (d.consequence_type, d.quantity, d.unit, d.physical_definition, d.source_run_id) != (
                self.model, self.quantity, self.unit, self.physical_definition, task):
            raise ValueError(f'{self.effect_name}展示单位、物理含义或原任务不一致。')
        if self.input_type.model_validate_json(publication.input_snapshot_json) != snap:
            raise ValueError(f'{self.effect_name}场与计算输入不一致。')
        if self.result_type.model_validate_json(publication.upstream_result_json) != native:
            raise ValueError(f'{self.effect_name}场与原计算结果不一致。')
        if any(body.get(k) != v for k, v in self.geometry(native).items()):
            raise ValueError(f'{self.effect_name}场的几何或展示量说明不一致。')
        source_metadata=self.source_metadata(task,request,snap,native)
        if source_metadata and body.get('source_metadata') != source_metadata:
            raise ValueError(f'{self.effect_name}场的来源限制说明不一致。')
        expected_levels=list(self.thresholds(snap))
        if body[self.thresholds_key]!=expected_levels or body['quality']!='SCREENING_ONLY':
            raise ValueError('展示阈值或质量属性与原输入不一致。')
        x, y = np.asarray(body['x_m']), np.asarray(body['y_m'])
        points = publication.dataset.grid.points
        if len(points) != len(x)*len(y) or len(x) != settings.nodes_per_axis or len(y) != settings.nodes_per_axis:
            raise ValueError(f'{self.effect_name}采样网格不完整。')
        if any((p.global_x_m,p.global_y_m,p.evaluation_height_m)!=(float(a),float(b),0.)
               for p,(b,a) in zip(points,((b,a) for b in y for a in x))):
            raise ValueError(f'{self.effect_name}采样坐标不一致。')
        values = np.array([v.value/self.display_divisor if v.value is not None else np.nan
                           for v in publication.dataset.values]).reshape(len(y),len(x))
        if body['boundary'] != boundary_info(values, tuple(body[self.thresholds_key])):
            raise ValueError(f'{self.effect_name}边界状态与数据不一致。')
        return {**body, self.values_key:values, 'path':str(path)}

    def generate(self, task: str, context: Any, settings: FieldSettings,
                 progress=lambda state:None, cancel_check=lambda:False) -> dict:
        """Explicit user action; each raw node is evaluated by frozen D09."""
        progress(dict(stage='正在读取已有场数据',percent=2,phase='cache_lookup'))
        if cancel_check():raise InterruptedError('用户取消了空间场生成。')
        existing = self.load(task, context, settings)
        if existing is not None:
            progress(dict(stage='已读取已有场数据',percent=88,phase='cache_hit'))
            return existing
        progress(dict(stage='正在准备采样',percent=5,phase='prepare'))
        binding, request, snap, result = self.identity(task, context, settings)
        self.runs.session()  # read-only workspaces cannot write derived resources
        from modules.module4_fire_explosion.publication import publish_m4_effect_field
        levels = self.thresholds(snap)
        # Radius is used ONLY to plan a domain; heat flux never comes from it.
        radius = settings.initial_half_width_m or min(settings.max_half_width_m, self.initial_radius(result))
        history = []
        possible_rounds=1
        planned_radius=radius
        if settings.automatic:
            while possible_rounds<settings.max_expansions+1 and planned_radius<settings.max_half_width_m:
                planned_radius=min(planned_radius*2,settings.max_half_width_m);possible_rounds+=1
        for iteration in range(possible_rounds):
            if cancel_check():raise InterruptedError('用户取消了空间场生成。')
            n = settings.nodes_per_axis
            x = np.linspace(snap.source_x_m-radius,snap.source_x_m+radius,n)
            y = np.linspace(snap.source_y_m-radius,snap.source_y_m+radius,n)
            x[n//2]=snap.source_x_m;y[n//2]=snap.source_y_m
            grid = GridDefinition(grid_id=sha(raw(binding)),grid_version='1',crs_definition=request['metadata']['crs'],
                length_unit='m',support_type='point_set',points=tuple(dict(point_id=f'y{i}_x{j}',
                    global_x_m=float(a),global_y_m=float(b),evaluation_height_m=0.) for i,b in enumerate(y) for j,a in enumerate(x)))
            ctx = self.publication_context(task,binding,request,snap,radius)
            def point_progress(done,total):
                fraction=(iteration+done/total)/possible_rounds
                progress(dict(stage=f'正在计算场值（第{iteration+1}/{possible_rounds}轮）',
                    percent=8+int(68*fraction),phase='evaluate',completed=done,total=total,
                    half_width_m=radius))
            publication = publish_m4_effect_field(
                self.model,snap,input_bytes=self.publication_input_bytes(request,snap),
                context=ctx,target_grid=grid,progress_callback=point_progress,cancel_check=cancel_check)
            if self.result_type.model_validate_json(publication.upstream_result_json)!=result:
                raise ValueError(f'当前模型与原{self.effect_name}结果不一致，未保存展示数据。')
            values = np.array([v.value/self.display_divisor if v.value is not None else np.nan
                               for v in publication.dataset.values]).reshape(n,n)
            boundary = boundary_info(values,levels)
            history.append(dict(half_width_m=radius,points=n*n,boundary=boundary))
            progress(dict(stage='正在检查采样边界',percent=max(77,8+int(68*(iteration+1)/possible_rounds)),
                phase='boundary',round=iteration+1,total_rounds=possible_rounds))
            if not settings.automatic or boundary['status']=='sampled_boundaries_clear' or radius>=settings.max_half_width_m:
                break
            if iteration==settings.max_expansions: break
            radius = min(radius*2, settings.max_half_width_m)
        if not np.isfinite(values).any(): raise ValueError(f'全部采样点均不适用，未生成可用{self.effect_name}场。')
        body = dict(binding=binding,publication=publication.model_dump(mode='json'),x_m=x.tolist(),y_m=y.tolist(),
                    boundary=boundary,history=history,quality='SCREENING_ONLY',**self.geometry(result))
        body[self.thresholds_key]=levels
        source_metadata=self.source_metadata(task,request,snap,result)
        if source_metadata:body['source_metadata']=source_metadata
        # Source or project changed while sampling? Never commit against new data.
        if self.identity(task,context,settings)[0] != binding: raise ValueError('求值期间原资料发生变化，未保存展示数据。')
        if cancel_check():raise InterruptedError('用户取消了空间场生成。')
        progress(dict(stage='正在保存场数据',percent=82,phase='save'))
        self.root.mkdir(exist_ok=True)
        target=self.root/(sha(raw(binding))+'.json')
        temp=self.root/(uuid4().hex+'.tmp')
        try:
            put(temp,dict(body=body,sha256=sha(raw(body))))
            # Parallel requests for the same binding share its immutable field.
            try: publish_new_file(temp,target)
            except FileExistsError: pass
        finally:
            if temp.exists():
                try:temp.unlink()
                except OSError:logging.getLogger(__name__).warning('Derived temporary file could not be removed: %s',temp,exc_info=True)
        progress(dict(stage='正在回读核验场数据',percent=86,phase='verify'))
        result=self.load(task,context,settings)
        if result is None:raise ValueError(f'{self.effect_name}展示数据未保存成功。')
        return result
