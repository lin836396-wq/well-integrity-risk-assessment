"""Targeted V142 desktop extension checks; strict frozen contracts unchanged."""
import copy,math
import numpy as np
import pytest
from test_vce_field_map import case,app,settings,_linked
from services.vce_applicability import threshold_reference,partial_consequence,validate_partial
from modules.module4_fire_explosion.tno import load_formal_tno_dataset,rbar_from_dpbar
from modules.module4_fire_explosion.errors import Module4CalculationError
from leak_risk_desktop.trial_service import loads,raw,sha,TrialRuns
from leak_risk_desktop.vce_field import VceFieldStore
from leak_risk_desktop.flammable_projection import load_projection

def test_reference_uses_actual_inverse_all_levels_endpoints_and_missing():
    pressure=101325.;ref=threshold_reference(pressure);data=load_formal_tno_dataset()
    assert not ref['levels'][0]['all_valid'] and ref['minimum'] in ref['candidates']
    for level in ref['levels']:
        for row in level['thresholds']:
            try:r=rbar_from_dpbar(data,level['r0'],row['threshold_kpa']*1000/pressure)
            except Module4CalculationError:assert row['rbar'] is None and row['status']=='unknown'
            else:assert row['rbar']==r and row['status']=='valid'
    for c in data.curves:
        for p in (c.points[0],c.points[-1]):assert math.isfinite(rbar_from_dpbar(data,c.r0,p.dpbar))
    with pytest.raises(ValueError):threshold_reference(None)
    assert threshold_reference(1.)['candidates']==[]

@pytest.mark.parametrize('thresholds,count',[(None,0),({'minor_injury_kpa':.2,'severe_injury_kpa':.5,'fatality_kpa':49.},2)])
def test_partial_saved_points_map_unknown_and_m5_block(case,thresholds,count):
    inputs=copy.deepcopy(case.body['inputs']);inputs['r0']=1
    if thresholds:inputs['overpressure_thresholds']=thresholds
    task=case.runs.submit('m4','vce',inputs,case.body['options'],dict(case.body['metadata'],name='部分结果'))
    _,state=case.runs.execute(task);assert state['status']=='partial',state
    doc=loads((case.runs.root/task/'result.json').read_text(encoding='utf-8'));p=validate_partial(doc['partial_vce'])
    assert sum(t['status']=='valid' for t in p['thresholds'])==count
    assert all(t['radius_m'] is None for t in p['thresholds'] if t['status']=='unknown')
    with pytest.raises(ValueError):case.runs.dataset(task)
    assert not (case.runs.root/task/'dataset.json').exists()
    before={f.name:sha(f.read_bytes()) for f in (case.runs.root/task).iterdir() if f.is_file()}
    field=case.store.generate(task,case.context,settings())
    assert len(field['thresholds_kpa'])==count and np.isnan(field['values_kpa'][5,5])
    np.testing.assert_equal(field['values_kpa'],VceFieldStore(TrialRuns(case.path)).load(task,case.context,settings())['values_kpa'])
    assert before=={f.name:sha(f.read_bytes()) for f in (case.runs.root/task).iterdir() if f.is_file()}

def test_link_partial_retains_exact_integral_projection_and_roundtrip(case,tmp_path):
    m3,complete=_linked(case);r,_=case.runs.read(complete)
    options=dict(r['options'],r0=1);meta=dict(r['metadata'],linked_task_id=m3,name='强度1同来源')
    task=case.runs.submit('link','steady_vce',r['inputs'],options,meta)
    _,state=case.runs.execute(task);assert state['status']=='partial',state
    old=loads((case.runs.root/complete/'result.json').read_text(encoding='utf-8'))
    new=loads((case.runs.root/task/'result.json').read_text(encoding='utf-8'))
    assert old['summary']==new['summary'] and old['cell_details']==new['cell_details']
    projection,_=load_projection(case.runs,task,case.runs.read(task)[0]);assert projection['positive_cells']
    case.store.generate(task,case.context,settings())
    from leak_risk_desktop.project_transfer import export_project,import_project
    bundle=export_project(case.path,tmp_path/'partial.wsrproject')
    restored=import_project(bundle,tmp_path/'导入 partial')
    rr=TrialRuns(restored);assert rr.read(task)[1]['status']=='partial'
    assert loads((rr.root/task/'result.json').read_text(encoding='utf-8'))==new
    assert load_projection(rr,task,rr.read(task)[0])[0]==projection

def test_check_reference_does_not_change_input_or_selected_strength(case):
    page=case.w.fire_page;page.editors['r0'].setText('1')
    before=page.prepare_body()['inputs']
    before_count=len(case.w.session.messages)
    assert page.check_scene();assert '等级参考见消息' in page.note.text()
    references=[m for m in case.w.session.messages if m.code=='伤害阈值计算适用等级参考']
    assert len(references)==1 and '候选等级' in references[0].text
    assert not hasattr(page,'threshold_reference_label')
    assert page.check_scene() and len(case.w.session.messages)==before_count+1
    assert page.editors['r0'].text()=='1' and page.prepare_body()['inputs']==before
    page.editors['r0'].setText('8');assert not page._scene_check_passed
    assert '重新检查' in page.note.text()

def test_release_project_clears_region_and_steady_identity(case):
    page=case.w.fire_page
    page.steady.addItem('old owner source','old-source')
    page.steady.setCurrentIndex(page.steady.count()-1)
    page.reset_linked()
    assert page.region.count()==0 and page.steady.count()==0
    assert page._active_owner is None and not page._scene_check_passed

def test_partial_result_summary_keeps_unknown_radii_and_short_main_detail(case,app):
    inputs=copy.deepcopy(case.body['inputs']);inputs['r0']=1
    task=case.runs.submit('m4','vce',inputs,case.body['options'],dict(case.body['metadata'],name='摘要部分结果'))
    _,state=case.runs.execute(task);assert state['status']=='partial'
    w=case.w;w.show();w.navigate(6);f=w.results_framework;f.tabs.setCurrentIndex(2);f.fire_tabs.setCurrentIndex(2)
    app.processEvents();page=f.vce_page;page.reload(force=True)
    index=page.results.findData(task);assert index>=0;page.results.setCurrentIndex(index);app.processEvents()
    assert all(page.summary_values[key].text()=='无法确定' for key in ('minor','severe','fatal'))
    assert all('不外推' in page.summary_values[key].toolTip() for key in ('minor','severe','fatal'))
    assert '详细来源和模型限制见消息' in page.detail.text() and 'Sachs' not in page.detail.text()
