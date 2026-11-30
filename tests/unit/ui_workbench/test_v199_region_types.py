"""V199: classification is persisted metadata, never a numerical input."""
import copy
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from matplotlib.colors import to_hex
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGraphicsPolygonItem

from common.region_types import REGION_TYPES, region_color, region_label, present_types
from leak_risk_desktop.m1_population import PopulationTargetManager
from leak_risk_desktop.m6_gis_data import M1SpatialReader
from leak_risk_desktop.population_sync import plan_basis, target_basis
from leak_risk_desktop.project_transfer import export_project, import_project
from leak_risk_desktop.workspace import WorkspaceSession
from modules.module1_basic_data.contracts import canonical, digest
from modules.module1_basic_data.population_targets import PopulationAreaRecord, SensitiveTargetRecord
from modules.module5_risk.object_population import evaluate_plan
from test_population_batch_area import app, ctx, base_ctx, add, generate, click
from test_ui_m1_population_targets import _population, _target, _polygon

EXPECTED = (
    ('residential','住宅区','#F59E0B'),('school','学校','#2563EB'),
    ('hospital','医院','#7C3AED'),('industrial','工厂/生产区','#0F766E'),
    ('office','办公区','#0891B2'),('commercial','商业区','#C026D3'),
    ('elderly_welfare','养老及福利机构','#B45309'),
    ('public_facility','重要公共设施','#16A34A'),('other','其他','#64748B'),
)


@pytest.mark.parametrize('code,label,color', EXPECTED)
def test_fixed_type_catalog(code,label,color):
    assert len(REGION_TYPES)==9
    assert REGION_TYPES[code]==(label,color)
    assert region_label(code)==label and region_color(code)==color


def editor(w):
    w.navigate(5);w.risk_page.tabs.setCurrentIndex(1)
    p=w.risk_page.population_page;p.refresh_context(force=True)
    return p


def choose(combo, code):
    assert not combo.isEditable()
    index=combo.findData(code);assert index>=0
    combo.setCurrentIndex(index)


@pytest.mark.parametrize('code,label,color', EXPECTED)
def test_create_both_objects_through_real_editor(ctx,app,code,label,color):
    w,path,_=ctx;p=editor(w)
    assert p.population_region_type.count()==p.target_region_type.count()==9
    _population(p,name='医院名称不能决定类型',maximum='55')
    assert p.population_region_type.currentData()=='other'
    choose(p.population_region_type,code);assert p.save_population()=='saved'
    population=p.current_population
    assert population.region_type==code and population.maximum_people==55
    assert label == p.population_list.item(0,1).text()
    _target(p,name='学校名称不能决定类型')
    assert p.target_region_type.currentData()=='other'
    choose(p.target_region_type,code);assert p.save_target()=='saved'
    target=p.current_target
    assert target.region_type==code and label == p.target_list.item(0,1).text()
    assert p.save_target()=='no_change' and p.target_list.count()==1
    # Same type has exactly the same colour; category remains shape/style.
    overlays=p.population_map._overlays
    assert len(overlays)==4
    assert overlays[0].pen().color().name()==color.lower()
    assert overlays[2].pen().color().name()==color.lower()
    assert overlays[0].pen().style()==Qt.PenStyle.SolidLine
    assert overlays[2].pen().style()==Qt.PenStyle.DashLine
    assert isinstance(overlays[2],QGraphicsPolygonItem)
    assert overlays[0].brush().color().alphaF()==pytest.approx(.3,abs=.003)
    assert '55人' not in overlays[1].text()
    assert p.population_type_legend.property('regionTypes')==(code,)
    # Choosing and clearing selection changes width, never classification colour.
    p.current_target=None;p.current_population=population;p._update_maps()
    assert p.population_map._overlays[0].pen().widthF()==3.5
    p.current_population=None;p._update_maps()
    assert p.population_map._overlays[0].pen().widthF()==2
    assert p.population_map._overlays[0].pen().color().name()==color.lower()
    w.open_project(str(path));p=editor(w)
    assert [(x.population_id,x.region_type,x.maximum_people) for x in p.populations]==[(population.population_id,code,55)]
    assert [(x.target_id,x.region_type,x.geometry) for x in p.targets]==[(target.target_id,code,target.geometry)]


