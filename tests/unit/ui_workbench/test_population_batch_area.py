import copy
import math
import pytest
from PySide6.QtWidgets import QMessageBox
from test_risk_v14_editor import app,ctx,base_ctx,click,generate
from leak_risk_desktop.m1_population import PopulationTargetManager
from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
from modules.module5_risk.object_population import PopulationObject,PopulationPlan,allocate,evaluate_plan
from modules.module5_risk.population_geometry import PopulationPolygon
from leak_risk_desktop.risk_workspace import load_editor


def add(w,region,name,bounds,total):
    x0,x1,y0,y1=bounds
    return PopulationTargetManager(w.session).save_population(region_id=region.aggregate_id,region_version=region.version,
        name=name,geometry=LocalGeometry(shape='polygon',points=tuple(LocalPoint(x_m=x,y_m=y) for x,y in
        ((x0,y0),(x1,y0),(x1,y1),(x0,y1)))),maximum_people=total)


def test_batch_button_conserves_partial_outside_and_roundtrip(ctx,app):
    w,path,r=ctx
    add(w,r,'全覆盖',(0,100,0,100),100)
    add(w,r,'部分覆盖',(50,150,0,100),100)
    add(w,r,'范围外',(200,250,0,100),30)
    w.navigate(5);p=w.risk_page;generate(p,app)
    click(p,'全部按区域面积比例分配',app)
    rows={a.source.name:a for a in p.population_plan.allocations}
    assert math.fsum(rows['全覆盖'].cells.values())==100
    assert math.fsum(rows['部分覆盖'].cells.values())==50 and rows['部分覆盖'].outside_people==50
    assert rows['范围外'].cells=={} and rows['范围外'].outside_people==30
    assert not p.population_plan.inventory_confirmed and '3/3' in p.batch_population_note.text()
    p.inventory.setChecked(True);assert evaluate_plan(p.config,p.population_plan)[1]['complete']
    state=p.population_plan.model_dump_json();click(p,'全部按区域面积比例分配',app)
    assert p.population_plan.model_dump_json()==state
    click(p,'保存风险设置',app);assert not p.dirty
    saved=copy.deepcopy(load_editor(w.session));w.open_project(str(path));w.navigate(5)
    assert load_editor(w.session)==saved and w.risk_page.population_plan.model_dump_json()==state
    assert w.risk_page.batch_population_note.text()==''


def test_batch_rejects_unapplied_grid_without_changes(ctx,app):
    w,_,r=ctx;add(w,r,'A',(0,100,0,100),10);w.navigate(5);p=w.risk_page;generate(p,app)
    before=p.population_plan.model_dump_json();p.grid_fields['dx'].setText('5')
    click(p,'全部按区域面积比例分配',app)
    assert p.population_plan.model_dump_json()==before and '先生成风险网格' in p.note.text()


def test_batch_manual_cancel_then_replace_and_regrid(ctx,app,monkeypatch):
    w,_,r=ctx;add(w,r,'A',(0,100,0,100),100);w.navigate(5);p=w.risk_page;generate(p,app)
    obj=p.population_plan.objects[0];manual=allocate(p.config,obj,{'cell:0:0':100.},'manual')
    p.population_plan=p.population_plan.model_copy(update={'allocations':(manual,)})
    p.allocation_drafts[obj.object_id]={'cell:0:1':100};p.allocation_draft_contexts[obj.object_id]=p.draft_context(obj)
    old=copy.deepcopy(p.export_editor());monkeypatch.setattr(QMessageBox,'question',lambda *args:QMessageBox.StandardButton.No)
    click(p,'全部按区域面积比例分配',app);assert p.export_editor()==old
    monkeypatch.setattr(QMessageBox,'question',lambda *args:QMessageBox.StandardButton.Yes)
    click(p,'全部按区域面积比例分配',app)
    assert p.population_plan.allocations[0].method=='area' and not p.allocation_drafts
    assert all(n==25 for n in p.population_plan.allocations[0].cells.values())
    p.grid_fields['dx'].setText('25');click(p,'生成风险网格',app);assert not p.batch_population_note.text()
    click(p,'全部按区域面积比例分配',app)
    assert p.population_plan.allocations[0].grid_sha256==p.config.sha256()
    assert len(p.population_plan.allocations[0].cells)==8 and math.fsum(p.population_plan.allocations[0].cells.values())==100


