"""Ordinary DEGADIS -> saved wind table -> existing H2S/M5 end-to-end gates.

build_case also creates the small, explicitly synthetic delivery acceptance case.
"""
from dataclasses import replace
import hashlib,json,math
from pathlib import Path
import pytest
from PySide6.QtWidgets import QApplication
from PIL import Image
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.trial_workspace import TrialScenarioWorkspace,model_coordinates
from leak_risk_desktop.scenario_workspace import DEGADIS
from leak_risk_desktop.wind_rose_risk import wind_rose_from_weather,run_wind_rose_risk,weather_cases
from leak_risk_desktop.weather_batch import prepare_case,run_batch
from leak_risk_desktop.risk_workspace import save_editor
from modules.module3_dispersion.degadis.project_input import fixed_v01_heavy_diagnostic_input
from modules.module1_basic_data.weather_data import JointWindCondition
from modules.module5_risk.independent_grid import RiskGridConfig
from modules.module5_risk.object_population import PopulationPlan,snapshot_objects,allocate


def build_case(folder):
    app=QApplication.instance() or QApplication([])
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    from leak_risk_desktop.visual_theme import settings
    settings().setValue('projects/import_root',str(folder/'imports'));settings().sync()
    image=folder/'map.png';Image.new('RGB',(1000,500),'#edf2f7').save(image)
    w=TrialMainWindow();w.session.create('重气H₂S风玫瑰四组验证（可控算例）')
    path=folder/'重气H2S风玫瑰验证.json';w.session.save(path);w.reset_context();w.navigate(1)
    p=w.m1_data;p.new_region();p.region_name.setText('重气H₂S可控验证区域')
    p.image_path.setText(str(image));p.east_west.setText('1000');p.north_south.setText('500');p.north_up.setChecked(True)
    p.pending_control=(500.,250.);p.control_x.setText('500');p.control_y.setText('250')
    p.longitude.setText('105');p.latitude.setText('30');p.origin.setCurrentIndex(p.origin.findData('development_synthetic'))
    assert p.save_region()=='saved'
    region=next(iter(p.manager.loaded.values()))
    from leak_risk_desktop.scenario_sources import ScenarioSourceCatalog
    region=ScenarioSourceCatalog(w.session).region(region.aggregate_id,region.version)
    weather=p.weather_page.manager.save(name='四组非静风联合概率（可控验证）',measurement_height_m=8.,
        ambient_temperature_c=36.85,ambient_absolute_pressure_kpa=101.325,
        region_identities=((region.aggregate_id,region.version),),mode='wind_rose',representative_wind=None,
        wind_rose_rows=tuple(JointWindCondition(direction_label=f'{a:g}°',direction_deg=a,
            speed_lower_m_s=s,speed_upper_m_s=s,representative_speed_m_s=s,stability_class=None,
            frequency_percent=pct) for a,s,pct in [(265.,3.,10.),(270.,4.,20.),(275.,4.5,30.),(270.,6.,40.)]),
        station_name=None,station_location=None,statistics_start_date=None,statistics_end_date=None,
        data_source='软件可控验收输入，非实测资料',notes='稳定度全部沿用重气场景C；联合概率一次计入。')
    from leak_risk_desktop.m1_population import PopulationTargetManager
    from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint
    PopulationTargetManager(w.session).save_population(region_id=region.aggregate_id,region_version=region.version,
        name='下风向验证人口40人',geometry=LocalGeometry(shape='rectangle',points=tuple(
            LocalPoint(x_m=x,y_m=y) for x,y in [(300.,240.),(340.,240.),(340.,260.),(300.,260.)])),maximum_people=40)
    manager=TrialScenarioWorkspace(w.session);doc=manager.new(DEGADIS,'含H₂S重气泄漏（可控验证）')
    source=replace(fixed_v01_heavy_diagnostic_input(),diagnostic_only=False,
        case_id=doc.scenario.scenario_id,trace_id='controlled-heavy-wind-rose',
        coordinate_system=model_coordinates(region.coordinate_system),source_x_m=100.,source_y_m=250.,
        mass_release_rate_kg_s=18.,equivalent_source_radius_m=2.5,source_temperature_k=305.,
        wind_speed_at_reference_height_m_s=4.,wind_x_m_s=4.,wind_y_m_s=0.,release_duration_s=900.,
        domain_x_min_m=0.,domain_x_max_m=1000.,domain_y_min_m=0.,domain_y_max_m=500.,
        grid_dx_m=20.,grid_dy_m=20.,evaluation_height_m=0.,
        source_scenario_id=doc.scenario.scenario_id,source_scenario_version=2,
        source_parameter_provenance='软件可控验收输入，不代表实际井站')
    doc=manager.edit(doc,parameters=source.to_dict());manager.persist(doc);ref=manager.persist(doc,snapshot=True)
    metadata=dict(name=doc.scenario.scenario_name,scenario_id=doc.scenario.scenario_id,
        scenario_version=doc.scenario.scenario_version,region_id=region.aggregate_id,region_version=region.version,
        native_reference=ref.model_dump(mode='json'))
    runs=w.trial_runs();task=runs.submit('m3',DEGADIS,source.to_dict(),metadata=metadata)
    _,state=runs.execute(task);assert state['status']=='succeeded',state
    w.navigate(5);page=w.risk_page
    config=RiskGridConfig(grid_id='heavy-h2s-risk-grid',revision=1,project_id=runs.owner,
        region_id=region.aggregate_id,region_version=region.version,crs_definition=json.dumps(region.coordinate_system,ensure_ascii=False),
        xmin=150.,xmax=650.,ymin=230.,ymax=270.,dx=20.,dy=20.,height_m=1.5,confirmed=True)
    objects=snapshot_objects(page.context)
    plan=PopulationPlan(objects=objects,allocations=tuple(allocate(config,obj) for obj in objects),inventory_confirmed=True)
    row=next(r for r in page._rows if r['task']==task)
    row.update(frequency=1e-4,weather_probability=1.,wind_probability=1.,immediate_probability=.2,
        conditional_delayed_probability=.25,exposure_s=1200.,selected=True)
    page.config=config;page.population=[];page.population_plan=plan;page.targets=[]
    for k in ('xmin','xmax','ymin','ymax','dx','dy'):page.grid_fields[k].setText(str(getattr(config,k)))
    data=page.export_editor();key=f'{region.aggregate_id}:{region.version}'
    data['regions'][key]['grid']=config.model_dump(mode='json')
    data['regions'][key]['population_plan']=plan.model_dump(mode='json')
    save_editor(w.session,data);page.dirty=False
    return app,w,path,runs,task,row,wind_rose_from_weather(weather),(config,(),(),page.profile,plan)


