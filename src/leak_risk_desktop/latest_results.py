"""Daily catalogues only. Never delete or rewrite historical task payloads."""
from .risk_workspace import binding

STATUS = {'succeeded':'计算完成','partial':'部分结果','failed':'计算失败',
          'cancelled':'已取消','queued':'等待计算','running':'正在计算',
          'interrupted':'上次未完成','unavailable':'结果不可用'}


def identity(request, task):
    meta=request.get('metadata',{});inputs=request.get('inputs',{})
    kind=request.get('kind');model=request.get('model')
    owner=request.get('workspace_id');region=binding(request)
    if model=='risk_overlay_v1':
        return owner,model,tuple(sorted(s.get('task','') for s in inputs.get('sources',[])))
    if model=='risk_v14':
        base=inputs.get('base',{});grid=inputs.get('independent_grid',{})
        if meta.get('wind_rose_contract'):
            kinds=tuple(sorted({s.get('consequence_type','') for s in base.get('scenarios',[])}))
            return owner,'m5-wind-rose',grid.get('region_id'),grid.get('grid_id'),meta.get('base_scenario_id',meta.get('base_source_task')),kinds
        selected=set(base.get('selected_scenario_ids',[]))
        datasets={d.get('result_dataset_id'):d for d in base.get('datasets',[])}
        scenes=tuple(sorted((datasets.get(s.get('result_dataset_id'),{}).get('source_scenario_id',s['scenario_id']),s.get('consequence_type',''))
            for s in base.get('scenarios',[]) if s['scenario_id'] in selected))
        # Grid revision and consequence task IDs are input revisions, not new
        # evaluation tasks. Different independent grids or scene sets remain.
        return owner,'m5',grid.get('region_id'),grid.get('grid_id'),scenes or (task,)
    scene=meta.get('scene_id') or meta.get('scenario_id') or inputs.get('scenario_id')
    family='m4' if kind in ('m4','link') else kind
    result_type='vce' if kind=='link' else model
    return owner,region,family,result_type,scene or ('unidentified',task)


def daily_rows(runs):
    groups={}
    # ISO UTC creation timestamps are persisted with microseconds, unaffected
    # by extraction/copy mtimes. Sequence is used when the producer provides it.
    for row in sorted(runs.list(),key=lambda v:(v[1].get('created_at',''),
            v[1].get('metadata',{}).get('calculation_sequence',0),v[0]),reverse=True):
        groups.setdefault(identity(row[1],row[0]),row)
    return list(groups.values())


def resolve_selection(runs,task,rows=None):
    rows=daily_rows(runs) if rows is None else rows
    if not task:return None
    if any(r[0]==task for r in rows):return task
    try:key=identity(runs.request(task),task)
    except (OSError,ValueError,KeyError):return None
    return next((t for t,r,s in rows if identity(r,t)==key),None)


def state_text(state):
    text=STATUS.get(state.get('status'),'状态未知')
    message=state.get('message','')
    if state.get('status')=='partial' and '社会风险' in message and ('已汇总' in message or '已完成' in message):
        return '个人风险部分覆盖 · 社会风险已完成'
    return text+('：'+state['message'] if state.get('status') not in ('succeeded','partial') and state.get('message') else '')