def test_batch_skips_invalid_objects_preserves_their_allocations_and_drafts(ctx,app,monkeypatch):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    good=PopulationObject(object_id='good',name='有边界',source_version='1',total=100,x=50,y=50,
        polygons=(PopulationPolygon(exterior=((0,0),(100,0),(100,100),(0,100))),))
    missing=good.model_copy(update={'object_id':'missing','name':'无边界','polygons':()})
    bad=good.model_copy(update={'object_id':'bad','name':'自交边界','polygons':(PopulationPolygon(exterior=((0,0),(100,100),(0,100),(100,0))),)})
    manual=allocate(p.config,missing,{'cell:0:0':100.},'manual',manual_target=100.)
    objects=(good,missing,bad)
    monkeypatch.setattr('leak_risk_desktop.risk_grid_editor.snapshot_objects',lambda c:objects)
    p.population_plan=PopulationPlan(objects=objects,allocations=(manual,));p.allocation_drafts['missing']={'cell:0:0':99}
    p.allocation_draft_contexts['missing']={'old':'draft'};p.refresh_population_objects()
    click(p,'全部按区域面积比例分配',app)
    assert '1/3' in p.batch_population_note.text() and '无边界' in p.batch_population_note.text() and '自交边界' in p.batch_population_note.text()
    assert next(a for a in p.population_plan.allocations if a.source.object_id=='missing')==manual
    assert p.allocation_drafts['missing']=={'cell:0:0':99}
    assert not any(a.source.object_id=='bad' for a in p.population_plan.allocations)
    assert not p.population_plan.inventory_confirmed


def test_empty_region_reports_reason(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    click(p,'全部按区域面积比例分配',app)
    assert '没有基础人口对象' in p.note.text()


def test_removed_object_is_archived_outside_current_population(ctx,app):
    w,_,r=ctx;add(w,r,'现有对象',(0,100,0,100),100);w.navigate(5);p=w.risk_page;generate(p,app)
    obj=p.population_plan.objects[0];removed=obj.model_copy(update={'object_id':'removed','name':'已移除历史对象'})
    old=allocate(p.config,removed,method='area');p.population_plan=p.population_plan.model_copy(update={'allocations':(old,),'inventory_confirmed':True})
    click(p,'全部按区域面积比例分配',app)
    assert not any(a.source.object_id=='removed' for a in p.population_plan.allocations)
    assert p.base_sync_history[-1]['changes'][0]['previous_allocation']==old.model_dump(mode='json')
    assert next(a for a in p.population_plan.allocations if a.source.object_id==obj.object_id).method=='area'
    audit=evaluate_plan(p.config,p.population_plan)[1]
    assert audit['complete'] and not audit['issues']


def test_all_unsupported_objects_leave_plan_and_drafts_untouched(ctx,app,monkeypatch):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;generate(p,app)
    obj=PopulationObject(object_id='missing',name='无边界',source_version='1',total=10,x=1,y=1)
    monkeypatch.setattr('leak_risk_desktop.risk_grid_editor.snapshot_objects',lambda c:(obj,))
    p.population_plan=PopulationPlan(objects=(obj,));before=p.population_plan.model_dump_json()
    p.dirty=False;click(p,'全部按区域面积比例分配',app)
    assert p.population_plan.model_dump_json()==before and not p.dirty
    assert '未应用' in p.batch_population_note.text() and p.allocate_all_button.isEnabled()