def close_case(w):
    w.risk_page.dirty=False;w.scenarios.confirm_leave=lambda:'discard';w.confirm_unsaved=lambda:'discard'
    w.m1_data.region_dirty=False;w.m1_data.well_dirty=False
    QApplication.instance().processEvents();w.close()


def verify_result(runs,outcome,args):
    from modules.module5_risk.v14 import RiskRequestV14,RiskResultV14
    q=RiskRequestV14.model_validate_json((runs.root/outcome['task']/'risk_request.json').read_text(encoding='utf-8'))
    raw=json.loads((runs.root/outcome['task']/'result.json').read_text(encoding='utf-8'))
    result=RiskResultV14.model_validate(raw.get('payload',raw)).result
    assert len(q.base.scenarios)==len(result.scenario_fatalities)==4
    assert all(d.unit=='kg/m³' and d.species_id=='H2S' for d in q.base.datasets)
    assert all(a['effective_exposure_s']==900. for a in q.height_alignment)
    assert all(d.effective_time_s==900 for d in q.toxic_exposures)
    assert [s.annual_frequency for s in q.base.scenarios]==pytest.approx([6e-6,1.2e-5,1.8e-5,2.4e-5])
    assert all(v.risk_a_inv is not None for v in result.individual_risk)
    assert max(v.risk_a_inv for v in result.individual_risk)>0
    by_id={s.result_dataset_id:s for s in q.base.scenarios}
    values={p.point_id:[] for p in q.base.risk_grid.points}
    for d in q.base.datasets:
        annual=by_id[d.result_dataset_id].annual_frequency
        for value in d.values:
            c=value.value*1e6
            probit=-11.5+math.log(c**1.9*15.) if c>0 else None
            pd=.5*math.erfc(-(probit-5.)/math.sqrt(2.)) if probit is not None else 0.
            values[value.point_id].append(annual*pd)
    for point in result.individual_risk:assert point.risk_a_inv==pytest.approx(math.fsum(values[point.point.point_id]),rel=1e-10,abs=1e-15)
    leaves=[(math.ceil(f.expected_fatalities),f.annual_frequency) for f in result.scenario_fatalities]
    assert all(n>0 for n,f in leaves)
    for point in result.fn_curve:
        assert point.exceedance_frequency_a_inv==pytest.approx(math.fsum(f for n,f in leaves if n>=point.n_threshold),abs=1e-15)
    return q,result


