"""Relocation preserves one editor, stable records and explicit allocation refresh."""
import copy
from test_population_batch_area import app,ctx,base_ctx,add,generate,click
from leak_risk_desktop.m1_population import PopulationTargetManager
from leak_risk_desktop.population_sync import plan_basis


def test_single_editor_tabs_refresh_and_roundtrip(ctx,app):
    w,path,region=ctx
    obj=add(w,region,'居民区',(0,100,0,100),100)
    w.navigate(5);p=w.risk_page
    assert [p.tabs.tabText(i) for i in range(4)]==['1 事故场景与频率','2 人口与敏感目标','3 风险网格与人口','4 防护目标']
    assert w.m1_data.tabs.indexOf(p.population_page)==-1
    assert p.population_page is w.m1_data.population_page
    p.tabs.setCurrentIndex(1)
    assert p.population_page.populations[0].population_id==obj.population_id
    generate(p,app);click(p,'全部按区域面积比例分配',app)
    frozen=copy.deepcopy(p.population_plan)
    manager=PopulationTargetManager(w.session)
    manager.save_population(region_id=region.aggregate_id,region_version=region.version,
        name=obj.name,geometry=obj.geometry,maximum_people=160,population_id=obj.population_id,
        version=obj.version,expected_etag=obj.etag)
    p.tabs.setCurrentIndex(1);p.tabs.setCurrentIndex(2)
    assert p.population_plan.objects[0].total==160
    assert not p.population_plan.allocations
    assert '社会风险需要重新计算' in p.batch_population_note.text()
    assert frozen.objects[0].total==100
    click(p,'全部按区域面积比例分配',app)
    p.tabs.setCurrentIndex(3);p.save()
    before=path.read_bytes();w.open_project(str(path));w.navigate(5)
    assert path.read_bytes()==before
    assert p.tabs.currentIndex()==3
    assert p.population_plan.objects[0].object_id==obj.population_id
    p.dirty=False


def test_name_only_keeps_allocation_and_switches_do_not_duplicate(ctx,app):
    w,_,region=ctx;obj=add(w,region,'A',(0,100,0,100),80)
    w.navigate(5);p=w.risk_page;generate(p,app);click(p,'全部按区域面积比例分配',app)
    before=plan_basis(p.population_plan)
    PopulationTargetManager(w.session).save_population(region_id=region.aggregate_id,region_version=region.version,
        name='改名',geometry=obj.geometry,maximum_people=80,population_id=obj.population_id,
        version=obj.version,expected_etag=obj.etag)
    for _ in range(8):
        p.tabs.setCurrentIndex(1);p.tabs.setCurrentIndex(2)
    assert plan_basis(p.population_plan)==before
    assert len(p.population_plan.objects)==len(p.population_plan.allocations)==1
    assert p.population_plan.objects[0].name=='改名'
    p.dirty=False
