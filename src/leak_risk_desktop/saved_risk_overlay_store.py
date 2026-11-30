"""M5 immutable overlay tasks; M6 reads the saved numbers without recomputation."""
from dataclasses import asdict
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator
from modules.module5_risk.independent_grid import RiskGridConfig
from modules.module5_risk.phase2_contracts import ScenarioFatalitiesV13, FNCurvePointV13

MODEL = 'risk_overlay_v1'


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class SourceBinding(Contract):
    task: str
    request_sha256: str
    content_sha256: str
    result_sha256: str


class OverlayInput(Contract):
    schema_version: Literal['saved_risk_overlay_input_v1'] = 'saved_risk_overlay_input_v1'
    project_id: str
    sources: tuple[SourceBinding, ...]

    @model_validator(mode='after')
    def unique(self):
        if not self.sources or len({s.task for s in self.sources}) != len(self.sources):
            raise ValueError('至少选择一项原始风险结果，且不能重复选择同一任务。')
        return self


class SourceSnapshot(Contract):
    task: str
    name: str
    grid: RiskGridConfig
    leaves: list[dict]
    values: dict[str, FiniteFloat | None]
    points: dict[str, tuple[FiniteFloat, FiniteFloat, FiniteFloat]]
    fatalities: tuple[ScenarioFatalitiesV13, ...]
    population: str
    ir_issue: str = ''
    social_issue: str = ''
    issue: str = ''
    kinds: tuple[str, ...] = ()
    scene_names: tuple[str, ...] = ()
    weather_count: int = 0
    ir_quality: str = 'SCREENING_ONLY'
    social_quality: str = 'SCREENING_ONLY'
    wind_rose: bool = False


class OverlayResult(Contract):
    schema_version: Literal['saved_risk_overlay_result_v1'] = 'saved_risk_overlay_result_v1'
    project_id: str
    calculation_run_id: str
    input_sha256: str
    title: Literal['所选场景叠加风险'] = '所选场景叠加风险'
    status: Literal['succeeded', 'partial']
    rows: tuple[SourceSnapshot, ...]
    grid: RiskGridConfig
    values: dict[str, FiniteFloat] | None
    fn: tuple[FNCurvePointV13, ...] | None
    ir_issues: tuple[str, ...]
    social_issues: tuple[str, ...]
    branches: int = Field(gt=0)
    risk_unit: Literal['次/年'] = '次/年'
    frequency_unit: Literal['次/年'] = '次/年'
    policy: Literal['saved_annual_values_no_probability_reweighting'] = 'saved_annual_values_no_probability_reweighting'
    rounding: Literal['ceil_after_scenario_total'] = 'ceil_after_scenario_total'

    @model_validator(mode='after')
    def consistent(self):
        if not self.rows or any(r.grid.project_id != self.project_id for r in self.rows):
            raise ValueError('叠加来源快照的项目归属不一致。')
        if self.grid != self.rows[0].grid or self.branches != sum(len(r.leaves) for r in self.rows):
            raise ValueError('叠加网格或分支数量与保存快照不一致。')
        if self.values is None:
            if not self.ir_issues:raise ValueError('缺少个人风险不可用原因。')
        elif (self.ir_issues or set(self.values) != set(self.rows[0].points)
              or any(v < 0 for v in self.values.values())):
            raise ValueError('保存的个人风险数值或评价点不完整。')
        if self.fn is None:
            if not self.social_issues:raise ValueError('缺少社会风险不可用原因。')
        elif self.social_issues or not self.fn:
            raise ValueError('保存的 F–N 曲线不完整。')
        expected = 'succeeded' if self.values is not None and self.fn is not None else 'partial'
        if self.status != expected:raise ValueError('叠加结果状态不一致。')
        return self

    def display_data(self):
        # Preserve validated types for plotting. Never invoke combine/build_fn here.
        return {k: getattr(self, k) for k in type(self).model_fields}


