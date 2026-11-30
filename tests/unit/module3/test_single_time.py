"""V22: independent fsum of public V21 contributions and explicit V20 references."""
import json, math
from dataclasses import replace
from pathlib import Path
import numpy as np
import pytest
from pydantic import ValidationError

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot
from modules.module3_dispersion.gaussian_puff import time_discretization as time
from modules.module3_dispersion.gaussian_puff import single_puff as puff
from modules.module3_dispersion.gaussian_puff import single_time as service

@pytest.fixture
def snapshot():
    p=Path(__file__).parents[1]/'contracts/data/gaussian_puff_doc_v02.json'
    raw=json.loads(p.read_text(encoding='utf-8'))
    raw.update(release_start_time_s=5,release_stop_time_s=12,calculation_end_time_s=20,
               release_rate_kg_s=2,puff_release_interval_s=2,source_x_m=10,source_y_m=-20,
               source_height_m=2,wind_x_m_s=3,wind_y_m_s=4,
               domain_x_min_m=-2,domain_x_max_m=34,grid_dx_m=1.5,
               domain_y_min_m=-28,domain_y_max_m=8,grid_dy_m=2,eval_heights_m=[2,0,3])
    raw.pop('output_times_s')
    return GaussianPuffInputSnapshot.model_validate(raw)

def evaluate(s,t,index=0):
    return service.evaluate_single_time_field(s,t,evaluation_height_index=index)

def reference(s,t):
    # Independent axes for this fixed 25×19 vector; not service/grid helpers.
    X,Y=np.meshgrid(np.array([-2+1.5*j for j in range(25)]),np.array([-28+2*i for i in range(19)]),indexing='xy')
    points=np.column_stack((X.ravel(),Y.ravel(),np.full(X.size,2.)))
    contributions=[puff.evaluate_single_puff_points(s,segment,t,points).mixture_kg_m3
                   for segment in time.iter_released_segments(s,t)]
    expected=np.array([math.fsum(c[j] for c in contributions) for j in range(X.size)]).reshape(19,25)
    return expected,contributions

@pytest.mark.parametrize('t,status',[(0,'exact_zero_before_release'),(4.9,'exact_zero_before_release'),(5,'exact_zero_at_release_start')])
def test_zero_mass_field(snapshot,t,status):
    r=evaluate(snapshot,t)
    assert r.puff_count==r.total_released_mass_kg==r.theoretical_contribution_count==0
    assert np.all(r.mixture_concentration_kg_m3==0)
    assert np.all(r.value_status==status)
    assert r.natural_underflow_node_count==0 and not np.any(r.numerical_underflow)
    assert r.puffs==() and r.sampled_maximum.grid_i==r.sampled_maximum.grid_j==0

def test_one_active_puff_exact(snapshot):
    r=evaluate(snapshot,6)
    expected,_=reference(snapshot,6)
    np.testing.assert_array_equal(r.mixture_concentration_kg_m3,expected)
    assert r.puff_count==1
    assert (r.puffs[0].parameters.segment.mass_kg,r.puffs[0].parameters.segment.representative_release_time_s)==(2,5.5)

def test_two_puffs_independent_fsum(snapshot):
    expected,_=reference(snapshot,8)
    r=evaluate(snapshot,8)
    assert r.puff_count==2
    np.testing.assert_allclose(r.mixture_concentration_kg_m3,expected,rtol=3e-16,atol=0)

def test_many_puffs_high_dynamic_range(snapshot):
    s=snapshot.model_copy(update={'puff_release_interval_s':.1})
    expected,contributions=reference(s,10)
    r=evaluate(s,10)
    assert r.puff_count==50
    np.testing.assert_allclose(r.mixture_concentration_kg_m3,expected,rtol=3e-16,atol=0)
    # Independent reference includes positive terms spanning many magnitudes.
    # Downwind node (22,-4), not source point where distance/sigma is nearly age-independent.
    terms=[float(c[12*25+16]) for c in contributions if c[12*25+16]>0]
    assert math.log10(max(terms))-math.log10(min(terms))>12

