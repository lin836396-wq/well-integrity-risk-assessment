import csv,math
from types import SimpleNamespace
import pytest

from leak_risk_desktop.wind_rose_risk import (parse_wind_rose,weather_cases,
    run_wind_rose_risk,vce_for_weather_case,WindRoseImport,WindRoseRecord)


def write_csv(path,headers,rows):
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(headers);writer.writerows(rows)


@pytest.mark.parametrize('status,reuse',[('succeeded',True),('failed',False),('unavailable',False)])
def test_vce_resume_requires_identical_verified_success(status,reuse):
    from leak_risk_desktop.wind_rose_risk import _execute
    from leak_risk_desktop.trial_service import raw,sha
    body=dict(kind='link',model='steady_vce',inputs={'snapshot':1},options={},metadata={})
    submitted=[]
    runs=SimpleNamespace(list=lambda:[('old',{'content_sha256':sha(raw(body))},{'status':status})],
        submit=lambda *a:(submitted.append(a) or 'new'),
        execute=lambda *a,**k:({}, {'status':'succeeded'}))
    assert _execute(runs,**body,cancel=lambda:False,progress=lambda v:None)==('old' if reuse else 'new')
    assert bool(submitted)!=reuse


def test_import_alias_compass_zero_probability_and_fixed_stability(tmp_path):
    path=tmp_path/'风玫瑰 联合概率.csv'
    write_csv(path,['来风方向','风速档','代表风速','全年联合概率'],[
        ['北风','0～2',1.5,.25],['E','2～4',3,.75],['南风','4～6',5,0]])
    document=parse_wind_rose(path)
    assert [r.wind_direction_deg for r in document.records]==[0,90,180]
    assert document.probability_total==1 and len(document.active_records)==2
    cases=weather_cases(document,'E')
    assert all(c.stability_class=='E' for c in cases)
    assert [(c.wind_speed_m_s,c.joint_probability) for c in cases]==[(1.5,.25),(3.,.75)]


def test_percent_header_and_no_silent_normalisation(tmp_path):
    good=tmp_path/'percent.csv';write_csv(good,['风向角度','风速','联合概率(%)'],[[0,2,40],[180,3,60]])
    assert parse_wind_rose(good).probability_total==1
    bad=tmp_path/'bad.csv';write_csv(bad,['风向','代表风速','联合概率'],[[0,2,.2],[180,3,.3]])
    with pytest.raises(ValueError,match='不会自动归一化'):parse_wind_rose(bad)
    duplicate=tmp_path/'duplicate.csv';write_csv(duplicate,['风向','代表风速','联合概率'],[[0,2,.5],[0,2,.5]])
    with pytest.raises(ValueError,match='重复'):parse_wind_rose(duplicate)


def test_missing_columns_bad_probability_and_calm_rejected(tmp_path):
    missing=tmp_path/'missing.csv';write_csv(missing,['风向','代表风速'],[[0,2]])
    with pytest.raises(ValueError,match='联合概率'):parse_wind_rose(missing)
    calm=tmp_path/'calm.csv';write_csv(calm,['风向','代表风速','联合概率'],[[0,0,1]])
    with pytest.raises(ValueError,match='必须大于0'):parse_wind_rose(calm)


@pytest.mark.parametrize('weather_count',[2,48])
def test_orchestrator_passes_joint_probability_once(monkeypatch,tmp_path,weather_count):
    records=(
        WindRoseRecord(wind_direction_deg=0,representative_speed_m_s=2,joint_probability=.4,source_id='row-1'),
        WindRoseRecord(wind_direction_deg=90,representative_speed_m_s=3,joint_probability=.6,source_id='row-2'))
    if weather_count==48:
        records=tuple(WindRoseRecord(wind_direction_deg=i*22.5,representative_speed_m_s=speed,
            joint_probability=1/48,source_id=f'row-{i}-{speed}') for i in range(16) for speed in (1.5,4.,8.5))
    document=WindRoseImport(source_name='fixture.csv',source_sha256='1'*64,records=records)
    base_task='0'*32;leaf_tasks=tuple(f'{i+1:032x}' for i in range(weather_count));captured={}
    base=dict(kind='m3',model='gaussian_briggs_v1.1',inputs={'stability_class':'D'},metadata={})
    class Runs:
        owner='P';root=tmp_path
        def request(self,task):return base if task==base_task else {'metadata':{}}
        def submit(self,kind,model,inputs,options=None,metadata=None):
            captured['metadata']=metadata;captured['inputs']=inputs;return 'f'*32
        def execute(self,task,**kwargs):return {},{'status':'succeeded'}
    cases=weather_cases(document,'D')
    monkeypatch.setattr('leak_risk_desktop.wind_rose_risk.run_batch',lambda *a,**k:{'batch_id':'batch','cases':{
        c.case_id:{'status':'succeeded','attempts':[task]} for c,task in zip(cases,leaf_tasks)}})
    class Request:
        def model_dump(self,mode=None):return {'verified':True}
    def build_request(runs,config,rows,*args,**kwargs):
        captured['rows']=rows;return Request()
    monkeypatch.setattr('leak_risk_desktop.risk_workspace.build_request',build_request)
    monkeypatch.setattr('modules.module5_risk.v14.validate_risk_inputs_v14',lambda q:[])
    row=dict(frequency=1e-5,weather_probability=.123,wind_probability=.456,
        immediate_probability=.2,conditional_delayed_probability=.3,exposure_s=600)
    result=run_wind_rose_risk(Runs(),document,base_task,row,'toxic_dispersion',
        (SimpleNamespace(region_id='R',region_version=1),(),(),None,None))
    assert result['active_weather_count']==weather_count
    assert [r['weather_probability'] for r in captured['rows']]==[r.joint_probability for r in records]
    assert [r['wind_probability'] for r in captured['rows']]==[1.]*weather_count
    assert [r['task'] for r in captured['rows']]==list(leaf_tasks)
    assert captured['metadata']['probability_total']==pytest.approx(1)


