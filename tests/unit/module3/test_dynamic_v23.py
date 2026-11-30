"""Independent V23 expectations. No altered legacy tests or reference values."""
from pathlib import Path
from dataclasses import replace
import json, math
import numpy as np
import pytest

from contracts.gaussian_puff_input import GaussianPuffInputSnapshot, derive_regime_assessment
from modules.module3_dispersion.gaussian_puff import dynamic_runner as run
from modules.module3_dispersion.gaussian_puff import dynamic_results as results
from modules.module3_dispersion.gaussian_puff import single_time, single_puff, time_discretization as times

FIXTURE=Path(__file__).parents[1]/'contracts/data/gaussian_puff_doc_v02.json'


def raw(**updates):
    d=json.loads(FIXTURE.read_text(encoding='utf-8'))
    d.update(release_start_time_s=5.0,release_stop_time_s=12.0,calculation_end_time_s=20.0,
        puff_release_interval_s=3.0,output_interval_s=4.0,output_times_s=[0.,6.,9.,12.,16.,20.],
        release_rate_kg_s=0.0001,source_x_m=10.0,source_y_m=-5.0,wind_x_m_s=3.,wind_y_m_s=4.,
        domain_x_min_m=-10.,domain_x_max_m=110.,domain_y_min_m=-25.,domain_y_max_m=105.,
        grid_dx_m=10.,grid_dy_m=10.,eval_heights_m=[0.,3.],
        fixed_receptors=[dict(receptor_id='grid',receptor_name='grid',global_x_m=30.,global_y_m=25.,evaluation_height_m=0.),
                         dict(receptor_id='exact',receptor_name=None,global_x_m=30.25,global_y_m=25.75,evaluation_height_m=3.)])
    d['components'][0]['mole_fraction']=0.9
    d['components'].append(dict(component_id='H2S',component_name='硫化氢',mole_fraction=0.05,molar_mass_kg_mol=0.03408088))
    d.update(updates)
    d['regime_assessment']=derive_regime_assessment(d['components'],d['ambient_temperature_k'],d['ambient_pressure_pa']).model_dump(mode='json')
    return d


def snapshot(**updates):return GaussianPuffInputSnapshot.model_validate(raw(**updates))


@pytest.fixture(scope='module')
def frames():return tuple(run.iter_dynamic_frames(snapshot()))


def test_all_frames_identical_to_v22(frames):
    data=snapshot()
    assert [(f.output_time_s,f.evaluation_height_m) for f in frames]==[(t,z) for t in (0,6,9,12,16,20) for z in (0,3)]
    for f in frames:
        ref=single_time.evaluate_single_time_field(data,f.output_time_s,evaluation_height_index=f.evaluation_height_index)
        np.testing.assert_array_equal(f.concentrations.mixture.kg_m3,ref.mixture_concentration_kg_m3)
        np.testing.assert_array_equal(f.x_global_m,ref.x_global_m)
        np.testing.assert_array_equal(f.y_global_m,ref.y_global_m)
        np.testing.assert_array_equal(f.value_status,ref.value_status)
        np.testing.assert_array_equal(f.numerical_underflow,ref.numerical_underflow)
        assert f.applicability_flags==tuple(ref.applicability_flags.ravel())


def test_default_axis_exact_append_and_explicit_priority():
    d=raw(output_interval_s=6.);d.pop('output_times_s')
    assert [f.output_time_s for f in run.iter_dynamic_frames(d) if f.evaluation_height_index==0]==[0,6,12,18,20]
    d['output_times_s']=[0.,7.,20.]
    assert [f.output_time_s for f in run.iter_dynamic_frames(d) if f.evaluation_height_index==0]==[0,7,20]


def test_pre_release_and_mass_accounting(frames):
    expected={0:(0,0.),6:(1,0.0001),9:(2,0.0004),12:(3,0.0007),16:(3,0.0007),20:(3,0.0007)}
    for f in frames:
        n,m=expected[f.output_time_s]
        assert f.puff_count==n
        assert abs(f.total_released_mass_kg-m)<=math.ulp(m)
        if n==0:
            assert np.all(f.concentrations.mixture.kg_m3==0)
            assert np.all(f.value_status=='exact_zero_before_release')
            assert not f.numerical_underflow.any()
    ground=[f for f in frames if f.evaluation_height_m==0]
    assert not np.array_equal(ground[-1].concentrations.mixture.kg_m3,ground[-2].concentrations.mixture.kg_m3)


