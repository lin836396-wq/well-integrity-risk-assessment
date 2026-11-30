"""Current risk-source catalogue. Histories and payloads remain immutable."""
from .risk_workspace import binding


def identity(request, task):
    meta = request.get('metadata', {})
    # Scene IDs, never names. M4 and linked VCE share the fire scene identity.
    scene = meta.get('scene_id') or meta.get('scenario_id')
    if not scene:
        scene = request.get('inputs', {}).get('scenario_id') or request.get('inputs', {}).get('source_scenario_id')
    lane = 'm3' if request['kind'] == 'm3' else 'm4'
    return (lane, scene or ('unidentified:' + task), 'vce' if request['kind']=='link' else request.get('model'))


def current_sources(runs, region):
    groups = {}
    from .scenario_workspace import STEADY,TRANSIENT,DEGADIS
    records=(runs.list_models((STEADY,TRANSIENT,DEGADIS,'jet_fire','fireball','vce','steady_vce'))
             if hasattr(runs,'list_models') else runs.list())
    requests={task:request for task,request,_ in records}
    for task, request, state in records:
        if request.get('kind') not in ('m3', 'm4', 'link') or binding(request) != region:
            continue
        key = identity(request, task)
        linked=request.get('metadata',{}).get('linked_task_id')
        if request['kind']=='link' and linked and key[1].startswith('unidentified:'):
            origin=requests.get(linked)
            if origin is not None:key=('m4',identity(origin,linked)[1],'vce')

        groups.setdefault(key, []).append((task, request, state))
    revisions={}
    if groups and hasattr(runs,'session'):
        from .fire_adapter import FireSceneStore
        from .trial_workspace import TrialScenarioWorkspace
        session=runs.session()
        for _,saved in FireSceneStore(session).items():
            key=('m4',saved['scene_id']);revisions[key]=max(revisions.get(key,0),saved['revision'])
        for _,saved,error in TrialScenarioWorkspace(session).items():
            if error:raise ValueError('场景历史资料无法核验，请检查项目配套目录。')
            s=saved.document.scenario;key=('m3',s.scenario_id)
            revisions[key]=max(revisions.get(key,0),s.scenario_version)
    result = []
    for key, history in groups.items():
        history.sort(key=lambda v: (v[1].get('created_at', ''), v[0]), reverse=True)
        chosen = history[0]
        task, request, state = chosen
        kind = 'toxic_dispersion' if request['kind'] == 'm3' else 'vce' if request['kind'] == 'link' else request['model']
        # Dynamic M3 payloads are not a supported steady risk consequence.
        from .scenario_workspace import DEGADIS,STEADY
        heavy=request['kind']=='m3' and request['model']==DEGADIS
        if request['kind'] == 'm3' and request['model'] not in (STEADY,DEGADIS):
            continue
        if heavy and (request['inputs'].get('diagnostic_only',True) or not any(
                c['component_id']=='H2S' and c['mole_fraction']>0 for c in request['inputs'].get('components',()))):continue
        reason = '缺少可核实的原始事故场景编号。' if key[1].startswith('unidentified:') else ''
        meta=request.get('metadata',{})
        revision=meta.get('scene_revision' if key[0]=='m4' else 'scenario_version')
        if revision is not None and revisions.get(key[:2],0)>int(revision):
            reason='输入已更新，请重新计算。'
        from .vce_center_state import stale_reason
        reason = reason or stale_reason(runs, task)
        if not reason and hasattr(runs,'session'):
            from .base_data_freshness import task_base_reason
            reason=task_base_reason(runs,task)
        if state['status']!='succeeded':
            from .latest_results import state_text
            reason=state_text(state)+(('；'+reason) if reason else '')
        elif not (runs.root/task/('degadis_field.json' if heavy else 'dataset.json')).exists():reason='最新后果文件缺失，请检查项目配套目录。'
        result.append(dict(task=task, scene_key=list(key), history_tasks=[v[0] for v in history],
                           name=request.get('metadata', {}).get('name', task), kind=kind,
                           state=reason or state['status']))
    return sorted(result,key=lambda row:tuple(row['scene_key']))


def source_notice(runs, tasks):
    messages = []
    catalogues = {}
    for task in tasks:
        try:
            request = getattr(runs,'describe',runs.request)(task); region = binding(request)
            if region not in catalogues: catalogues[region] = current_sources(runs, region)
            matching = [r for r in catalogues[region] if task in r['history_tasks']]
            if not matching: messages.append('后果来源已缺失或不再属于当前有效场景。')
            elif matching[0]['task'] != task: messages.append('后果来源已有更新记录，当前风险对应旧输入，请重新计算；最新失败时不会回退旧成功结果。')
            elif matching[0]['state'] != 'succeeded': messages.append(matching[0]['state'])
        except (OSError, ValueError, KeyError):
            messages.append('后果来源无法核验，请检查项目配套资料。')
    return '；'.join(dict.fromkeys(messages))
