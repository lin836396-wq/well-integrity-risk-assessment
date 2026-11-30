"""Display labels use frozen scenario types and the persisted completion time."""
from datetime import datetime, timezone, timedelta

TYPES={'toxic_dispersion':'扩散','jet_fire':'喷射火','fireball':'火球','vce':'蒸气云爆炸'}


def risk_result_label(request, state):
    meta=request.get('metadata',{})
    name=meta.get('region_name') or meta.get('name') or '未命名区域'
    if name.startswith('风险筛查 · '):name=name[len('风险筛查 · '):]
    base=request.get('inputs',{}).get('base',{})
    selected=set(base.get('selected_scenario_ids',[]))
    kinds={s.get('consequence_type') for s in base.get('scenarios',[])
           if s.get('scenario_id') in selected}
    types='+'.join(text for code,text in TYPES.items() if code in kinds) or '类型未记录'
    stamp='保存时间未记录'
    if state.get('finished_at'):
        try:
            value=datetime.fromisoformat(state['finished_at'].replace('Z','+00:00'))
            # Task timestamps are written in UTC, including legacy naive values.
            if value.tzinfo is None:value=value.replace(tzinfo=timezone.utc)
            stamp=value.astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d-%H:%M')
        except (ValueError,TypeError):pass
    elif state.get('status') in ('queued','running'):stamp='尚未保存结果'
    return f'{name}-{types}风险.{stamp}'