def source_binding(runs, task):
    import json
    request, state = runs.read(task)
    if (request.get('model') != 'risk_v14' or request.get('metadata', {}).get('saved_risk_overlay')
            or state.get('status') not in ('succeeded', 'partial')):
        raise ValueError(f'{task} 不是已完成、可核验的原始 M5 结果。')
    result_hash = state.get('files', {}).get('result.json')
    if not result_hash:raise ValueError(f'{task} 缺少已保存结果的哈希绑定。')
    binding = json.loads((runs.root/task/'binding.json').read_text(encoding='utf-8'))
    return SourceBinding(task=task, request_sha256=binding['request_sha256'],
                         content_sha256=request['content_sha256'], result_sha256=result_hash)


def submit_overlay(runs, tasks, progress_callback=None):
    """Explicit M5 action. Each requested recalculation appends an immutable task."""
    from uuid import uuid4
    from .saved_risk_overlay import overlay_catalogue
    latest = {t for t, _, _ in overlay_catalogue(runs)}
    if not set(tasks) <= latest:raise ValueError('风险任务已有更新，请刷新候选列表。')
    inputs = OverlayInput(project_id=runs.owner,
                          sources=tuple(source_binding(runs, t) for t in sorted(tasks)))
    data = inputs.model_dump(mode='json')
    task = runs.submit('m5', MODEL, data,
                       metadata={'name':'所选场景叠加风险', 'saved_risk_overlay':True, 'submission_id':uuid4().hex})
    _, state = runs.execute(task, progress_callback=progress_callback)
    if state['status'] not in ('succeeded', 'partial'):
        raise ValueError(state.get('message', '叠加结果未保存。'))
    return task


def compute_overlay(runs, request, progress_callback=None):
    """Only called by the M5 task executor; all arithmetic is the existing combine()."""
    from .saved_risk_overlay import read_saved, combine
    inputs = OverlayInput.model_validate(request['inputs'])
    if inputs.project_id != runs.owner:raise ValueError('叠加输入不属于当前项目。')
    rows = []
    for i, source in enumerate(inputs.sources):
        if progress_callback:
            progress_callback(dict(stage="读取已保存结果", completed=i, total=len(inputs.sources)))
        if source_binding(runs, source.task) != source:
            raise ValueError(f'{source.task} 的来源或数值文件已改变，请重新选择。')
        rows.append(read_saved(runs, source.task))
    output = combine(rows, progress=progress_callback)
    return OverlayResult(project_id=runs.owner, calculation_run_id=request['task_id'],
        input_sha256=request['content_sha256'],
        status='succeeded' if output['values'] is not None and output['fn'] is not None else 'partial',
        **{**output, 'rows':[SourceSnapshot.model_validate(asdict(r)) for r in rows]}).model_dump(mode='json')


def overlay_rows(runs):
    from .saved_risk_overlay import overlay_catalogue
    return [(t, r, s) for t, r, s in overlay_catalogue(runs)
            if r.get('model') == MODEL and s.get('status') in ('succeeded', 'partial', 'unavailable')]


def load_overlay(runs, task):
    """M6 read-back: verify this task's files and bindings, without any risk arithmetic."""
    request, state = runs.read(task)
    if request.get('model') != MODEL or state.get('status') not in ('succeeded', 'partial'):
        raise ValueError('叠加结果不可用：' + state.get('message', task))
    inputs = OverlayInput.model_validate(request['inputs'])
    result = OverlayResult.model_validate_json((runs.root/task/'result.json').read_bytes())
    if ((result.project_id, result.calculation_run_id, result.input_sha256) !=
            (runs.owner, task, request['content_sha256']) or inputs.project_id != runs.owner
            or [r.task for r in result.rows] != [s.task for s in inputs.sources]):
        raise ValueError('叠加结果与项目、来源清单或任务输入绑定不一致。')
    return result.display_data() | {'created_at':request['created_at'],
                                  'source_bindings':inputs.sources}
