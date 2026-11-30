"""Source identity/version tests; no upstream solve and no display-name dedup."""
from types import SimpleNamespace as NS
import json
import pytest
from leak_risk_desktop import vce_source as source


def record(task,version=6,created='2026-10-25T10:00:00+08:00',**kw):
    request=dict(kind='m3',model='gaussian_briggs_v1.1',created_at=created,
        inputs=dict(scenario_id=kw.get('sid','S'),scenario_version=version,snapshot_id='snap-'+task),
        metadata=dict(name='同名场景',source_records=[dict(source_type='m1_region_selection',
            record_id=kw.get('region','R'),version='1',station_id=kw.get('station','W'))]))
    return task,request,dict(status=kw.get('status','succeeded'),message='test')


@pytest.fixture
def ctx(tmp_path,monkeypatch):
    registry=[NS(scenario_id='S',current_version=6,scenario_name='同名场景',issue='')]
    monkeypatch.setattr(source,'ScenarioWorkspace',lambda _:NS(current_calculation_inputs=lambda:registry))
    rows=[record('old',1),record('current',created='2026-10-25T11:00:00+08:00')]
    runs=NS(root=tmp_path,list=lambda:rows,request=lambda task:next(r for t,r,s in rows if t==task),
            read=lambda task:next((r,s) for t,r,s in rows if t==task))
    return registry,rows,runs,NS(aggregate_id='R',version=1),NS(station_id='W')


def test_old_task_rebound_to_current_scenario_not_name_or_mtime(ctx):
    _,rows,runs,region,well=ctx
    rows.reverse()
    result=source.current_sources(None,runs,region,well)
    assert len(result)==1 and result[0]['task']=='current' and not result[0]['issue']


def test_saved_new_version_does_not_fall_back(ctx):
    registry,_,runs,region,well=ctx;registry[0].current_version=7
    assert '不同的场景版本' in source.current_sources(None,runs,region,well)[0]['issue']


@pytest.mark.parametrize('status',['failed','unavailable','cancelled','running'])
def test_latest_successful_same_version_remains_usable_after_bad_attempt(ctx,status):
    _,rows,runs,region,well=ctx
    rows.append(record('latest',created='2026-10-25T12:00:00+08:00',status=status))
    selected=source.current_sources(None,runs,region,well)[0]
    assert selected['task']=='current' and not selected['issue']


def test_same_name_distinct_scenes_and_station_filter(ctx):
    registry,rows,runs,region,well=ctx
    registry.append(NS(scenario_id='S2',current_version=6,scenario_name='同名场景',issue=''))
    rows.extend([record('other',sid='S2'),record('wrong-station',sid='S2',station='W2',created='2026-10-25T13:00:00+08:00')])
    assert {x['task'] for x in source.current_sources(None,runs,region,well)}=={'current','other'}


def test_actual_submission_rejects_old_reference(ctx):
    _,_,runs,region,well=ctx
    with pytest.raises(ValueError,match='来源已更新'):source.resolve_source(None,runs,region,well,'old')


def test_payload_identity_and_unit_field_are_required(ctx,tmp_path):
    _,_,runs,region,_=ctx
    folder=tmp_path/'current';folder.mkdir()
    data=dict(snapshot_id='wrong',scenario_id='S',mixture_concentration_kg_m3=[])
    path=folder/'result.json';path.write_text(json.dumps(dict(payload=data)))
    with pytest.raises(ValueError,match='快照不一致'):source.resolve_source(None,runs,region,None,'current')
    data['snapshot_id']='snap-current';del data['mixture_concentration_kg_m3']
    path.write_text(json.dumps(dict(payload=data)))
    with pytest.raises(ValueError,match='混合物质量浓度'):source.resolve_source(None,runs,region,None,'current')