def test_heights_order_and_repeat_do_not_affect_results(frames):
    reverse=tuple(run.iter_dynamic_frames(snapshot(eval_heights_m=[3.,0.])))
    again=tuple(run.iter_dynamic_frames(snapshot()))
    for f in frames:
        for collection in (reverse,again):
            g=next(a for a in collection if a.output_time_s==f.output_time_s and a.evaluation_height_m==f.evaluation_height_m)
            np.testing.assert_array_equal(f.concentrations.mixture.kg_m3,g.concentrations.mixture.kg_m3)
    assert not np.array_equal(frames[2].concentrations.mixture.kg_m3,frames[3].concentrations.mixture.kg_m3)


def test_independent_mass_fractions_and_ppmv():
    data=snapshot()
    C=np.array([[0.,1e-8,0.01],[1e-5,0.1,1.]],dtype=float)
    r=results.convert_mixture(data,C,np.zeros_like(C,dtype=bool))
    M=math.fsum([0.9*0.01604246,0.05*0.03408088,0.05*0.0280134])
    assert r.mixture_molar_mass_kg_mol==pytest.approx(M,rel=2e-16)
    for c in r.components:
        w=c.mole_fraction*c.molar_mass_kg_mol/M
        np.testing.assert_allclose(c.values.kg_m3,C*w,rtol=3e-16,atol=0)
        np.testing.assert_array_equal(c.values.mg_m3,c.values.kg_m3*1e6)
        expected=(C*w/c.molar_mass_kg_mol)/(101325/(8.31446261815324*298.15))*1e6
        np.testing.assert_allclose(c.values.ppmv,expected,rtol=6e-16,atol=0)
        short=(C*w/c.molar_mass_kg_mol)/(101325/(8.314462618*298.15))*1e6
        assert np.max(np.abs(short-expected))>1e-12
    np.testing.assert_allclose(sum(c.values.kg_m3 for c in r.components),C,rtol=4e-16,atol=0)
    np.testing.assert_allclose(sum(c.values.ppmv for c in r.components),r.mixture.ppmv,rtol=5e-16,atol=0)
    assert all(c.passed for c in r.closure_checks)
    assert {c.component_id for c in r.components}=={'CH4','H2S','N2'}


@pytest.mark.parametrize('temperature,pressure',[(280.,80000.),(320.,200000.),(310.,101325.)])
def test_temperature_kelvin_absolute_pressure_used(temperature,pressure):
    C=np.array([1e-4])
    r=results.convert_mixture(snapshot(ambient_temperature_k=temperature,ambient_pressure_pa=pressure),C,np.array([False]))
    for c in r.components:
        independent=c.values.kg_m3/c.molar_mass_kg_mol*8.31446261815324*temperature/pressure*1e6
        np.testing.assert_allclose(c.values.ppmv,independent,rtol=5e-16,atol=0)


def test_component_order_and_nonexact_accepted_sum():
    d=raw(); d['components'].reverse()
    C=np.array([0.,0.01]); mask=np.array([False,False])
    a=results.convert_mixture(snapshot(),C,mask); b=results.convert_mixture(d,C,mask)
    for c,e in zip(a.components,b.components):
        assert c.component_id==e.component_id
        np.testing.assert_array_equal(c.values.ppmv,e.values.ppmv)
    d=raw();d['components'][0]['mole_fraction']+=1e-7
    d['regime_assessment']=derive_regime_assessment(d['components'],298.15,101325.).model_dump(mode='json')
    r=results.convert_mixture(d,C,mask)
    assert r.mole_fraction_sum>1
    assert sum(c.mole_fraction for c in r.components)>1  # no normalization
    assert next(c for c in r.closure_checks if c.name=='component_ppmv_sum').max_absolute_error>0


def test_zero_underflow_and_immutable_arrays():
    C=np.array([0.,0.,np.nextafter(0.,1.),1e-310])
    mask=np.array([False,True,False,False])
    r=results.convert_mixture(snapshot(),C,mask)
    np.testing.assert_array_equal(r.numerical_underflow,mask)
    for c in r.components:
        for arr in (c.values.kg_m3,c.values.mg_m3,c.values.ppmv):
            assert np.all(arr[:2]==0); assert np.all(np.isfinite(arr)); assert np.all(arr>=0)
            with pytest.raises(ValueError):arr.setflags(write=True)
    assert sum(c.conversion_underflow_count for c in r.components)>0


@pytest.mark.parametrize('invalid',[float('nan'),float('inf'),-float('inf'),-1.])
def test_invalid_result_values_fail(invalid):
    with pytest.raises(results.DynamicRunError):results.convert_mixture(snapshot(),np.array([invalid]),np.array([False]))


@pytest.mark.parametrize('invalid',[np.array([True]),np.array(['1']),np.array([1]),[1.],np.array([])])
def test_invalid_result_array_type(invalid):
    with pytest.raises(results.DynamicRunError):results.convert_mixture(snapshot(),invalid,np.array([False]))