def test_reference_ir_and_fn_arithmetic():
    # Independent hand-check of the stated aggregation contract.
    annual_frequency=1e-5;branch=.8*.7
    records=((.4,.25,1),(.6,.5,3)) # joint probability, death probability, Ni
    ir=sum(annual_frequency*p*branch*pd for p,pd,_ in records)
    assert ir==pytest.approx(1e-5*branch*(.4*.25+.6*.5))
    leaves=[(n,annual_frequency*p*branch) for p,_,n in records]
    assert sum(f for n,f in leaves if n>=1)==pytest.approx(annual_frequency*branch)
    assert sum(f for n,f in leaves if n>=2)==pytest.approx(annual_frequency*.6*branch)
    assert sum(f for n,f in leaves if n>=4)==0


def test_document_192_contributions_and_fn_table():
    # Attachment section 5.3, explicit death probabilities, W / WSW / WNW.
    from modules.module5_risk.scenario_frequency import evaluate
    weather=(.1153,.0664,.4067,.3370,.0510,.0236)
    directions=(.052,.069,.119,.115,.102,.063,.050,.040,.040,.051,.068,.052,.045,.041,.047,.046)
    deaths=((.18,.126,.063,.0441,.063,.0441),(.8,.56,.28,.196,.28,.196),
            (.48,.336,.168,.1176,.168,.1176),(.12,.084,.042,.0294,.042,.0294),
            (.6,.42,.21,.147,.21,.147),(.95,.665,.3325,.23275,.3325,.23275))
    leaves=[]
    for pm, probabilities in zip(weather,deaths):
        for direction,pw in enumerate(directions):
            offset={12:0,11:2,13:4}.get(direction)
            for branch,kind in enumerate(('vce','toxic_dispersion')):
                row=dict(frequency=1e-4,weather_probability=pm*pw,wind_probability=1.,
                         immediate_probability=.2,delayed_probability=.5,conditional_delayed_probability=.5)
                annual=evaluate(row,kind)[2]
                pd=0 if offset is None else probabilities[offset+branch]
                fatalities=sum(people*weight*pd for people,weight in ((8,1.),(25,.6),(60,.3)))
                leaves.append((annual,pd,fatalities))
    assert len(leaves)==192
    assert sum(f*pd for f,pd,n in leaves)==pytest.approx(1.9119e-6,rel=1e-4)
    active=[(f,n) for f,pd,n in leaves if n>0]
    assert len(active)==36
    expected=(1.1040e-5,4.9489e-6,2.3066e-6,1.2397e-6,4.1590e-7,2.0453e-7,1.6205e-7,4.2480e-8,0.)
    # Attachment uses continuous expected deaths. Production retains M5's ceil rule.
    actual=[sum(f for f,n in active if n>=threshold) for threshold in range(0,41,5)]
    assert actual==pytest.approx(expected,rel=4e-4,abs=1e-12)


def test_project_template_headers(tmp_path):
    path=tmp_path/'template.csv'
    write_csv(path,['风向（来向）','代号','来向角度（°）','计算风速（m/s）','发生概率（%）','备注（风速档或来源）'],
              [['西','W',270,3,40,''],['西西北','WNW',292.5,4,60,'']])
    document=parse_wind_rose(path)
    assert document.probability_total==1
    assert [r.wind_direction_deg for r in document.records]==[270,292.5]