def test_legacy_checksum_unknown_code_and_package_roundtrip(ctx,app,tmp_path):
    w,path,region=ctx;p=editor(w)
    _population(p);assert p.save_population()=='saved';old=p.current_population
    # Real historical documents lack the field; validation must preserve bytes
    # and checksums rather than silently upgrading the data while reading.
    raw=old.model_dump();raw.pop('region_type');raw['content_sha256']=digest({k:v for k,v in raw.items() if k!='content_sha256'})
    legacy=PopulationAreaRecord.model_validate(raw)
    assert legacy.region_type=='other' and legacy.model_dump()==raw
    assert canonical(legacy)==canonical(raw)
    bad=dict(raw,content_sha256='0'*64)
    with pytest.raises(ValueError,match='校验失败'):PopulationAreaRecord.model_validate(bad)
    _target(p);assert p.save_target()=='saved';t=p.current_target
    rawt=t.model_dump();rawt.pop('region_type');rawt['content_sha256']=digest({k:v for k,v in rawt.items() if k!='content_sha256'})
    assert SensitiveTargetRecord.model_validate(rawt).model_dump()==rawt
    manager=PopulationTargetManager(w.session)
    future=manager.save_population(region_id=region.aggregate_id,region_version=region.version,
        name=old.name,geometry=old.geometry,maximum_people=old.maximum_people,
        population_id=old.population_id,version=old.version,expected_etag=old.etag,region_type='future_type_v300')
    before=Path(w.session.document.m1_database).read_bytes()
    p.refresh_context(force=True);p.population_list.setCurrentRow(0)
    assert p.population_region_type.currentData()=='future_type_v300'
    assert '保留原值' in p.population_region_type.currentText()
    assert region_color(p.populations[0])==REGION_TYPES['other'][1]
    assert Path(w.session.document.m1_database).read_bytes()==before
    p.population_notes.setPlainText('仅补充备注');assert p.save_population()=='saved'
    assert p.current_population.region_type=='future_type_v300'
    p.cancel_population();p.cancel_target()
    package=export_project(path,tmp_path/'types.wsrproject')
    imported=import_project(package,tmp_path/'imported')
    session=WorkspaceSession();session.open(imported)
    read=PopulationTargetManager(session)
    assert read.list_population(region.aggregate_id,region.version)[0].region_type=='future_type_v300'
    assert read.list_targets(region.aggregate_id,region.version)[0].region_type=='other'


def test_type_edit_preserves_grid_allocation_and_target_basis(ctx,app):
    w,path,region=ctx
    obj=add(w,region,'A',(0,100,0,100),55)
    w.navigate(5);r=w.risk_page;generate(r,app);click(r,'全部按区域面积比例分配',app)
    r.inventory.setChecked(True);r.save()
    before=plan_basis(r.population_plan);allocated=evaluate_plan(r.config,r.population_plan)
    grid=r.config;history=copy.deepcopy(r.base_sync_history)
    p=editor(w);p.population_list.setCurrentRow(0);choose(p.population_region_type,'school')
    assert p.save_population()=='saved'
    assert p.current_population.geometry==obj.geometry and p.current_population.maximum_people==55
    r.tabs.setCurrentIndex(2)
    assert r.config==grid and plan_basis(r.population_plan)==before
    assert evaluate_plan(r.config,r.population_plan)==allocated
    assert r.base_sync_history==history
    assert '需要重新计算' not in r.batch_population_note.text()
    # Geometry/population edits still use the existing invalidation rule.
    r.tabs.setCurrentIndex(1);p.population_list.setCurrentRow(0);p.maximum_people.setText('60')
    assert p.save_population()=='saved';r.tabs.setCurrentIndex(2)
    assert not r.population_plan.allocations and '社会风险需要重新计算' in r.batch_population_note.text()
    r.dirty=False