@pytest.mark.parametrize('invalid',[np.array([True]),np.array([0]),np.array([[False]])])
def test_invalid_underflow_mask(invalid):
    with pytest.raises(results.DynamicRunError):results.convert_mixture(snapshot(),np.array([1.]),invalid)


def test_conversion_overflow_fails():
    with pytest.raises(results.DynamicRunError):results.convert_mixture(snapshot(),np.array([1e308]),np.array([False]))


def test_receptors_grid_exact_and_non_grid_independent(frames):
    data=snapshot()
    slices=tuple(run.iter_receptor_time_series(data))
    for s in slices:
        for j,r in enumerate(s.receptors):
            point=np.array([[r.global_x_m,r.global_y_m,r.evaluation_height_m]])
            values=[single_puff.evaluate_single_puff_points(data,p,s.output_time_s,point).mixture_kg_m3[0]
                    for p in times.iter_released_segments(data,s.output_time_s)]
            assert s.concentrations.mixture.kg_m3[j]==pytest.approx(math.fsum(values),rel=3e-16,abs=0)
            if r.receptor_id=='grid':
                f=next(a for a in frames if a.output_time_s==s.output_time_s and a.evaluation_height_m==0)
                where=(f.x_global_m==r.global_x_m)&(f.y_global_m==r.global_y_m)
                assert s.concentrations.mixture.kg_m3[j]==f.concentrations.mixture.kg_m3[where][0]
    assert slices[0].value_status==('exact_zero_before_release',)*2
    assert slices[-1].total_released_mass_kg==0.0007
    # Not nearest node: a changed exact receptor has a changed concentration.
    a=run.evaluate_receptors_at_time(data,12.)
    r=a.receptors[0]
    nearest=np.array([[30.,25.,r.evaluation_height_m]])
    nearest_value=math.fsum(single_puff.evaluate_single_puff_points(data,p,12.,nearest).mixture_kg_m3[0]
        for p in times.iter_released_segments(data,12.))
    assert a.concentrations.mixture.kg_m3[0]!=nearest_value


def test_receptor_empty_and_query_order():
    assert run.evaluate_receptors_at_time(snapshot(fixed_receptors=[]),9.).concentrations is None
    data=snapshot()
    a={t:run.evaluate_receptors_at_time(data,t) for t in (6.,9.,12.,20.)}
    for t in (20.,6.,12.,9.):
        np.testing.assert_array_equal(a[t].concentrations.mixture.kg_m3,run.evaluate_receptors_at_time(data,t).concentrations.mixture.kg_m3)


@pytest.mark.parametrize('bad',[float('nan'),float('inf'),-float('inf'),True,False,'9',None,-1.,21.])
def test_invalid_receptor_queries(bad):
    with pytest.raises((ValueError,TypeError)):run.evaluate_receptors_at_time(snapshot(),bad)


@pytest.mark.parametrize('path',['frames','receptors','conversion','collection'])
@pytest.mark.parametrize('bad',['nan_mass','duplicate','fraction','bad_receptor','bad_pressure'])
def test_all_public_paths_revalidate(path,bad):
    d=raw()
    if bad=='nan_mass':d['components'][0]['molar_mass_kg_mol']=float('nan')
    elif bad=='duplicate':d['components'].append(d['components'][0].copy())
    elif bad=='fraction':d['components'][0]['mole_fraction']=0.2
    elif bad=='bad_receptor':d['fixed_receptors'][0]['global_x_m']=float('inf')
    else:d['ambient_pressure_pa']=True
    with pytest.raises((ValueError,TypeError)):
        if path=='frames':run.iter_dynamic_frames(d)
        elif path=='receptors':run.iter_receptor_time_series(d)
        elif path=='conversion':results.convert_mixture(d,np.array([1.]),np.array([False]))
        else:run.collect_dynamic_frames(d,max_frames=20,max_concentration_values=100000)


def test_tampered_object_rejected():
    s=snapshot();object.__setattr__(s,'ambient_temperature_k',float('nan'))
    with pytest.raises(ValueError):run.iter_dynamic_frames(s)
    with pytest.raises(ValueError):run.evaluate_receptors_at_time(s,9.)


@pytest.mark.parametrize('layout',['C','F','transpose','reverse'])
def test_exact_tie_xy_independent_of_storage(layout):
    X=np.array([[20.,10.],[20.,10.]])
    Y=np.array([[5.,5.],[-5.,-5.]])
    C=np.ones((2,2))
    if layout=='F':C,X,Y=(np.asfortranarray(a) for a in (C,X,Y))
    if layout=='transpose':C,X,Y=(a.T for a in (C,X,Y))
    if layout=='reverse':C,X,Y=(a[::-1,::-1] for a in (C,X,Y))
    p=results.select_sampled_peak(C,X,Y,time_s=6.,height_index=0,height_m=0.)
    assert (p.global_x_m,p.global_y_m)==(10.,-5.)
    assert C[p.grid_i,p.grid_j]==p.value