def test_fixed_during_and_stopped_states(snapshot):
    during=evaluate(snapshot,10)
    assert [(p.parameters.segment.segment_index,p.parameters.segment.mass_kg,
             p.parameters.segment.representative_release_time_s,p.parameters.segment.age_s)
            for p in during.puffs]==[(0,4,6,4),(1,4,8,2),(2,2,9.5,.5)]
    assert [(p.parameters.center_x_m,p.parameters.center_y_m) for p in during.puffs]==[(22,-4),(16,-12),(11.5,-18)]
    assert during.total_released_mass_kg==10
    stop,after=evaluate(snapshot,12),evaluate(snapshot,20)
    assert stop.total_released_mass_kg==after.total_released_mass_kg==14
    assert stop.puff_count==after.puff_count==4
    for a,b in zip(stop.puffs,after.puffs):
        assert a.parameters.segment.mass_kg==b.parameters.segment.mass_kg
        assert a.parameters.segment.representative_release_time_s==b.parameters.segment.representative_release_time_s
        assert b.parameters.segment.age_s-a.parameters.segment.age_s==8
        assert b.parameters.center_x_m-a.parameters.center_x_m==24
        assert b.parameters.center_y_m-a.parameters.center_y_m==32
        assert b.parameters.sigma_y_m>a.parameters.sigma_y_m
    assert not np.array_equal(stop.mixture_concentration_kg_m3,after.mixture_concentration_kg_m3)

@pytest.mark.parametrize('t,count,mass',[(6.999,1,3.998),(7,1,4),(7.001,2,4.002),(11.999,4,13.998),(12,4,14),(12.001,4,14),(20,4,14)])
def test_boundaries_mass_ledger(snapshot,t,count,mass):
    r=evaluate(snapshot,t)
    assert r.puff_count==count
    assert r.total_released_mass_kg==pytest.approx(mass,rel=1e-15)
    assert r.mass_ledger==time.mass_ledger_at(snapshot,t)
    assert math.fsum(p.parameters.segment.mass_kg for p in r.puffs)==r.mass_ledger.summed_mass_kg
    assert r.theoretical_contribution_count==count*475

def test_query_order_and_output_schedule_independent(snapshot):
    ordered={t:evaluate(snapshot,t) for t in [0,5,6,10,12,20]}
    altered=snapshot.model_copy(update={'output_interval_s':.7,'output_times_s':[1,3,19]})
    for t in [20,5,12,0,10,6]:
        for result in [evaluate(snapshot,t),evaluate(altered,t)]:
            np.testing.assert_array_equal(result.mixture_concentration_kg_m3,ordered[t].mixture_concentration_kg_m3)
            np.testing.assert_array_equal(result.value_status,ordered[t].value_status)
            assert result.puffs==ordered[t].puffs

@pytest.mark.parametrize('t,count,masses',[(.1,1,[.2]),(.2,2,[.2,.2]),(.3,3,[.2,.2,.2])])
def test_decimal_no_missing_duplicate_or_future(snapshot,t,count,masses):
    s=snapshot.model_copy(update={'release_start_time_s':0,'release_stop_time_s':.3,
        'calculation_end_time_s':1,'puff_release_interval_s':.1,'output_interval_s':.2})
    r=evaluate(s,t)
    assert r.puff_count==count
    assert [p.parameters.segment.mass_kg for p in r.puffs]==masses
    assert [p.parameters.segment.segment_index for p in r.puffs]==list(range(count))
    assert all(p.parameters.segment.effective_end_time_s<=t for p in r.puffs)
    assert r.mass_ledger.closed

def test_interval_longer_than_release(snapshot):
    s=snapshot.model_copy(update={'puff_release_interval_s':20})
    r=evaluate(s,20)
    assert r.puff_count==1
    assert (r.puffs[0].parameters.segment.mass_kg,r.puffs[0].parameters.segment.representative_release_time_s)==(14,8.5)

def test_grid_matrix_orientation_and_node_reference(snapshot):
    r=evaluate(snapshot,10)
    assert r.matrix_shape==(19,25)
    expected,_=reference(snapshot,10)
    for i in range(19):
        for j in range(25):
            assert r.x_global_m[i,j]==-2+1.5*j
            assert r.y_global_m[i,j]==-28+2*i
            assert r.mixture_concentration_kg_m3[i,j]==pytest.approx(expected[i,j],rel=3e-16,abs=0)
    maximum=r.sampled_maximum
    assert maximum.value_kg_m3==r.mixture_concentration_kg_m3[maximum.grid_i,maximum.grid_j]
    assert maximum.x_global_m==r.x_global_m[maximum.grid_i,maximum.grid_j]
    assert r.resource_budget_status=='not_configured'
    assert not hasattr(r,'x_downwind_m') and not hasattr(r,'component_concentration_kg_m3')