@pytest.mark.parametrize('theme',['light','dark'])
def test_three_maps_share_colors_legend_and_refresh(ctx,app,theme):
    from leak_risk_desktop.visual_theme import apply_application_theme,current_theme
    from leak_risk_desktop.risk_map import RiskMap
    from leak_risk_desktop.m6_framework import OverviewPage
    from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
    w,_,_=ctx;p=editor(w)
    shape=LocalGeometry(shape='circle',points=(LocalPoint(x_m=150,y_m=150),),radius_m=35) if theme=='dark' else _polygon()
    _population(p,geometry=shape,maximum='55');choose(p.population_region_type,'residential');assert p.save_population()=='saved'
    _target(p,geometry=_polygon(600,100,80) if theme=='dark' else None);choose(p.target_region_type,'hospital');assert p.save_target()=='saved'
    w.risk_page.tabs.setCurrentIndex(2);gridmap=w.risk_page.map
    resultmap=RiskMap();resultmap.set_data(gridmap.context,None)
    overview=OverviewPage(w);overview.reload()
    overview.layer_controls['population'].setChecked(True);overview.layer_controls['targets'].setChecked(True)
    previous=current_theme();apply_application_theme(theme)
    try:
        counts=[]
        for _ in range(3):
            for m in (gridmap,resultmap):
                m.draw();patch=next(x for x in m.ax.patches if (x.get_gid() or '').startswith('population:'))
                assert to_hex(patch.get_edgecolor()).upper()==REGION_TYPES['residential'][1]
                assert patch.get_facecolor()[3]==pytest.approx(.3)
                assert set(m.type_legend.property('regionTypes'))=={'residential','hospital'}
                assert len([line for line in m.ax.lines if line.get_marker()=='D'])==1
            overview.redraw()
            patch=next(x for x in overview.ax.patches if (x.get_gid() or '').startswith('population:'))
            assert to_hex(patch.get_edgecolor()).upper()==REGION_TYPES['residential'][1]
            counts.append((len(gridmap.ax.patches),len(resultmap.ax.patches),len(overview.ax.patches)))
        assert len(set(counts))==1
        for m in (gridmap,resultmap):
            m.show_population=False;m.draw()
            assert m.type_legend.property('regionTypes')==('hospital',)
            assert not any((x.get_gid() or '').startswith('population:') for x in m.ax.patches)
        overview.layer_controls['targets'].setChecked(False)
        assert overview.type_legend.property('regionTypes')==('residential',)
        # Default is no map population-count annotations.
        assert not gridmap.show_population_counts
    finally:
        apply_application_theme(previous);resultmap.deleteLater();overview.deleteLater();app.processEvents()


def test_saved_risk_values_and_fn_unchanged_by_classification(app):
    from test_v197_risk_result_display import _fixture,_page
    q,result,context=_fixture();page=_page(q,result,context)
    before=result.model_dump_json();request=q.model_dump_json()
    page.draw_ir();values=dict(page.values);summary=page.summary.text()
    for p in context.populations:p.region_type='school'
    for t in context.targets:t.region_type='hospital'
    for _ in range(3):
        page.draw_ir();page.draw_fn();page.tabs.setCurrentIndex(1);page.tabs.setCurrentIndex(0)
    assert result.model_dump_json()==before and q.model_dump_json()==request
    assert page.values==values and sum(v is None for v in values.values())==1
    # This inherited minimal fixture already carries a historical target-source
    # warning. Classification must not add, remove, or mask that original notice.
    assert page.summary.text()==summary
    page.deleteLater();app.processEvents()


def test_target_type_only_preserves_evaluation_basis(ctx,app):
    from leak_risk_desktop.risk_target_population import sync_targets
    w,_,_=ctx;p=editor(w);_target(p);assert p.save_target()=='saved'
    w.risk_page.tabs.setCurrentIndex(3);r=w.risk_page
    before=[target_basis(t) for t in r.targets];history=len(r.base_sync_history)
    assert len(before)==1
    old=p.current_target
    r.tabs.setCurrentIndex(1);p.target_list.setCurrentRow(0)
    choose(p.target_region_type,'hospital');assert p.save_target()=='saved'
    assert p.current_target.geometry==old.geometry
    assert p.current_target.capacity_people==old.capacity_people
    r.tabs.setCurrentIndex(3)
    assert [target_basis(t) for t in r.targets]==before
    assert len(r.targets)==1 and '目标位置提取及目标评价需要更新' not in r.note.text()
    assert [target_basis(t) for t in sync_targets(r.context,r.targets)]==before
    r.dirty=False