def test_actual_heavy_wind_rose_resume_and_saved_risk(tmp_path,monkeypatch):
    monkeypatch.setenv('WELLSTATIONRISK_SETTINGS_DIR',str(tmp_path/'settings'))
    app,w,path,runs,task,row,document,args=build_case(tmp_path/'case')
    try:
        original=runs.request(task);cases=weather_cases(document,'C')
        # Controlled interruption between cases must preserve the first result.
        stop={'value':False}
        def progress(value):
            if value.get('done')==1 and value.get('status')=='succeeded':stop['value']=True
        first=run_batch(runs,task,cases,cancel=lambda:stop['value'],progress=progress,retry_failed=True)
        first_task=first['cases'][cases[0].case_id]['attempts'][0]
        before=hashlib.sha256((runs.root/first_task/'result.json').read_bytes()).hexdigest()
        outcome=run_wind_rose_risk(runs,document,task,row,'toxic_dispersion',args)
        assert outcome['m3_tasks'][0]==first_task
        assert hashlib.sha256((runs.root/first_task/'result.json').read_bytes()).hexdigest()==before
        assert runs.request(task)==original
        for met,case in zip(outcome['m3_tasks'],cases):
            inp=runs.request(met)['inputs'];expected=prepare_case(original,case)
            assert inp==json.loads(json.dumps(expected)) and inp['stability_class']=='C'
            for field in ('components','release_duration_s','mass_release_rate_kg_s','coordinate_system'):
                assert inp[field]==original['inputs'][field]
        assert not any(r.get('kind') in ('m4','link','cloud') for _,r,_ in runs.list())
        q,result=verify_result(runs,outcome,args)
        from services.degadis_risk_sampling import prepare_degadis_h2s
        from modules.module5_risk.contracts import RiskPoint
        grid=q.base.risk_grid.model_copy(update={'points':(RiskPoint(point_id='upwind',global_x_m=50.,global_y_m=250.,evaluation_height_m=1.5),)})
        outside,_=prepare_degadis_h2s(runs,outcome['m3_tasks'][0],grid)
        assert outside.values[0].value == 0 and outside.values[0].value_status=='exact_zero'
        source_point = RiskPoint(point_id='inside-source', global_x_m=100., global_y_m=250., evaluation_height_m=0.)
        inside,_=prepare_degadis_h2s(runs,outcome['m3_tasks'][0],grid.model_copy(update={'points':(source_point,)}))
        assert inside.values[0].value is None and inside.values[0].value_status=='unknown'
        met=outcome['m3_tasks'][0];inp=runs.request(met)['inputs']
        native=json.loads((runs.root/met/'result.json').read_text(encoding='utf-8'))['payload']
        station=next(s for s in native['execution']['parsed_profile']['rows'] if s['distance_m']>100.)
        speed=math.hypot(inp['wind_x_m_s'],inp['wind_y_m_s']);distance=station['distance_m']
        point=RiskPoint(point_id='native-station',global_x_m=inp['source_x_m']+distance*inp['wind_x_m_s']/speed,
            global_y_m=inp['source_y_m']+distance*inp['wind_y_m_s']/speed,evaluation_height_m=0.)
        exact,audit=prepare_degadis_h2s(runs,met,grid.model_copy(update={'points':(point,)}))
        independent_fraction=.8*.034081/(.2*.0160425+.8*.034081)
        assert audit['h2s_mass_fraction']==pytest.approx(independent_fraction)
        assert exact.values[0].value==pytest.approx(station['mass_concentration_kg_m3']*independent_fraction,rel=1e-10)
        with pytest.raises(ValueError,match='坐标基准'):
            prepare_degadis_h2s(runs,met,grid.model_copy(update={'crs_definition':'another-frame'}))
        from leak_risk_desktop.wind_rose_risk_dialog import WindRoseRiskDialog
        w.risk_page.reload();dialog=WindRoseRiskDialog(w.risk_page)
        dialog.source.setCurrentIndex(dialog.source.findData(task));assert dialog.source.currentData()==task
        assert '重气' in dialog.kind.currentText() and not dialog.kind.model().item(1).isEnabled()
        assert dialog.saved_weather.count()==1
        dialog.import_saved();assert len(dialog.document.active_records)==4
        with pytest.raises(ValueError,match='不调用VCE'):run_wind_rose_risk(runs,document,task,row,'vce',args)
        dialog.deleteLater()
    finally:close_case(w)


@pytest.mark.parametrize('angle,speed',[(0.,2.),(90.,3.),(180.,4.),(270.,5.)])
def test_heavy_wind_changes_only_weather_and_lineage(angle,speed):
    from leak_risk_desktop.weather_batch import WeatherCombination
    original=replace(fixed_v01_heavy_diagnostic_input(),diagnostic_only=False,
        coordinate_system={'coordinate_system_id':'test','origin_description':'test','length_unit':'m','x_axis_direction':'east','y_axis_direction':'north'},
        source_scenario_id='saved-scene').to_dict()
    case=WeatherCombination(wind_direction_deg=angle,wind_speed_m_s=speed,wind_speed_bin='test',
        stability_class=original['stability_class'],joint_probability=1.,calm_flag=False,source_id='saved-row')
    actual=prepare_case({'kind':'m3','model':DEGADIS,'inputs':original},case)
    permitted={'wind_x_m_s','wind_y_m_s','wind_speed_at_reference_height_m_s','case_id','trace_id','source_scenario_id'}
    assert all(actual[k]==v for k,v in original.items() if k not in permitted)
    assert actual['wind_x_m_s']==pytest.approx(-speed*math.sin(math.radians(angle)))
    assert actual['wind_y_m_s']==pytest.approx(-speed*math.cos(math.radians(angle)))