def test_near_tie_larger_value_always_wins():
    C=np.array([[1.,np.nextafter(1.,2.)]])
    p=results.select_sampled_peak(C,np.array([[0.,100.]]),np.array([[0.,0.]]),time_s=0.,height_index=0,height_m=0.)
    assert p.global_x_m==100.
    a=replace(p,output_time_s=0.,value=1.)
    b=replace(p,output_time_s=20.)
    assert min((a,b),key=results.peak_order)==b


@pytest.mark.parametrize('priority',['time','height','x','y'])
def test_global_tie_priority(priority):
    a=results.SampledPeak(1.,'kg/m3','mixture',None,10.,0,3.,10.,10.,0,0)
    changes={'time':dict(output_time_s=9.,evaluation_height_m=100.),
             'height':dict(evaluation_height_m=2.,global_x_m=100.),
             'x':dict(global_x_m=9.,global_y_m=100.),'y':dict(global_y_m=9.)}
    b=replace(a,**changes[priority])
    assert min((a,b),key=results.peak_order)==b
    assert min((b,a),key=results.peak_order)==b


def test_collection_stream_maximum_independent_scan(frames):
    c=run.collect_dynamic_frames(snapshot(),max_frames=12,max_concentration_values=100000)
    assert len(c.frames)==12
    for f,g in zip(c.frames,frames):np.testing.assert_array_equal(f.concentrations.mixture.kg_m3,g.concentrations.mixture.kg_m3)
    for peak in c.sampled_peaks:
        entries=[]
        for f in c.frames:
            group=f.concentrations.mixture if peak.scope=='mixture' else next(a.values for a in f.concentrations.components if a.component_id==peak.species_id)
            values={'kg/m3':group.kg_m3,'mg/m3':group.mg_m3,'ppmv':group.ppmv}[peak.unit]
            for i,j in np.ndindex(values.shape):
                entries.append((-values[i,j],f.output_time_s,f.evaluation_height_m,f.x_global_m[i,j],f.y_global_m[i,j]))
        expected=min(entries)
        assert (-peak.value,peak.output_time_s,peak.evaluation_height_m,peak.global_x_m,peak.global_y_m)==expected


def test_collection_all_zero_tie_height_order():
    # Extreme separation in z creates natural underflow, not an imposed cutoff.
    # Keep source XY inside the domain as the contract requires.
    kw=dict(source_height_m=1e6)
    a=run.collect_dynamic_frames(snapshot(**kw,eval_heights_m=[3.,0.]),max_frames=12,max_concentration_values=100000)
    b=run.collect_dynamic_frames(snapshot(**kw,eval_heights_m=[0.,3.]),max_frames=12,max_concentration_values=100000)
    for p,q in zip(a.sampled_peaks,b.sampled_peaks):
        assert (p.value,p.output_time_s,p.evaluation_height_m,p.global_x_m,p.global_y_m)==(0,0,0,-10.,-25.)
        assert results.peak_order(p)==results.peak_order(q)
    assert a.frames[-1].numerical_underflow.all()
    assert not a.frames[0].numerical_underflow.any()


def test_lazy_calls_and_budget_preflight(monkeypatch):
    original=single_time.evaluate_single_time_field
    calls=[]
    def observe(*args,**kwargs):calls.append(args[1]);return original(*args,**kwargs)
    monkeypatch.setattr(single_time,'evaluate_single_time_field',observe)
    it=run.iter_dynamic_frames(snapshot())
    assert calls==[]
    next(it);assert calls==[0.]
    for kwargs in (dict(max_frames=1,max_concentration_values=100000),dict(max_frames=12,max_concentration_values=1)):
        with pytest.raises(results.DynamicRunError):run.collect_dynamic_frames(snapshot(),**kwargs)
    assert calls==[0.]


@pytest.mark.parametrize('bad',[True,False,0,-1,1.,'12',None])
def test_explicit_collection_budget_types(bad):
    with pytest.raises(results.DynamicRunError):run.collect_dynamic_frames(snapshot(),max_frames=bad,max_concentration_values=100000)


def test_no_hidden_budget_defaults():
    with pytest.raises(TypeError):run.collect_dynamic_frames(snapshot())


def test_invalid_contribution_cannot_enter_receptor_results(monkeypatch):
    original=single_puff.evaluate_single_puff_points
    def bad(*args,**kwargs):
        r=original(*args,**kwargs)
        return replace(r,mixture_kg_m3=np.full_like(r.mixture_kg_m3,float('nan')))
    monkeypatch.setattr(single_puff,'evaluate_single_puff_points',bad)
    with pytest.raises(results.DynamicRunError):run.evaluate_receptors_at_time(snapshot(),9.)
