"""Read-only aggregation of frozen M5 results. Never invokes a solver."""
from dataclasses import dataclass, field
import json
import math
from collections import OrderedDict
from types import SimpleNamespace
from pydantic import ConfigDict, create_model

from modules.module5_risk.v14 import RiskRequestV14, RiskResultV14
from modules.module5_risk.local_frame import same_frame
from modules.module5_risk.phase2_policy import fatalities_for_fn
from .latest_results import daily_rows


def _projection(name, contract, fields, **overrides):
    """Use existing field contracts; skip unrelated million-row display audits.

    TrialRuns has verified the entire immutable file hash before this reader.
    All numerical fields used in aggregation retain their original validators.
    """
    definitions = {k: (contract.model_fields[k].annotation, contract.model_fields[k]) for k in fields}
    definitions.update(overrides)
    return create_model(name, __config__=ConfigDict(extra='ignore'), **definitions)


_Body = _projection('SavedRiskBody', RiskResultV14.model_fields['result'].annotation,
    ('schema_version', 'implementation_version', 'project_id', 'calculation_run_id',
     'input_sha256', 'individual_risk', 'scenario_fatalities', 'ir_quality_status',
     'societal_quality_status'))
_Result = _projection('SavedRiskResult', RiskResultV14,
    ('schema_version', 'implementation_version', 'input_sha256', 'grid', 'status'), result=(_Body, ...))


@dataclass
class SavedRisk:
    task: str
    name: str
    grid: object = None
    leaves: list = field(default_factory=list)
    values: dict = field(default_factory=dict)
    points: dict = field(default_factory=dict)
    fatalities: tuple = ()
    population: str = ''
    ir_issue: str = ''
    social_issue: str = ''
    issue: str = ''
    kinds: tuple = ()
    scene_names: tuple = ()
    weather_count: int = 0
    ir_quality: str = 'SCREENING_ONLY'
    social_quality: str = 'SCREENING_ONLY'
    wind_rose: bool = False


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def overlay_catalogue(runs):
    """Apply the unchanged latest-task rule to risk tasks only.

    Other result families can contain many gigabytes of consequence arrays;
    enumerating them is not needed to choose already-saved M5 results.
    """
    if hasattr(runs, 'list_models'):
        reader = runs.list_models
        return daily_rows(SimpleNamespace(list=lambda: reader(('risk_v14', 'risk_overlay_v1'))))
    return daily_rows(runs)


