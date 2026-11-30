"""Small frozen M3 references; no engineering project inputs are modified."""
import numpy as np
import pytest
from modules.module2_scenario.service import build_snapshot
from modules.module3_dispersion.kernel import run_dispersion
from modules.module5_risk.adapters import adapt_steady_m3
from modules.module5_risk.contracts import RiskPoint,ConsequenceValue
from services.steady_risk_sampling import prepare_steady_h2s
from services.steady_risk_display import steady_h2s_ir_at_positions,display_shape

@pytest.fixture
def source(standard_data):
    s,_=build_snapshot(standard_data)
    s=s.model_copy(update={'eval_height_m':3.})
    native=run_dispersion(s);raw=s.model_dump_json().encode()
    d=adapt_steady_m3(native,s,result_dataset_id='source',source_record_id='source',input_bytes=raw)
    return s,raw,d,native

def test_three_to_zero_matches_direct_m3_and_preserves_source(source):
    s,raw,d,native=source
    grid=d.grid.model_copy(update={'points':tuple(p.model_copy(update={'evaluation_height_m':0.}) for p in d.grid.points)})
    result,audit=prepare_steady_h2s(d,raw,grid)
    direct=run_dispersion(s.model_copy(update={'eval_height_m':0.}))
    expected=direct.component_concentration_kg_m3[list(direct.component_ids).index('H2S')].ravel()
    np.testing.assert_allclose([v.value for v in result.values],expected,rtol=2e-14,atol=0)
    assert audit['queried_positions']==len(grid.points) and audit['saved_plane_height_m']==3
    assert all(p.evaluation_height_m==3 for p in d.grid.points)
    assert np.array_equal(native.component_concentration_kg_m3[list(native.component_ids).index('H2S')].ravel(),[v.value for v in d.values])

def test_same_height_reuses_without_query(source,monkeypatch):
    s,raw,d,native=source
    def forbidden(*a,**k):raise AssertionError('unnecessary evaluation')
    monkeypatch.setattr('services.steady_risk_sampling.evaluate_steady_mixture_kg_m3',forbidden)
    result,audit=prepare_steady_h2s(d,raw,d.grid)
    assert result is d and audit['queried_positions']==0

def test_arbitrary_centres_heights_domain_cancel_and_identity(source):
    s,raw,d,_=source
    points=(RiskPoint(point_id='centre',global_x_m=(s.domain_x_min_m+s.domain_x_max_m)/2+0.123,global_y_m=(s.domain_y_min_m+s.domain_y_max_m)/2+0.234,evaluation_height_m=0.),
            RiskPoint(point_id='upper',global_x_m=(s.domain_x_min_m+s.domain_x_max_m)/2,global_y_m=(s.domain_y_min_m+s.domain_y_max_m)/2,evaluation_height_m=7.),
            RiskPoint(point_id='outside',global_x_m=s.domain_x_max_m+1,global_y_m=0,evaluation_height_m=0))
    grid=d.grid.model_copy(update={'points':points,'support_type':'point_set'})
    r,a=prepare_steady_h2s(d,raw,grid)
    assert r.values[0].value is not None and r.values[1].value is not None
    assert r.values[2].value is None and r.values[2].source_state=='outside_m3_domain'
    assert a['evaluation_heights_m']==[0,7]
    with pytest.raises(InterruptedError):prepare_steady_h2s(d,raw,grid,cancel=lambda:True)
    with pytest.raises(ValueError,match='快照不匹配'):prepare_steady_h2s(d,s.model_copy(update={'source_height_m':11}).model_dump_json().encode(),grid)
    with pytest.raises(ValueError,match='坐标基准'):prepare_steady_h2s(d,raw,grid.model_copy(update={'crs_definition':'wrong'}))

def test_original_unknown_not_filled(source):
    _,raw,d,_=source
    values=list(d.values);values[0]=ConsequenceValue(point_id=values[0].point_id,value=None,value_status='unknown',source_state='invalid_original')
    d=d.model_copy(update={'values':tuple(values)})
    r,a=prepare_steady_h2s(d,raw,d.grid)
    assert r.values[0].value is None and a['queried_positions']==0


def test_dense_display_point_values_match_saved_risk_effect_path(source):
    from types import SimpleNamespace
    from modules.module5_risk.builtin_h2s import profile
    from modules.module5_risk.contracts import EffectConfig
    from modules.module5_risk.phase2_contracts import ExposureV13
    from modules.module5_risk.prepared_effect import PreparedEffect
    s,raw,d,_=source
    grid=d.grid.model_copy(update={'points':tuple(p.model_copy(update={'evaluation_height_m':0.}) for p in d.grid.points)})
    prepared,_=prepare_steady_h2s(d,raw,grid)
    policy=profile();effect=EffectConfig.model_validate(policy['effect'])
    exposure=ExposureV13.model_validate(policy['exposure'])
    scenario=SimpleNamespace(annual_frequency=1.23e-5)
    toxic=SimpleNamespace(effective_time_s=600.)
    xyz=np.asarray([p.coordinate for p in grid.points])
    direct,valid=steady_h2s_ir_at_positions(s,prepared,scenario,effect,exposure,toxic,*xyz.T)
    evaluator=PreparedEffect(prepared,effect,exposure);evaluator.seconds=600.;evaluator.duration=10.;evaluator.name='h2s_explicit_risk_duration'
    expected=[]
    for value in prepared.values:
        status=value.value_status
        expected.append(scenario.annual_frequency*evaluator.evaluate(value.value,status).death_probability)
    assert valid.all()
    np.testing.assert_allclose(direct,expected,rtol=2e-14,atol=0)


