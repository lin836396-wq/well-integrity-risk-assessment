"""Checked integral reuse and current-vs-historical consequence selection."""
from .trial_service import loads,raw,sha
from services.vce_center import volume_center,validate_center


def integral_identity(request):
    return sha(raw(dict(inputs=request['inputs'],region_id=request['metadata'].get('region_id'),
        region_version=request['metadata'].get('region_version'),
        vertical_search=(request.get('options') or {}).get('vertical_search'))))


def read_integral(runs,task,request):
    source,state=runs.read(task)
    if source.get('kind') not in ('link','cloud') or state['status'] not in ('succeeded','partial'):
        raise ValueError('可燃云积分来源未完成或资料缺失，请重新生成候选。')
    if integral_identity(source)!=integral_identity(request):
        raise ValueError('可燃云积分的项目、区域、稳态工况或网格已变化，请重新生成候选。')
    from .flammable_projection import load_projection
    projection,_=load_projection(runs,task,source)
    if projection is None:raise ValueError('历史结果没有可追溯可燃柱数据，请生成候选。')
    document=loads((runs.root/task/'result.json').read_text(encoding='utf-8'))
    # A new flammability dataset must never silently reuse old integrated cells.
    from contracts.m3_input import M3InputSnapshot
    from services.mixture_flammability import mixture_limits
    limits=mixture_limits(M3InputSnapshot.model_validate(request['inputs']['snapshot']).components)
    summary=document.get('summary',{})
    if (summary.get('flammability_dataset_version')!=limits.dataset_version or
        summary.get('lfl_vol_percent')!=limits.lfl_vol_percent or summary.get('ufl_vol_percent')!=limits.ufl_vol_percent):
        raise ValueError('可燃云积分采用的可燃限模型或版本已变化，请重新生成当前模型候选。')
    import math
    volume=summary.get('total_flammable_volume_m3')
    if isinstance(volume,bool) or not isinstance(volume,(int,float)) or not math.isfinite(volume) or volume<=0:
        raise ValueError('可燃云体积缺失或不是有限正数，无法进行蒸气云爆炸计算。')
    return document,projection


def find_integral(runs,request):
    for task,r,s in runs.list():
        if r.get('kind') in ('link','cloud') and s['status'] in ('succeeded','partial') and integral_identity(runs.request(task))==integral_identity(request):
            try:read_integral(runs,task,request)
            except (ValueError,OSError,KeyError):continue
            return task
    return None


def validate_request_center(runs,request):
    meta=request.get('metadata',{}).get('equivalent_center')
    source=request['options'] if request['kind'] in ('link','cloud') else request['inputs']
    prefix='explosion_' if request['kind'] in ('link','cloud') else ''
    xyz=[source[prefix+'source_'+axis+'_m'] for axis in ('x','y','z')]
    validate_center(meta,*xyz)
    if meta and meta['mode']=='volume_weighted':
        _,projection=read_integral(runs,meta['integral_task'],request)
        candidate=volume_center(projection)
        if xyz!=[candidate['x_m'],candidate['y_m'],0.]:
            raise ValueError('等效爆炸中心与已采用的体积加权候选不一致，请重新确认。')


def centre_identity(request):
    if request.get('kind') not in ('m4','link') or request.get('model') not in ('vce','steady_vce'):return None
    source=request['options'] if request['kind']=='link' else request['inputs']
    prefix='explosion_' if request['kind']=='link' else ''
    return dict(xyz=[source[prefix+'source_'+a+'_m'] for a in ('x','y','z')],
                choice=request.get('metadata',{}).get('equivalent_center'))


def stale_reason(runs,task):
    """Historical data stays readable. New M5 inputs reject changed centres."""
    request=getattr(runs,'describe',runs.request)(task);identity=centre_identity(request)
    if identity is None:return ''
    meta=request.get('metadata',{});scene=meta.get('scene_id')
    if not scene:return ''
    from .fire_adapter import FireSceneStore
    saved=[body for _,body in FireSceneStore(runs.session()).items() if body['scene_id']==scene]
    if saved:
        latest=max(saved,key=lambda b:b['revision'])
        current=dict(kind='m4',model='vce',inputs=latest['inputs'],metadata=latest['metadata'])
        if centre_identity(current)!=identity:
            return '等效爆炸中心或采用来源已变更；此为旧中心历史结果，须重新计算后再用于当前风险评价。'
    for other,r,state in runs.list():
        if other!=task and r.get('metadata',{}).get('scene_id')==scene and r.get('created_at','')>request['created_at'] and centre_identity(r) not in (None,identity):
            return '已有不同等效爆炸中心的后续任务；当前记录仅供历史查看，请选用新中心有效结果。'
    return ''


def risk_source_notice(runs,tasks):
    notices=[]
    for task in tasks:
        try:reason=stale_reason(runs,task)
        except (ValueError,OSError,KeyError):reason='风险来源记录缺失，无法确认当前有效性。'
        if reason:notices.append(reason)
    return '；'.join(dict.fromkeys(notices))