def read_saved(runs, task):
    request, state = runs.read(task)
    row = SavedRisk(task, request.get('metadata', {}).get('name', task))
    metadata = request.get('metadata', {})
    row.wind_rose = bool(metadata.get('wind_rose_contract'))
    scenes = request.get('inputs', {}).get('base', {}).get('scenarios', [])
    row.kinds = tuple(sorted({s.get('consequence_type', '') for s in scenes}))
    row.weather_count = len({(s.get('physical_event_id'), s.get('met_bin_id')) for s in scenes})
    try:
        if request.get('model') != 'risk_v14' or request.get('metadata', {}).get('saved_risk_overlay'):
            raise ValueError('该记录不属于原始 M5 风险结果。')
        if state.get('status') not in ('succeeded', 'partial'):
            raise ValueError('最新任务未完成或文件校验失败：' + state.get('message', ''))
        cache_key = None
        cache = getattr(runs, '_overlay_contract_cache', None)
        if hasattr(runs, '_file_stamp'):
            folder = runs.root / task
            cache_key = (runs.owner, task, *(runs._file_stamp(folder/name)
                for name in ('request.json', 'binding.json', 'state.json', 'result.json')))
            if cache is None:
                cache = runs._overlay_contract_cache = OrderedDict()
        checked = cache.get(cache_key) if cache is not None else None
        if checked is not None:
            cache.move_to_end(cache_key)
            return checked
        q = RiskRequestV14.model_validate(request['inputs'])
        input_hash = q.sha256()
        expected_grid = q.independent_grid
        expected_run = q.base.calculation_run_id
        expected_points = {p.point_id: p.coordinate for p in q.base.risk_grid.points}
        scenarios = q.base.scenarios
        selection_basis = q.selection_basis
        # The complete validated input can contain all 48 consequence fields.
        # Release those models before parsing the independently verified result.
        del q
        out = _Result.model_validate_json((runs.root / task / 'result.json').read_bytes())
        r = out.result
        row.ir_quality, row.social_quality = r.ir_quality_status, r.societal_quality_status
        if (out.input_sha256 != input_hash or r.input_sha256 != out.input_sha256
                or out.grid != expected_grid or r.project_id != runs.owner
                or r.calculation_run_id != expected_run):
            raise ValueError('项目、输入哈希、计算任务或网格绑定不一致。')
        row.grid = out.grid
        rose_parent_name = ''
        if row.wind_rose and metadata.get('base_source_task'):
            try:
                rose_parent_name = runs.describe(metadata['base_source_task']).get('metadata', {}).get('name', '')
            except (ValueError, OSError, KeyError):
                pass
        for scene in scenarios:
            if not scene.selected_for_risk:
                continue
            source = selection_basis.get(scene.scenario_id, {}).get('task', '')
            parent_name = rose_parent_name
            try:
                describe = getattr(runs, 'describe', runs.request)
                # The saved M5 contract already binds each weather leaf to its
                # consequence task. Only its human-readable parent name is
                # needed here; do not reload 48 large VCE input arrays for it.
                origin = describe(source) if source and not row.wind_rose else {}
                linked = origin.get('metadata', {}).get('linked_task_id')
                weather = describe(linked) if linked else origin
                meta = weather.get('metadata', {})
                parent = describe(meta['source_task_id']) if meta.get('weather_case_id') and meta.get('source_task_id') else weather
                if not row.wind_rose:
                    parent_name = parent.get('metadata', {}).get('name', '') if parent.get('kind') == 'm3' else ''
            except (ValueError, OSError, KeyError):
                pass
            row.leaves.append(dict(parent=scene.physical_event_id, parent_name=parent_name,
                weather=scene.met_bin_id, kind=scene.consequence_type, sid=scene.scenario_id,
                source=source, annual=scene.annual_frequency,
                name=selection_basis.get(scene.scenario_id, {}).get('name', parent_name),
                weather_label=f'天气分支 {len(row.leaves)+1}' if row.wind_rose else '原场景天气'))
        row.scene_names = tuple(sorted({leaf['parent_name'] for leaf in row.leaves if leaf['parent_name']}))
        if row.wind_rose:
            row.name = f'{rose_parent_name or "已保存场景"}｜风玫瑰风险｜{row.weather_count} 个天气分支'
        row.points = {p.point.point_id: p.point.coordinate for p in r.individual_risk}
        row.values = {p.point.point_id: p.risk_a_inv for p in r.individual_risk}
        if row.points != expected_points or len(row.points) != len(r.individual_risk):
            row.ir_issue = '个人风险评价点缺失或重复。'
        elif any(v is None for v in row.values.values()):
            unknown = sum(v is None for v in row.values.values())
            row.ir_issue = f'个人风险有 {unknown} 个位置后果未知，不能按零叠加。'
        row.fatalities = r.scenario_fatalities
        try:
            if len(row.fatalities) != len(row.leaves) or {f.scenario_id for f in row.fatalities} != {leaf['sid'] for leaf in row.leaves}:
                raise ValueError('实际事故分支的死亡人数台账缺失或重复。')
            saved_fn(row.fatalities)
        except ValueError as exc:
            row.social_issue = str(exc)
        if cache is not None:
            # Retain just validated saved values and provenance, not hundreds
            # of MB of source consequence arrays or their validation models.
            cache[cache_key] = row
            while len(cache) > 32:
                cache.popitem(last=False)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        row.issue = str(exc)
    return row


def candidates(runs):
    # Resolve latest identities before availability filtering: never fall back
    # to a historical snapshot when its latest task cannot be aggregated.
    rows = [read_saved(runs, task) for task, request, state in overlay_catalogue(runs)
            if request.get('model') == 'risk_v14' and state.get('status') in ('succeeded', 'partial')
            and not request.get('metadata', {}).get('saved_risk_overlay')]
    return [row for row in rows if not row.issue and (not row.ir_issue or not row.social_issue)]