def test_decimal_grid_uses_existing_semantics(snapshot):
    s=snapshot.model_copy(update={'source_x_m':0,'source_y_m':0,'domain_x_min_m':0,'domain_x_max_m':.3,
         'domain_y_min_m':0,'domain_y_max_m':.2,'grid_dx_m':.1,'grid_dy_m':.1})
    r=evaluate(s,10)
    assert r.matrix_shape==(3,4)
    np.testing.assert_array_equal(r.x_global_m[0],[0,.1,.2,.3])
    np.testing.assert_array_equal(r.y_global_m[:,0],[0,.1,.2])

def test_global_flags_use_all_centers_not_or(snapshot):
    r=evaluate(snapshot,10)
    x=(3*(r.x_global_m-10)+4*(r.y_global_m+20))/5
    for index in np.ndindex(r.matrix_shape):
        assert ('center_not_arrived' in r.applicability_flags[index])==bool(x[index]>20)
        assert ('near_source_warning' in r.applicability_flags[index])==bool(x[index]<100)
    assert np.any((x>2.5)&(x<20))  # Young center not passed, old center has.

def test_far_tail_and_pre_release_zeros_distinct(snapshot):
    s=snapshot.model_copy(update={'domain_x_min_m':-2,'domain_x_max_m':1000,'grid_dx_m':167,
                                 'domain_y_min_m':-28,'domain_y_max_m':1000,'grid_dy_m':257})
    computed=evaluate(s,10); zero=evaluate(s,0)
    assert computed.natural_underflow_node_count>0
    assert np.all(computed.value_status=='computed')
    assert computed.contribution_underflow_count>=computed.natural_underflow_node_count*computed.puff_count
    assert zero.natural_underflow_node_count==zero.contribution_underflow_count==0
    assert np.all(zero.value_status=='exact_zero_before_release')

def test_height_selection_and_immutable_outputs(snapshot):
    a,b=evaluate(snapshot,10,0),evaluate(snapshot,10,1)
    assert a.eval_height_m==2 and b.eval_height_m==0
    assert not np.array_equal(a.mixture_concentration_kg_m3,b.mixture_concentration_kg_m3)
    for array in (a.x_global_m,a.y_global_m,a.mixture_concentration_kg_m3,a.value_status,a.applicability_flags):
        assert not array.flags.writeable
    for warning in a.warnings: assert warning.severity=='warning'

@pytest.mark.parametrize('bad',[float('nan'),float('inf'),float('-inf'),True,False,'10',None,[],{},-1,20.1])
def test_invalid_query(snapshot,bad):
    with pytest.raises((ValidationError,time.TimeDiscretizationError,service.SingleTimeError)):
        evaluate(snapshot,bad)

@pytest.mark.parametrize('bad',[True,False,1.,'0',None,[],{},-1,3,np.int64(0)])
def test_bad_height_selector(snapshot,bad):
    with pytest.raises(service.SingleTimeError): evaluate(snapshot,10,bad)

@pytest.mark.parametrize('field,bad',[('release_rate_kg_s',True),('wind_x_m_s',float('nan')),
    ('eval_heights_m',()),('grid_dx_m',0),('source_x_m',float('inf')),('release_stop_time_s',4)])
def test_tampered_snapshot_revalidated(snapshot,field,bad):
    object.__setattr__(snapshot,field,bad)
    with pytest.raises(ValidationError): evaluate(snapshot,10)

@pytest.mark.parametrize('mutation',['mass','age','duplicate','missing','future'])
def test_forged_internal_segments_cannot_reach_sum(snapshot,monkeypatch,mutation):
    original=list(time.iter_released_segments(snapshot,10))
    if mutation=='mass': original[0]=replace(original[0],mass_kg=999)
    elif mutation=='age': original[0]=replace(original[0],age_s=0)
    elif mutation=='duplicate': original[1]=original[0]
    elif mutation=='missing': original=original[:-1]
    else: original[2]=time.released_segment_at(snapshot,12,2)
    monkeypatch.setattr(time,'iter_released_segments',lambda *args:iter(original))
    with pytest.raises((puff.SinglePuffError,service.SingleTimeError)): evaluate(snapshot,10)

@pytest.mark.parametrize('bad',[float('nan'),float('inf'),-1.])
def test_bad_contributions_fail_not_zero(snapshot,monkeypatch,bad):
    original=puff.evaluate_single_puff_points
    def corrupt(*args):
        r=original(*args); values=r.mixture_kg_m3.copy(); values[0]=bad
        return replace(r,mixture_kg_m3=values)
    monkeypatch.setattr(puff,'evaluate_single_puff_points',corrupt)
    with pytest.raises(service.SingleTimeError): evaluate(snapshot,10)

