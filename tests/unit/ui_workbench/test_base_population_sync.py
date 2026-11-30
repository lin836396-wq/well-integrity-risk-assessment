import math
from copy import deepcopy
from types import SimpleNamespace
import pytest
from test_population_batch_area import app,ctx,base_ctx,add,generate,click
from leak_risk_desktop.m1_population import PopulationTargetManager
from leak_risk_desktop.population_sync import reconcile_population
from modules.module5_risk.object_population import PopulationPlan,allocate,evaluate_plan
from leak_risk_desktop.risk_workspace import load_editor


def test_deleted_same_name_object_is_archived_and_roundtrip_is_idempotent(ctx,app):
    w,path,region=ctx;manager=PopulationTargetManager(w.session)
    old=add(w,region,'居民区12',(0,100,0,100),6)
    w.navigate(5);p=w.risk_page;generate(p,app);click(p,'全部按区域面积比例分配',app)
    p.inventory.setChecked(True);p.save();frozen=deepcopy(p.population_plan.model_dump(mode='json'))
    manager.delete_population(old.population_id,old.version)
    new=add(w,region,'居民区12',(0,50,0,50),6)
    p.reload()
    assert [o.object_id for o in p.population_plan.objects]==[new.population_id]
    assert not p.population_plan.allocations and not p.population_plan.inventory_confirmed
    history=p.base_sync_history
    assert history[-1]['changes'][0]['previous_allocation']['source']['object_id']==old.population_id
    click(p,'全部按区域面积比例分配',app);p.inventory.setChecked(True);p.save()
    assert evaluate_plan(p.config,p.population_plan)[1]['complete']
    assert math.fsum(p.population_plan.allocations[0].cells.values())==6
    p.reload();assert p.base_sync_history==history
    assert load_editor(w.session)['regions'][p.key]['base_sync_history']==history
    assert frozen['allocations'][0]['source']['object_id']==old.population_id
    p.dirty=False


@pytest.mark.parametrize('method',['area','manual'])
def test_changed_count_updates_area_but_requires_new_manual_allocation(ctx,app,method):
    w,_,region=ctx;old=add(w,region,'居民区',(0,100,0,100),100)
    w.navigate(5);p=w.risk_page;generate(p,app);obj=p.population_plan.objects[0]
    a=allocate(p.config,obj,{'cell:0:0':100} if method=='manual' else None,method)
    p.population_plan=PopulationPlan(objects=(obj,),allocations=(a,),inventory_confirmed=True)
    PopulationTargetManager(w.session).save_population(region_id=region.aggregate_id,region_version=region.version,
        name=old.name,geometry=old.geometry,maximum_people=160,population_id=old.population_id,
        version=old.version,expected_etag=old.etag)
    p.reload();assert p.population_plan.objects[0].total==160
    assert not p.population_plan.allocations
    assert not evaluate_plan(p.config,p.population_plan)[1]['complete']
    assert a.source.total==100
    p.dirty=False


def test_base_dependency_guards_and_custom_source(monkeypatch):
    import leak_risk_desktop.base_data_freshness as module
    station=SimpleNamespace(station_id='well',x_m=1.,y_m=2.)
    region=SimpleNamespace(aggregate_id='region',version=1,stations=[station],coordinate_system={})
    weather=SimpleNamespace(weather_id='weather',version=2)
    class Catalog:
        def __init__(self,session):pass
        def regions(self):return [region]
        def current_weather(self,r):return SimpleNamespace(record=weather)
    monkeypatch.setattr(module,'ScenarioSourceCatalog',Catalog)
    session=SimpleNamespace(document=SimpleNamespace(workspace_id='project'))
    request=dict(workspace_id='project',inputs=dict(source_x_m=1.,source_y_m=2.),metadata=dict(source_records=[
        dict(source_type='m1_region_selection',record_id='region',version='1',station_id='well'),
        dict(source_type='m1_weather_record',record_id='weather',version='1')]))
    assert '气象' in module.stale_base_reason(session,request)
    request['metadata']['source_records'][1]['version']='2'
    assert module.stale_base_reason(session,request)==''
    station.x_m=3.
    assert module.stale_base_reason(session,request)==''  # Legacy absence does not prove inheritance.
    request['metadata']['source_records'][0]['scene_local_leak_position']=False
    assert '井站位置' in module.stale_base_reason(session,request)
    request['metadata']['source_records'][0]['scene_local_leak_position']=True
    assert module.stale_base_reason(session,request)==''
    region.version=2;assert '区域版本' in module.stale_base_reason(session,request)
    request['workspace_id']='another';assert '不属于' in module.stale_base_reason(session,request)


def test_population_result_notice_uses_region_aggregate_identity(ctx,app):
    from leak_risk_desktop.latest_results import risk_input_notice
    w,_,region=ctx;obj=add(w,region,'居民区',(0,100,0,100),6)
    w.navigate(5);p=w.risk_page;generate(p,app);click(p,'全部按区域面积比例分配',app)
    p.inventory.setChecked(True);p.save()
    q=SimpleNamespace(independent_grid=p.config,population_plan=p.population_plan,targets=tuple(p.targets),
        source_tasks=(),base=SimpleNamespace(scenarios=()),toxic_exposures=(),thermal_exposures=())
    assert risk_input_notice(q,p)==''
    PopulationTargetManager(w.session).save_population(region_id=region.aggregate_id,region_version=region.version,
        name=obj.name,geometry=obj.geometry,maximum_people=9,population_id=obj.population_id,
        version=obj.version,expected_etag=obj.etag)
    assert '输入已更新' in risk_input_notice(q,p)
    p.dirty=False
