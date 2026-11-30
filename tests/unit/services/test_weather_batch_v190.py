import copy,json
import pytest
from leak_risk_desktop.weather_batch import WeatherCombination,validate_combinations,prepare_case,run_batch

def case(direction=0,probability=1):
    return dict(wind_direction_deg=direction,wind_speed_m_s=5,wind_speed_bin='internal-test-4-6',stability_class='D',joint_probability=probability,calm_flag=False,source_id='internal-fixture-only')

@pytest.mark.parametrize('key,value',[('wind_speed_m_s',-1),('wind_direction_deg',360),('stability_class','G'),('joint_probability',float('nan')),('source_id',''),('calm_flag',True)])
def test_contract_invalid(key,value):
    c=case();c[key]=value
    with pytest.raises(ValueError):WeatherCombination.model_validate(c)

def test_ids_and_probability_gate():
    c=WeatherCombination(**case());assert c.case_id==WeatherCombination(**dict(case(),source_id='revision')).case_id
    assert c.case_id!=WeatherCombination(**case(90)).case_id
    for rows in ([],[case(0,.3)],[case(0,.5),case(0,.5)]):
        with pytest.raises(ValueError):validate_combinations(rows)
    assert len(validate_combinations([case(0,.4),case(90,.6)]))==2

def base_request(data):
    from contracts.m3_input import M3InputSnapshot,INPUT_SCHEMA_VERSION
    values=dict(data,input_schema_version=INPUT_SCHEMA_VERSION,snapshot_id='test-only',validated_at='2026-01-01T00:00:00+00:00')
    values=M3InputSnapshot.model_validate(values).model_dump(mode='json')
    return dict(kind='m3',model='gaussian_briggs_v1.1',inputs=values,options={},metadata={'name':'内部小夹具'})

@pytest.mark.parametrize('direction,expected',[(0,(0,-5)),(90,(-5,0)),(180,(0,5)),(270,(5,0))])
def test_existing_snapshot_adapter(standard_data,direction,expected):
    base=base_request(standard_data);before=copy.deepcopy(base)
    result=prepare_case(base,WeatherCombination(**case(direction)))
    assert (result['wind_x_m_s'],result['wind_y_m_s'])==pytest.approx(expected,abs=1e-12)
    assert base==before
    c=WeatherCombination(**dict(case(),calm_flag=True,wind_speed_m_s=0))
    with pytest.raises(ValueError,match='静风'):prepare_case(base,c)

def test_resume_cancel_retry_and_no_double_submit(tmp_path,standard_data,monkeypatch):
    monkeypatch.setattr('leak_risk_desktop.base_data_freshness.stale_base_reason',lambda *a:'')
    class Runs:
        owner='internal-fixture'
        root=tmp_path/'internal_runs'
        tasks={}
        fail=True
        def session(self):return object()
        def request(self,task):return base_request(standard_data)
        def submit(self,*args):
            task=str(len(self.tasks));self.tasks[task]={'status':'queued','inputs':args[2]};return task
        def read(self,task):return {},self.tasks[task]
        def execute(self,task,**kwargs):
            self.tasks[task]['status']='failed' if self.fail else 'succeeded';return self.read(task)
    runs=Runs();rows=[case(0,.4),case(90,.6)];updates=[]
    result=run_batch(runs,'source',rows,progress=updates.append);assert len(runs.tasks)==2 and updates
    run_batch(runs,'source',rows);assert len(runs.tasks)==2
    runs.fail=False;run_batch(runs,'source',rows,retry_failed=True);assert len(runs.tasks)==4
    run_batch(runs,'source',rows);assert len(runs.tasks)==4
    assert all(t['status']=='succeeded' for t in list(runs.tasks.values())[2:])
    run_batch(runs,'source',[case(180)],cancel=lambda:True);assert len(runs.tasks)==4
    assert len(list((runs.root/'.weather_batches').glob('*.json')))==2