def test_sum_overflow_not_clipped(snapshot,monkeypatch):
    original=puff.evaluate_single_puff_points
    def enormous(*args):
        r=original(*args)
        return replace(r,mixture_kg_m3=np.full(r.mixture_kg_m3.size,1e308),numerical_underflow=np.zeros(r.mixture_kg_m3.size,dtype=bool))
    monkeypatch.setattr(puff,'evaluate_single_puff_points',enormous)
    with pytest.raises(service.SingleTimeError): evaluate(snapshot,10)

def test_calls_public_v21_in_fixed_order_one_puff_at_a_time(snapshot,monkeypatch):
    calls=[]; original=puff.evaluate_single_puff_points
    def track(s,segment,t,points):
        assert points.shape==(475,3)
        calls.append(segment.segment_index)
        return original(s,segment,t,points)
    monkeypatch.setattr(puff,'evaluate_single_puff_points',track)
    r=evaluate(snapshot,10)
    assert calls==[0,1,2] and len(r.puffs)==3

def test_no_caller_segment_override(snapshot):
    with pytest.raises(TypeError):
        service.evaluate_single_time_field(snapshot,10,evaluation_height_index=0,segments=[])

@pytest.mark.parametrize('mutation',['shape','dtype','underflow','flags'])
def test_malformed_v21_output_fails_closed(snapshot,monkeypatch,mutation):
    original=puff.evaluate_single_puff_points
    def corrupt(*args):
        r=original(*args)
        if mutation=='shape': return replace(r,mixture_kg_m3=r.mixture_kg_m3[:-1])
        if mutation=='dtype': return replace(r,mixture_kg_m3=r.mixture_kg_m3.astype(np.float32))
        if mutation=='underflow': return replace(r,numerical_underflow=~r.numerical_underflow)
        return replace(r,point_flags=r.point_flags[:-1])
    monkeypatch.setattr(puff,'evaluate_single_puff_points',corrupt)
    with pytest.raises(service.SingleTimeError): evaluate(snapshot,10)

def test_allocation_failure_is_structured(snapshot,monkeypatch):
    def exhausted(*args,**kwargs): raise MemoryError('injected failure without allocating huge memory')
    monkeypatch.setattr(service.np,'meshgrid',exhausted)
    with pytest.raises(service.SingleTimeError) as caught: evaluate(snapshot,10)
    assert caught.value.issues[0].code=='resource_limit'

def test_neumaier_adversarial_positive_sequence_against_fsum():
    # Algorithm-level reference; values are test constants, not kernel-generated expectations.
    total=np.zeros(2); compensation=np.zeros(2)
    for v in [np.array([1e16,1.]),np.array([1.,1e16]),np.array([1.,1.])]:
        total=service._add_neumaier(total,compensation,v)
    np.testing.assert_array_equal(total+compensation,[math.fsum([1e16,1.,1.]),math.fsum([1.,1e16,1.])])

def test_dict_and_object_deterministic(snapshot):
    a,b=evaluate(snapshot,10),evaluate(snapshot.model_dump(),10)
    for name in ('x_global_m','y_global_m','mixture_concentration_kg_m3','value_status','applicability_flags','numerical_underflow'):
        np.testing.assert_array_equal(getattr(a,name),getattr(b,name))
    assert a.puffs==b.puffs and a.mass_ledger==b.mass_ledger

def test_snapshot_zero_wind_not_bypassed_even_before_release(snapshot):
    raw=snapshot.model_dump(); raw.update(wind_x_m_s=0,wind_y_m_s=0)
    with pytest.raises(ValidationError): evaluate(raw,0)

def test_controlled_3d_mass_diagnostic_at_one_time(snapshot):
    # z slices at the SAME query, never integrate a kg/m³ horizontal slice as kg.
    heights=np.linspace(0,26,41).tolist()
    s=snapshot.model_copy(update={'domain_x_min_m':0,'domain_x_max_m':86,'grid_dx_m':2,
        'domain_y_min_m':-22,'domain_y_max_m':72,'grid_dy_m':2,'eval_heights_m':heights})
    integrals=[]
    for k in range(len(heights)):
        r=evaluate(s,20,k)
        plane=np.trapezoid(np.trapezoid(r.mixture_concentration_kg_m3,x=r.x_global_m[0],axis=1),x=r.y_global_m[:,0])
        integrals.append(plane)
    actual=np.trapezoid(integrals,x=heights)
    # Hard-coded V20 masses: three complete 2s segments + one final 1s segment.
    assert abs(actual-14)/14<1e-6