def test_excel_percentage_cells_from_existing_template(tmp_path):
    import zipfile
    import xml.etree.ElementTree as ET
    from pathlib import Path
    template=Path(__file__).resolve().parents[4]/'案例测试'/'风玫瑰风况数据填写模板.xlsx'
    path=tmp_path/'filled.xlsx'
    ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    with zipfile.ZipFile(template) as source,zipfile.ZipFile(path,'w') as target:
        styles=ET.fromstring(source.read('xl/styles.xml'))
        formats={n.attrib['numFmtId']:n.attrib['formatCode'] for n in styles.findall(ns+'numFmts/'+ns+'numFmt')}
        percent_style=next(i for i,n in enumerate(styles.find(ns+'cellXfs')) if '%' in formats.get(n.attrib['numFmtId'],''))
        for name in source.namelist():
            data=source.read(name)
            if name=='xl/worksheets/sheet1.xml':
                sheet=ET.fromstring(data)
                for row in sheet.findall('.//'+ns+'row')[1:]:
                    for cell in row.findall(ns+'c'):
                        column=cell.attrib['r'][0]
                        if column not in ('D','E'):continue
                        cell.set('t','n')
                        value=ET.SubElement(cell,ns+'v')
                        value.text='3' if column=='D' else str({2:.4,3:.6}.get(int(row.attrib['r']),0))
                        if column=='E':cell.set('s',str(percent_style))
                data=ET.tostring(sheet)
            target.writestr(name,data)
    document=parse_wind_rose(path)
    assert len(document.records)==16 and len(document.active_records)==2
    assert [r.joint_probability for r in document.active_records]==[.4,.6]


def test_latest_wind_rose_identity_ignores_weather_revision():
    from copy import deepcopy
    from leak_risk_desktop.latest_results import identity
    request=dict(model='risk_v14',workspace_id='p',metadata=dict(wind_rose_contract='v1',base_scenario_id='scene'),
                 inputs=dict(independent_grid=dict(region_id='r',grid_id='g'),base=dict(scenarios=[dict(consequence_type='vce')])))
    revised=deepcopy(request);revised['metadata']['active_weather_count']=16
    assert identity(request,'old')==identity(revised,'new')
    revised['inputs']['base']['scenarios'][0]['consequence_type']='toxic_dispersion'
    assert identity(request,'old')!=identity(revised,'new')


def test_vce_leaf_rebinds_current_weather_result_without_old_integral(monkeypatch,tmp_path):
    template_task='a'*32;met_task='b'*32
    case=weather_cases(WindRoseImport(source_name='x',source_sha256='2'*64,records=(
        WindRoseRecord(wind_direction_deg=45,representative_speed_m_s=3,joint_probability=1,source_id='x:2'),)),'D')[0]
    template=dict(kind='link',model='steady_vce',options=dict(explosion_source_id='old',explosion_source_x_m=10.,
        explosion_source_y_m=20.,explosion_source_z_m=0.,r0=3.,grid={'points':[]}),metadata=dict(name='模板VCE',
        scene_id='vce-scene',linked_task_id='old-task',integral_task='old-integral',equivalent_center=dict(mode='manual',source='用户确认'),
        composition_source=dict(source_mode='linked_dispersion',source_task_id='old-task',components=[{'component_id':'CH4'}])))
    met=dict(kind='m3',model='gaussian_briggs_v1.1',inputs={'scenario_id':'release:'+case.case_id,
        'components':[{'component_id':'CH4'}]},metadata={'weather_case_id':case.case_id})
    (tmp_path/met_task).mkdir();(tmp_path/met_task/'result.json').write_text('{"payload":{"field":"current"}}',encoding='utf-8')
    class Runs:
        root=tmp_path
        def request(self,task):return template if task==template_task else met
    captured={}
    def execute(runs,kind,model,inputs,options,metadata,cancel,progress):
        captured.update(kind=kind,model=model,inputs=inputs,options=options,metadata=metadata);return 'c'*32
    monkeypatch.setattr('leak_risk_desktop.wind_rose_risk._execute',execute)
    assert vce_for_weather_case(Runs(),template_task,met_task,case)=='c'*32
    assert captured['inputs']['result']=={'field':'current'}
    assert captured['inputs']['snapshot']==met['inputs']
    assert captured['metadata']['linked_task_id']==met_task
    assert captured['metadata']['composition_source']['source_task_id']==met_task
    assert 'integral_task' not in captured['metadata']
    assert captured['metadata']['scene_id'].endswith(case.case_id)
    assert captured['options']['explosion_source_id']=='windrose-'+case.case_id
