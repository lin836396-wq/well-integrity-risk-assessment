"""Imported-project workflow exercises real editors, snapshots and DEGADIS."""
import hashlib
import json
from pathlib import Path
import pytest
from PySide6.QtWidgets import QMessageBox
from test_ui_trial import app, ctx, sources
from leak_risk_desktop.project_transfer import export_project, import_project
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.trial_service import TrialRuns
from leak_risk_desktop.scenario_workspace import DEGADIS, STEADY, plain


def test_heavy_optional_fields_are_numeric_and_identity_uses_own_library():
    from leak_risk_desktop.scenario_page import definitions
    from leak_risk_desktop.gas_compatibility import model_components, compare_components
    spec=definitions(DEGADIS)
    assert all(spec[k]['kind']=='number' for k in ('wind_x_m_s','wind_y_m_s','grid_dx_m','source_scenario_version'))
    assert spec['coordinate_system']['kind']=='json'
    raw=[dict(component_id='CH4',mole_fraction=.2),dict(component_id='H2S',mole_fraction=.8)]
    resolved=model_components(DEGADIS,raw)
    assert 'molar_mass_kg_mol' not in raw[0]
    assert compare_components(resolved,resolved).status=='compatible'
    changed=[dict(resolved[0],mole_fraction=.3),dict(resolved[1],mole_fraction=.7)]
    assert compare_components(changed,resolved).status=='mismatch'
    assert model_components(STEADY,raw) is raw


def test_new_from_associated_scene_keeps_rate_and_old_gaussian(ctx):
    from test_v205_composition_recommendation import save_heavy
    w,_,region=ctx;p=w.scenarios;sources._select_sources(p)
    p.editors['release_rate_kg_s'][0].setText('12.5');p.save()
    old=p.doc.scenario.to_json();save_heavy(w,region)
    p.new()
    assert p.active_mode==DEGADIS
    assert float(p.editors['mass_release_rate_kg_s'][0].text())==12.5
    assert p.editors['equivalent_source_radius_m'][0].text()==''
    assert p.editors['source_temperature_k'][0].text()==''
    assert any(item.document.scenario.to_json()==old for _,item,_ in p.api.items() if item)
    p.dirty=False


def test_normalize_every_positive_total_and_zero_unchanged(ctx, monkeypatch):
    w, _, _ = ctx
    g = w.m1_data.gas_page
    g.refresh_context(force=True); g.new_composition()
    g.name_edit.setText('归一化测试'); g.all_stations.setChecked(True)
    monkeypatch.setattr(QMessageBox, 'exec', lambda self: 0)
    for total in (50., 100., 102.):
        for e in g.inputs.values(): e.setText('')
        g.inputs['CO2'].setText(str(total/2)); g.inputs['N2'].setText(str(total/2))
        assert g.normalize_button.isEnabled()
        assert g.normalize(confirm=False)
        assert float(g.inputs['CO2'].text()) == 50.
        assert g.save() == ('saved' if total == 50. else 'no_change')
    for e in g.inputs.values(): e.setText('')
    before = {k:e.text() for k,e in g.inputs.items()}
    assert g.normalize_button.isEnabled()
    assert not g.normalize(confirm=False)
    assert {k:e.text() for k,e in g.inputs.items()} == before
    g._set_saved(); w.scenarios.dirty=False


def test_import_modify_auto_heavy_real_calculation_roundtrip(tmp_path, app, monkeypatch):
    w, path, region, *_ = sources._build_project(tmp_path/'source', app, ambient_temperature_c=25.0)
    p = w.scenarios; sources._select_sources(p); p.save()
    original = p.doc.scenario.to_json()
    p.dirty=False; w.save_project()
    package=tmp_path/'旧项目包.wsrproject'; export_project(path,package)
    original_hash=hashlib.sha256(package.read_bytes()).hexdigest()
    imported=import_project(package,tmp_path/'中文 space 导入副本')
    q=TrialMainWindow()
    monkeypatch.setattr(QMessageBox,'exec',lambda self:0)
    try:
        assert q.open_project(str(imported))
        q.navigate(1)
        g=q.m1_data.gas_page; g.refresh_context(force=True); g.new_composition()
        g.name_edit.setText('合成验收混合气');g.all_stations.setChecked(True)
        for e in g.inputs.values():e.setText('')
        # Reuse the solver's existing supported species, without changing its
        # property library as part of this UI/data-inheritance repair.
        g.inputs['H2S'].setText('80');g.inputs['C1'].setText('20')
        assert g.normalize_button.isEnabled() and g.normalize(confirm=False)
        assert g.save()=='saved'
        q.navigate(2); p=q.scenarios;p.dirty=False;p.new()
        assert p.mode.currentData()==p.active_mode==p.doc.scenario.calculation_mode==DEGADIS, (g._context, g.current, p.region_combo.currentData(), p.station_combo.currentData(),p._selection(),p.composition_hint.text(),p.loading,p.view_state)
        assert '已自动选择' in p.composition_hint.text()
        for key, text in {'mass_release_rate_kg_s':'1.5','equivalent_source_radius_m':'1.2',
                          'source_temperature_k':'30','surface_roughness_length_m':'0.01',
                          'release_duration_s':'60','grid_dx_m':'25','grid_dy_m':'25'}.items():
            e=p.editors[key][0];assert not e.isReadOnly();e.setText(text)
        p.name.setText('导入后重气验收');p.save()
        v=plain(p.doc.scenario.model_parameters.values)
        assert v['source_temperature_k']==303.15
        assert v['wind_speed_at_reference_height_m_s']==2.5
        assert v['wind_reference_height_m']==10
        assert v['stability_class']=='D'
        assert v['wind_y_m_s']==-2.5
        wind=p.editors['wind_speed_at_reference_height_m_s'][0]
        assert p._form_for(wind).labelForField(wind).text()=='继承区域风速（参考高度 10 m）[m/s]'
        p._collect_saved_input()
        check=p.api.validate(p.doc)
        assert check.can_snapshot, check.report
        ref=p.api.persist(p.doc,snapshot=True)
        runs=TrialRuns(imported);task=runs.submit_scenario(ref);request,state=runs.execute(task)
        assert state['status']=='succeeded',state
        field_path=runs.root/task/'degadis_field.json'
        field=json.loads(field_path.read_text(encoding='utf-8'))
        assert field['task_id']==task
        assert any(x is not None for row in field['total_mass_concentration_kg_m3'] for x in row)
        before_hash=hashlib.sha256(field_path.read_bytes()).hexdigest()
        q.navigate(6);q.trial_results.reload();q.trial_results.show_view()
        q.save_project();p.dirty=False
        sources._close(q,app)
        q=TrialMainWindow();assert q.open_project(str(imported))
        assert hashlib.sha256(field_path.read_bytes()).hexdigest()==before_hash
        docs=[item.document for _,item,error in q.scenarios.api.items() if item and not error]
        assert any(d.scenario.to_json()==original for d in docs)
        saved=next(d for d in docs if d.scenario.scenario_name=='导入后重气验收')
        assert plain(saved.scenario.model_parameters.values)==v
        assert hashlib.sha256(package.read_bytes()).hexdigest()==original_hash
    finally:
        q.scenarios.dirty=False;sources._close(q,app)
        w.scenarios.dirty=False;sources._close(w,app)