def combine(rows, progress=None):
    if not rows:
        raise ValueError('请至少勾选一项风险结果。')
    if len({r.task for r in rows}) != len(rows):
        raise ValueError('同一风险任务重复选择。')
    for row in rows:
        if row.issue:
            raise ValueError(f'{row.name}：{row.issue}')
        if not row.leaves or row.grid is None:
            raise ValueError(f'{row.name}：缺少分支或网格。')
    seen = {}
    for row in rows:
        for index, leaf in enumerate(row.leaves, 1):
            kind = leaf.get('kind')
            keys = []
            if leaf.get('source'):
                keys.append(('source', leaf['source'], kind))
            if leaf.get('parent') and leaf.get('weather') is not None:
                keys.append(('branch', leaf['parent'], canonical(leaf['weather']), kind))
            for key in keys:
                if key in seen:
                    previous, old_leaf = seen[key]
                    source = leaf.get('parent_name') or old_leaf.get('parent_name') or '所选泄漏'
                    label = {'toxic_dispersion':'有毒扩散','vce':'VCE','jet_fire':'喷射火','fireball':'火球'}.get(kind,kind)
                    raise ValueError(f'{previous.name} 与 {row.name} 存在重复事故分支：来源“{source}”，{label}，{leaf.get("weather_label") or f"天气分支 {index}"}。整份风玫瑰结果与其天气分支不能重复叠加。')
            for key in keys:seen[key] = (row, leaf)
    first = rows[0]
    ir_issues = [r.name + '：' + r.ir_issue for r in rows if r.ir_issue]
    social_issues = [r.name + '：' + r.social_issue for r in rows if r.social_issue]
    for row in rows:
        if (not row.values or set(row.values) != set(row.points)
                or any(v is None or not math.isfinite(v) or v < 0 for v in row.values.values())):
            ir_issues.append(row.name + ' 的年个人风险存在未知、缺失或无效数值。')

    for row in rows[1:]:
        pair = first.name + ' 与 ' + row.name
        a, b = first.grid, row.grid
        if (a.crs_definition in ('local', 'LOCAL', '') and
                (a.region_id, a.region_version) != (b.region_id, b.region_version)):
            ir_issues.append(pair + ' 的局部坐标缺少共同区域原点，无法确定为同一实际位置。')
        if not same_frame(a.crs_definition, b.crs_definition):
            ir_issues.append(pair + ' 的坐标系无法对应。')
        if a.height_m != b.height_m or set(first.points.values()) != set(row.points.values()):
            ir_issues.append(pair + ' 的实际评价位置或高度无法逐点对应。')
    for row in rows:
        if len(set(row.points.values())) != len(row.points):
            ir_issues.append(row.name + ' 存在重复评价位置，无法逐点对应。')
    if progress: progress(dict(stage='个人风险逐点汇总', completed=0, total=1))
    values = None
    if not ir_issues:
        maps = [{r.points[k]: v for k, v in r.values.items()} for r in rows]
        values = {}
        step = max(1, len(first.points)//100)
        for i, (pid, xyz) in enumerate(first.points.items(), 1):
            values[pid] = math.fsum(m[xyz] for m in maps)
            if progress and (i % step == 0 or i == len(first.points)):
                progress(dict(stage='个人风险逐点汇总', completed=i, total=len(first.points)))
    if progress: progress(dict(stage='个人风险逐点汇总', completed=1, total=1))
    if progress: progress(dict(stage='社会风险 F–N 汇总', completed=0, total=1))
    fn = None
    if not social_issues:
        try:
            fn = saved_fn(tuple(f for r in rows for f in r.fatalities))
        except ValueError as exc:
            social_issues.append('所选任务的死亡人数台账无法汇总：' + str(exc))
    if progress: progress(dict(stage='社会风险 F–N 汇总', completed=1, total=1))
    return dict(rows=rows, grid=first.grid, values=values, fn=fn,
                ir_issues=ir_issues, social_issues=social_issues, branches=sum(len(r.leaves) for r in rows))


def saved_severity(branch):
    return fatalities_for_fn(branch.expected_fatalities,
                             positive_underflow=branch.expected_fatalities_underflow)


def saved_fn(rows):
    """Aggregate saved annual branch frequencies using ceil of expected deaths."""
    from modules.module5_risk.phase2_contracts import FNCurvePointV13
    if not rows:
        raise ValueError('缺少实际事故分支死亡人数台账。')
    branches = []
    for row in rows:
        n, f = row.expected_fatalities, row.annual_frequency
        if n is None or not math.isfinite(n) or n < 0 or not math.isfinite(f) or f < 0:
            raise ValueError('事故分支期望死亡人数或年频率缺失或无效。')
        branches.append((saved_severity(row), f, row.scenario_id))
    thresholds = sorted(set(range(1, 1001)) | {n for n, _, _ in branches if n > 0} | {n+1 for n, _, _ in branches if n > 0})
    return tuple(FNCurvePointV13(n_threshold=n,
        exceedance_frequency_a_inv=math.fsum(f for severity, f, _ in branches if severity >= n),
        included_scenario_ids=tuple(sid for severity, _, sid in sorted(branches,key=lambda b:b[2]) if severity >= n),
        n_basis='ceil_scenario_expected_fatalities', judgement_status='NOT_JUDGED') for n in thresholds)
