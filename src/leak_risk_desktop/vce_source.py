"""Current steady-source binding for the VCE editor (no solver calls)."""
from datetime import datetime
from .scenario_workspace import ScenarioWorkspace
from .trial_service import loads, STEADY
from .gas_compatibility import request_compatibility, GasCompatibilityError


def region_record(request):
    return next((x for x in request.get('metadata',{}).get('source_records',[])
                 if x.get('source_type')=='m1_region_selection'),{})


def current_sources(session, runs, region, well=None):
    """One latest successful registered task per current stable scenario/version.

    Task creation timestamps, never filesystem mtimes, determine recency.
    Saved M2 versions are authoritative; orphaned histories cannot resurrect.
    """
    if region is None:return []
    current={x.scenario_id:x for x in ScenarioWorkspace(session).current_calculation_inputs()}
    groups={}
    for task,request,state in runs.list():
        if (request.get('kind'),request.get('model'))!=('m3',STEADY):continue
        ref=region_record(request);snapshot=request['inputs'];sid=snapshot['scenario_id']
        if ref.get('record_id')!=region.aggregate_id:continue
        if well is not None and ref.get('station_id')!=well.station_id:continue
        if current and sid not in current:continue
        stamp=datetime.fromisoformat(request['created_at']).timestamp()
        groups.setdefault(sid,[]).append((stamp,task,request,state))
    rows=[]
    for sid,items in groups.items():
        item=current.get(sid)
        # Never use an old version after the scenario has been saved again.
        matching=[x for x in items if item is None or x[2]['inputs']['scenario_version']==item.current_version]
        successful=[x for x in matching if x[3].get('status')=='succeeded']
        checks={x[1]:request_compatibility(session,x[2],region,well) for x in successful} if session is not None else {}
        compatible=[x for x in successful if x[1] in checks and checks[x[1]].status=='compatible']
        _,task,request,state=max(compatible or successful or matching or items,key=lambda x:(x[0],x[1]))
        ref=region_record(request);issue=''
        if item and not matching:issue=f'已找到稳态扩散结果，但其场景版本为第{request["inputs"]["scenario_version"]}版，当前VCE关联第{item.current_version}版，属于不同的场景版本，不能直接使用。'
        elif item and item.issue:issue='当前场景计算输入不可用：'+item.issue
        elif int(ref.get('version',0))!=region.version:issue='扩散结果的区域版本与当前区域不一致。'
        elif state.get('status')!='succeeded':
            issue=('扩散结果文件缺失或无法读取。' if state.get('status')=='unavailable' else '最新稳态高斯任务未成功完成。')+' '+state.get('message','')
        comparison=checks.get(task)
        if not issue and comparison and comparison.status!='compatible':issue=comparison.message
        if not issue and session is not None:
            from .base_data_freshness import stale_base_reason
            issue=stale_base_reason(session,request)
        rows.append(dict(scenario_id=sid,task=task,request=request,state=state,issue=issue,comparison=comparison,
            name=item.scenario_name if item else request.get('metadata',{}).get('name',sid)))
    return rows


def resolve_source(session,runs,region,well,task):
    if not task:raise ValueError('未找到与当前场景匹配的稳态高斯计算结果；请在继承来源中选择场景。')
    old=runs.request(task);sid=old['inputs'].get('scenario_id')
    matches=[x for x in current_sources(session,runs,region,well) if x['scenario_id']==sid]
    if len(matches)!=1:raise ValueError('未找到与当前项目、区域、井站和场景匹配的稳态高斯计算结果。')
    row=matches[0]
    if row['issue']:
        comparison=row.get('comparison')
        if comparison and comparison.status!='compatible' and row['issue']==comparison.message:raise GasCompatibilityError(comparison)
        raise ValueError(row['issue'])
    if row['task']!=task:raise ValueError('稳态来源已更新，请读取/刷新可燃云候选后再计算。')
    request,state=runs.read(task)
    if state['status']!='succeeded':raise ValueError('扩散结果文件缺失或无法读取：'+state.get('message',''))
    try:payload=loads((runs.root/task/'result.json').read_text(encoding='utf-8'))['payload']
    except (ValueError,KeyError,OSError) as error:raise ValueError('扩散结果文件缺失或无法读取。') from error
    snapshot=request['inputs']
    if payload.get('snapshot_id')!=snapshot['snapshot_id'] or payload.get('scenario_id')!=sid:
        raise ValueError('扩散结果与当前输入快照不一致，不能生成可燃云。')
    if 'mixture_concentration_kg_m3' not in payload:
        raise ValueError('扩散结果缺少天然气混合物质量浓度（kg/m³），不能生成可燃云。')
    if session is not None:
        comparison=request_compatibility(session,request,region,well)
        if comparison.status!='compatible':raise GasCompatibilityError(comparison)
    return request,payload
