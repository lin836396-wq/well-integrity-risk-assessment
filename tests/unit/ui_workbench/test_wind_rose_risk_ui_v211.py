"""End-to-end small wind-rose risk path using the real M3 and M5 services."""
import csv,json
import pytest
from test_fire_linked_controls import app,ctx,prepare_linked
from test_risk_v14_editor import generate
from modules.module5_risk.independent_grid import PopulationAtom
from leak_risk_desktop.wind_rose_risk import parse_wind_rose,run_wind_rose_risk


def test_saved_chongqing_rose_scene_snapshot_and_risk_entry(ctx,app):
    from pathlib import Path
    from test_ui_m2_scene_sources import _select_sources
    from test_ui_m2_engineering_scenario import set_parameters
    from test_ui_p1_scenarios import parameters
    from modules.module2_scenario.scenario import STEADY
    from leak_risk_desktop.scenario_workspace import APP
    from leak_risk_desktop.wind_rose_risk import wind_rose_from_weather
    from leak_risk_desktop.wind_rose_risk_dialog import WindRoseRiskDialog
    table=Path(__file__).resolve().parents[4]/'案例测试/重庆风玫瑰_测试示例_近似联合概率.xlsx'
    if not table.exists():pytest.skip('local acceptance workbook unavailable')
    window,_,_=ctx
    source=prepare_linked(window.fire_page,window)
    weather=window.m1_data.weather_page
    weather.refresh_context(force=True);weather.new_weather()
    weather.name_edit.setText('重庆48组流程验证')
    weather.height_edit.setText('25');weather.temperature_edit.setText('37');weather.pressure_edit.setText('98')
    weather.region_list.item(0).setSelected(True)
    assert weather.import_file(table)
    assert weather.table.rowCount()==48 and '联合概率合计：1' in weather.frequency_label.text()
    assert weather.save()=='saved'
    record=weather.manager.get(weather.current.weather_id,weather.current.version)
    actual=wind_rose_from_weather(record);direct=parse_wind_rose(table)
    assert actual.probability_total==pytest.approx(1)
    assert [(r.wind_direction_deg,r.representative_speed_m_s,r.joint_probability) for r in actual.records]==pytest.approx(
        [(r.wind_direction_deg,r.representative_speed_m_s,r.joint_probability) for r in direct.records])
    window.navigate(2);page=window.scenarios;page.confirm_leave=lambda:'discard';page.new();page.name.setText('重庆选定单组稳态高斯')
    set_parameters(page,parameters(STEADY))
    _select_sources(page,weather_name=record.name,condition=0)
    page._set_parameter('stability_class','D');page._set_parameter('surface_category','open_country')
    kept={k:page._editor_model_value(k,*page.editors[k]) for k in (
        'stability_class','ambient_temperature_k','ambient_pressure_pa','wind_reference_height_m')}
    page.wind_condition_combo.setCurrentIndex(11)
    selected=record.wind_rose_rows[10]
    page.collect();page.save();scenario_id=page.doc.scenario.scenario_id
    page.sync_current_base_inputs();page._set_parameter('surface_category','open_country');page.collect()
    snapshot,_=APP.create_snapshot(page.doc.scenario)
    import math
    assert snapshot.wind_x_m_s==pytest.approx(-selected.representative_speed_m_s*math.sin(math.radians(selected.direction_deg)))
    assert snapshot.wind_y_m_s==pytest.approx(-selected.representative_speed_m_s*math.cos(math.radians(selected.direction_deg)))
    for key,value in kept.items():assert getattr(snapshot,key)==value
    saved=page.doc.scenario.model_parameters.values
    # A new M1 revision must not mutate an already saved scene's wind snapshot.
    weather.temperature_edit.setText('38');weather.table.item(10,2).setText('75')
    assert weather.save()=='saved'
    page.reload_history();page.history.setCurrentRow(0);page.open_selected()
    assert page.doc.scenario.scenario_id==scenario_id
    page.sync_current_base_inputs();page.collect()
    assert page.doc.scenario.model_parameters.values['wind_y_m_s']==saved['wind_y_m_s']
    assert page.weather_combo.currentData().version==record.version
    window.navigate(5);risk=window.risk_page;generate(risk,app)
    row=next(r for r in risk._rows if r['task']==source)
    row.update(frequency=1e-5,weather_probability=.123,wind_probability=.456,
        immediate_probability=.2,delayed_probability=.3,conditional_delayed_probability=.3,exposure_s=600)
    try:
        dialog=WindRoseRiskDialog(risk)
        index=next(i for i in range(dialog.saved_weather.count()) if dialog.saved_weather.itemData(i)[0]==record.weather_id)
        dialog.saved_weather.setCurrentIndex(index);dialog.import_saved()
        assert dialog.table.rowCount()==48 and dialog.document.probability_total==pytest.approx(1)
        assert len(dialog.document.active_records)==48
        payload=risk.wind_rose_risk_inputs(source,'toxic_dispersion')
        assert payload['row']['task']==source and payload['risk_arguments'][0] is not None
        assert dialog.start.isEnabled()
        dialog.deleteLater()
    finally:risk.dirty=False