def risk_input_notice(q,editor, *, wind_rose=False):
    """Cheap comparison of current draft to saved input, no consequence reload."""
    from modules.module5_risk.scenario_frequency import evaluate,TOXIC_POLICY
    steady={d.result_dataset_id for d in q.base.datasets if d.model_version=='gaussian_briggs_v1.1'}
    if any(s.selected_for_risk and s.consequence_type=='toxic_dispersion' and s.result_dataset_id in steady
           and (s.scenario_id not in q.steady_factors or not s.probability_definition.startswith(TOXIC_POLICY)) for s in q.base.scenarios):
        return '旧口径结果：稳态有毒扩散尚未按未立即且未延迟点火分支评价，请重新计算风险。'
    key=f'{q.independent_grid.region_id}:{q.independent_grid.region_version}'
    saved=(editor.data or {}).get('regions',{}).get(key,{})
    rows=editor._rows if getattr(editor,'key',None)==key else saved.get('rows',[])
    selected=[r for r in rows if r.get('selected')]
    if not wind_rose and (saved or rows) and set(r['task'] for r in selected)!=set(q.source_tasks):
        return '参与场景已变更，需重新计算。当前图仍显示原勾选范围的结果。'
    if not saved:return ''
    changed=saved.get('grid')!=q.independent_grid.model_dump(mode='json')
    plan=getattr(editor,'population_plan',None) if getattr(editor,'key',None)==key else None
    latest_plan=plan.model_dump(mode='json') if plan is not None else saved.get('population_plan')
    frozen_plan=q.population_plan.model_dump(mode='json') if q.population_plan is not None else None
    from .population_sync import plan_basis,population_basis,target_basis
    changed |= plan_basis(latest_plan)!=plan_basis(frozen_plan)
    # M1 can change before the risk editor has been visited or saved again.
    if q.population_plan is not None and getattr(editor,'host',None) is not None:
        from .m6_gis_data import M1SpatialReader
        from modules.module5_risk.object_population import snapshot_objects
        from .risk_target_population import sync_targets
        reader=M1SpatialReader(editor.host.session)
        # The selector holds the region's project-member RecordRef; its ID is
        # not the aggregate region ID persisted in a risk grid.
        context=None
        for ref,_,_ in reader.list_regions():
            candidate=reader.load(ref)
            if (candidate.region_id,candidate.version)==(q.independent_grid.region_id,q.independent_grid.region_version):
                context=candidate;break
        if context is None:changed=True
        else:
            changed |= tuple(map(population_basis,q.population_plan.objects))!=tuple(map(population_basis,snapshot_objects(context)))
            changed |= list(map(target_basis,q.targets))!=list(map(target_basis,sync_targets(context,q.targets)))
    # Compare only the currently viewed evaluation scene set; another subset
    # does not make this distinct evaluation task disappear.
    if set(r['task'] for r in selected)==set(q.source_tasks):
        for task,scene in zip(q.source_tasks,q.base.scenarios):
            row=next(r for r in selected if r['task']==task)
            try:
                values,_,annual=evaluate(row,scene.consequence_type)
                changed |= annual!=scene.annual_frequency
                record=q.selection_basis.get(scene.scenario_id,{})
                if record.get('factors'):changed |= record['factors']!=values
                if scene.scenario_id in q.steady_factors:changed |= values!=q.steady_factors[scene.scenario_id]
                exposure=next((e for e in (*q.toxic_exposures,*q.thermal_exposures) if e.scenario_id==scene.scenario_id),None)
                if exposure:changed |= float(row.get('exposure_s',''))!=exposure.input_time_s
            except (ValueError,TypeError):changed=True
    return '输入已更新，请重新计算（此图仍为原输入结果）。' if changed else ''


def current_static_rows(runs, scenarios, region):
    """Completed static results for the current saved scenarios and exact map."""
    from .m6_gis_data import dispersion_region_identity
    current = {r.scenario_id: r for r in scenarios.current_calculation_inputs()}
    rows = []
    for task, request, state in daily_rows(runs):
        if request.get("kind") != "m3" or request.get("model") not in (
                "gaussian_briggs_v1.1", "degadis_diagnostic_v0.1.2"):
            continue
        meta = request.get("metadata", {})
        scene = current.get(meta.get("scenario_id"))
        if (scene is None or scene.issue or scene.snapshot_ref is None
                or scene.current_version != meta.get("scenario_version")
                or scene.calculation_mode != request.get("model")
                or state.get("status") != "succeeded"
                or request.get("workspace_id") != runs.owner
                or request.get("inputs", {}).get("diagnostic_only") is True):
            continue
        try:
            saved_region = dispersion_region_identity(request)
        except ValueError:
            continue
        if saved_region == region:
            rows.append((task, request, state))
    return rows