def test_dense_display_shape_is_bounded_and_physically_balanced():
    width,height=display_shape((0,2440,0,1250),(84,163),(640,430))
    assert (width,height)==(720,370)
    assert width<=720 and height<=480 and width*height<=320_000
    assert abs((2440/(width-1))/(1250/(height-1))-1)<.01

def test_unconstrained_plane_inherits_and_roundtrips(source,monkeypatch):
    from types import SimpleNamespace
    from leak_risk_desktop.risk_workspace import build_request
    from leak_risk_desktop.trial_service import raw as encode
    from modules.module5_risk.v14 import RiskRequestV14,validate_risk_inputs_v14
    s,_,d,native=source
    d=adapt_steady_m3(native,s,result_dataset_id='task',source_record_id='task',input_bytes=encode(s.model_dump(mode='json')))
    context=SimpleNamespace(region_id='R',version=1,populations=[],targets=[])
    monkeypatch.setattr('leak_risk_desktop.m6_gis_data.M1SpatialReader',lambda _:SimpleNamespace(list_regions=lambda:[('R','R','ok')],load=lambda _:context))
    monkeypatch.setattr('leak_risk_desktop.risk_sources.source_notice',lambda *a:'')
    monkeypatch.setattr('leak_risk_desktop.vce_center_state.stale_reason',lambda *a:'')
    req=dict(inputs=s.model_dump(mode='json'),metadata=dict(region_id='R',region_version=1))
    runs=SimpleNamespace(owner='P',session=lambda:None,request=lambda _:req,read=lambda _:(req,{'status':'succeeded'}),dataset=lambda _:d)
    config=dict(grid_id='G',revision=1,project_id='P',region_id='R',region_version=1,crs_definition=d.grid.crs_definition,
                xmin=100,xmax=200,ymin=0,ymax=100,dx=50,dy=50,confirmed=True)
    row=dict(task='task',kind='toxic_dispersion',frequency='1e-5',weather_probability='1',wind_probability='1',immediate_probability='0.2',conditional_delayed_probability='0',exposure_s='600')
    q=build_request(runs,config,[row]);assert q.independent_grid.height_m==3
    assert not validate_risk_inputs_v14(q)
    assert RiskRequestV14.model_validate_json(q.model_dump_json())==q
    from leak_risk_desktop.latest_results import risk_input_notice
    from modules.module5_risk.v14 import calculate_risk_v14
    old=q.model_dump(mode='json')
    old.pop('steady_factors')
    old.pop('selection_basis')
    old['base']['scenarios'][0]['probability_definition']='explicit_accident_branch_v1.4_toxic_no_delay_20261017'
    historical=RiskRequestV14.model_validate(old)
    assert '旧口径' in risk_input_notice(historical,SimpleNamespace(data={}))
    with pytest.raises(ValueError,match='旧口径'):calculate_risk_v14(historical)
    assert '继承自所选' in q.height_alignment[0]['height_basis']
    # Explicit ground convention is never replaced by the source plane.
    q0=build_request(runs,dict(config,height_m=0),[row]);assert q0.independent_grid.height_m==0
    assert q0.height_alignment[0]['queried_positions']==4
    # A changed evaluation grid cannot reuse a previous height audit.
    data=q.model_dump(mode='json');data['height_alignment'][0]['evaluation_heights_m']=[0]
    with pytest.raises(ValueError,match='高度对齐记录'):RiskRequestV14.model_validate(data)
    # Two different saved planes are sampled at one explicitly ground-based
    # task height, never added as if their saved planes were the same plane.
    s2=s.model_copy(update={'scenario_id':s.scenario_id+'-second','eval_height_m':7.})
    n2=run_dispersion(s2)
    d2=adapt_steady_m3(n2,s2,result_dataset_id='task2',source_record_id='task2',input_bytes=encode(s2.model_dump(mode='json')))
    req2=dict(inputs=s2.model_dump(mode='json'),metadata=dict(region_id='R',region_version=1))
    runs.request=lambda task:req if task=='task' else req2
    runs.read=lambda task:(runs.request(task),{'status':'succeeded'})
    runs.dataset=lambda task:d if task=='task' else d2
    pair=build_request(runs,dict(config,height_m=0),[row,dict(row,task='task2')])
    assert pair.independent_grid.height_m==0
    assert [a['saved_plane_height_m'] for a in pair.height_alignment]==[3,7]
    assert all(a['evaluation_heights_m']==[0] for a in pair.height_alignment)
    assert not validate_risk_inputs_v14(pair)
    assert [v.value for v in pair.base.datasets[0].values]==[v.value for v in pair.base.datasets[1].values]