@pytest.mark.parametrize('kind',['toxic_dispersion','vce'])
def test_real_m3_leaves_and_m5_ir_social_aggregation(ctx,app,tmp_path,kind,monkeypatch):
    window,_,_=ctx
    source=prepare_linked(window.fire_page,window)
    template=None
    if kind=='vce':
        fire=window.fire_page
        fire.editors['source_x_m'].setText('10');fire.editors['source_y_m'].setText('0')
        fire.add_point();fire.points.item(0,2).setText('75');fire.points.item(0,3).setText('5')
        runs,request=fire.prepare_legacy_link()
        template=runs.submit('link','steady_vce',request['inputs'],request['options'],request['metadata'])
        runs.execute(template)
        assert runs.read(template)[1]['status']=='succeeded'
    window.navigate(5);page=window.risk_page;generate(page,app)
    try:
        page.grid_fields['ymax'].setText('20');page.grid_fields['dy'].setText('10');page.generate()
        row=next(item for item in page._rows if item['task']==source)
        row.update(frequency=1e-5,weather_probability=.123,wind_probability=.456,delayed_probability=.3,
            immediate_probability=.2,conditional_delayed_probability=.3,exposure_s=600)
        page.population=[PopulationAtom(atom_id='windrose-pop',source_id='fixture',region_id=page.context.region_id,
            region_version=page.context.version,xmin=0,xmax=100,ymin=0,ymax=20,people=8,basis='自动测试固定人口')]
        table=tmp_path/'windrose.csv'
        with table.open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.writer(stream);writer.writerow(['风向','代表风速','联合概率']);writer.writerows([[270,3,.4],[270,4,.6]])
        from leak_risk_desktop.wind_rose_risk_dialog import WindRoseRiskDialog
        monkeypatch.setattr('leak_risk_desktop.wind_rose_risk_dialog.QFileDialog.getOpenFileName',lambda *args:(str(table),''))
        dialog=WindRoseRiskDialog(page);dialog.import_table()
        document=dialog.document;runs=window.trial_runs()
        assert dialog.table.rowCount()==2 and '合计 1' in dialog.summary.text()
        original=runs.request(source)
        outcome=run_wind_rose_risk(runs,document,source,row,kind,
            (page.config,tuple(page.population),tuple(page.targets),page.profile,None),vce_template_task=template)
        assert runs.request(source)==original
        assert outcome['active_weather_count']==2 and outcome['probability_total']==1
        requests=[runs.request(task) for task in outcome['m3_tasks']]
        assert [(round(r['inputs']['wind_x_m_s'],12),round(r['inputs']['wind_y_m_s'],12)) for r in requests]==[(3.,0.),(4.,0.)]
        assert all(r['inputs']['stability_class']==runs.request(source)['inputs']['stability_class'] for r in requests)
        risk_request=json.loads((runs.root/outcome['task']/'risk_request.json').read_text(encoding='utf-8'))
        annual=[s['annual_frequency'] for s in risk_request['base']['scenarios']]
        branch=.8*(.7 if kind=='toxic_dispersion' else .3)
        assert annual==pytest.approx([1e-5*.4*branch,1e-5*.6*branch])
        result=json.loads((runs.root/outcome['task']/'result.json').read_text(encoding='utf-8'))
        result=result.get('payload',result).get('result',result.get('payload',result))
        assert result['individual_risk'] and result['fn_curve'] and len(result['scenario_fatalities'])==2
        assert runs.request(outcome['task'])['metadata']['active_weather_count']==2
        assert max(p['risk_a_inv'] for p in result['individual_risk'])>0
        for point in result['individual_risk']:
            terms=[c for c in result['contributions'] if c['risk_point_id']==point['point']['point_id']]
            assert point['risk_a_inv']==pytest.approx(sum(c['annual_frequency']*c['death_probability'] for c in terms))
        for leaf in result['scenario_fatalities']:
            assert leaf['population_in_scope']==8
            assert leaf['expected_fatalities']==pytest.approx(sum(p['population_count']*p['mean_death_probability'] for p in leaf['population_contributions']))
        for point in result['fn_curve']:
            expected=sum(s['annual_frequency'] for s in result['scenario_fatalities'] if s['fn_integer_fatalities']>=point['n_threshold'])
            assert point['exceedance_frequency_a_inv']==pytest.approx(expected)
        dialog.on_success(outcome);app.processEvents()
        display=window.results_framework.risk_results_page
        display.map.draw();display.map.canvas.draw();display.canvas.draw()
        assert display.result is not None and display.fig.axes[0].lines
        assert '气象组合 2 条' in display.status_summary.text()
        assert display.records.currentData()==outcome['task']
        dialog.deleteLater()
    finally:page.dirty=False

@pytest.mark.parametrize('change', ['project', 'region', 'missing_source', 'bad_table'])
def test_wind_rose_dialog_drops_weather_from_previous_context(tmp_path, monkeypatch, change):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QWidget, QFileDialog
    from leak_risk_desktop.wind_rose_risk_dialog import WindRoseRiskDialog
    from leak_risk_desktop.m1_weather import WeatherManager

    app = QApplication.instance() or QApplication([])
    page = QWidget()
    session = SimpleNamespace(path=tmp_path/'A.json', document=SimpleNamespace(workspace_id='p'))
    metadata = {'region_id': 'A', 'region_version': 1}
    request = {'model': 'gaussian_briggs_v1.1', 'inputs': {'stability_class': 'D'}, 'metadata': metadata}
    page.host = SimpleNamespace(session=session, trial_runs=lambda: SimpleNamespace(request=lambda task: request))
    page._rows = [{'task':'a', 'kind':'toxic_dispersion', 'state':'succeeded', 'name':'测试场景'}]
    monkeypatch.setattr(WeatherManager, 'list', lambda self: [])
    dialog = WindRoseRiskDialog(page)
    table = tmp_path/'rose.csv'
    table.write_text('wind_direction_deg,representative_speed_m_s,joint_probability\n270,4,1\n', encoding='utf-8')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(table), ''))
    dialog.import_table()
    assert dialog.document is not None
    dialog.reload_sources()
    assert dialog.table.rowCount() == 1
    if change == 'project':
        session.path = tmp_path/'B.json'
    elif change == 'region':
        metadata['region_version'] = 2
    elif change == 'missing_source':
        page._rows = []
    else:
        table.write_text('invalid', encoding='utf-8')
        dialog.import_table()
    dialog.reload_sources()
    assert dialog.document is None and dialog.table.rowCount() == 0
    assert not dialog.start.isEnabled()
    dialog.deleteLater()
    app.processEvents()
