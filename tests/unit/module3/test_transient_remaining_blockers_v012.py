"""B01/B02 fixed counterexamples and independent fault injections (V38)."""
from dataclasses import replace
from pathlib import Path
from uuid import uuid4
import csv,json,math
import numpy as np
import pytest
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot as S
from modules.module3_dispersion.gaussian_transient_plume import propagation as p
from modules.module3_dispersion.gaussian_transient_plume import single_time as st
from modules.module3_dispersion.gaussian_transient_plume import dynamic_runner as dr
from modules.module3_dispersion.gaussian_transient_plume import controlled_export as ce
from modules.module3_dispersion.gaussian_transient_plume import resource_precheck as rp
from modules.module3_dispersion.gaussian_transient_plume.result_validation import validated_frame
from modules.module3_dispersion.gaussian_transient_plume.results import PropagationState as PS, ValueStatus as VS
ROOT=Path(__file__).resolve().parents[4]
V34=next((ROOT/'04_计算与测试结果').glob('34_*'))
OUT=ROOT/'04_计算与测试结果/38_高斯有限持续烟羽剩余阻断修复_V0.1.2/test_runs'
def data(**kw):
    raw=json.loads((V34/'验收输入快照.json').read_text(encoding='utf-8'))
    raw.update(explicit_output_times_s=[10.],grid_dx_m=40.,grid_dy_m=40.);raw.update(kw)
    return S.model_validate(raw)
def budget():return rp.ResourceBudget(**json.loads((V34/'外部资源预算.json').read_text(encoding='utf-8')))
def request(d,**kw):
    raw=dict(request_schema_version=ce.EXPORT_REQUEST_SCHEMA_VERSION,run_id='v38-'+uuid4().hex,
        output_times_s=list(d.explicit_output_times_s),evaluation_heights_m=list(d.eval_heights_m),species_ids=['mixture','CH4','H2S'],units=['kg_m3','mg_m3','ppmv'],export_concentration_matrices=True,export_state_matrices=True,export_coordinate_matrices=True,export_receptor_time_series=True,export_summary=True,export_long_table=True)
    raw.update(kw);return ce.ExportRequest(**raw)
def export(d,r=None):return ce.run_controlled_export(d,export_request=r or request(d),resource_budget=budget(),output_root=OUT)
def changed(a,idx,v):
    x=np.array(a,copy=True);x[idx]=v;return x
def active_index(frame):return next(i for i in np.ndindex(frame.field.mixture_kg_m3.shape) if frame.field.value_status[i] is VS.COMPUTED)

@pytest.mark.parametrize('start,end,t,X,sx',[(0.,.1,1e16,5e16,0.),(5.,math.nextafter(5.,math.inf),20.,85.,10.)])
def test_v37_exact_region_nonempty(start,end,t,X,sx):
    d=data(wind_x_m_s=5.,wind_y_m_s=0.,source_x_m=sx,release_start_time_s=start,release_end_time_s=end,calculation_end_time_s=max(35.,t),explicit_output_times_s=[t])
    e=p.propagation_envelope(d,t)
    q=st.evaluate_transient_plume_point(d,query_time_s=t,global_x_m=X,global_y_m=-5.,evaluation_height_m=0.)
    assert e.active_region_empty is False
    assert e.active_lower_downwind_m is not None and e.active_upper_downwind_m is not None
    assert q.propagation_state is PS.RELEASE_STOPPED_BUT_PLUME_PRESENT
    assert q.evaluation_statistics['active_point_count']==1 and q.mixture_kg_m3>0
    with pytest.raises(ValueError):p.classify_propagation_state(downwind_x_m=q.downwind_x_m,envelope=e)

@pytest.mark.parametrize('t',[0.,5.,10.,20.,35.])
def test_summary_state_counts_independent_of_concentration(t):
    d=data(explicit_output_times_s=[t],eval_heights_m=[8.,0.,4.5,1.25])
    frames=list(dr.iter_transient_plume_frames(d))
    run=dr.collect_transient_plume_run(d,max_frames=10,max_concentration_values=100000,resource_budget=budget())
    expected=0
    for f,c in zip(frames,run.frames):
        count=sum(s in (PS.ACTIVE_PLUME,PS.RELEASE_STOPPED_BUT_PLUME_PRESENT) for s in f.field.propagation_state.flat)
        assert f.evaluation_statistics['active_point_count']==count
        assert f.evaluation_statistics==c.evaluation_statistics
        assert sum(f.field.state_counts.values())==f.field.mixture_kg_m3.size
        assert not (count and f.field.envelope.active_region_empty)
        expected+=count
    assert run.summary.evaluation_statistics['active_point_count']==expected

def test_zero_underflow_is_active_source_nan_is_not():
    d=data(wind_x_m_s=5.,wind_y_m_s=0.)
    r=st.evaluate_transient_plume_points(d,query_time_s=10.,global_x_m=[20.,10.],global_y_m=[1e10,-5.],evaluation_height_m=0.)
    assert r.mixture_kg_m3[0]==0 and r.value_status[0] is VS.NATURAL_UNDERFLOW
    assert math.isnan(r.mixture_kg_m3[1])
    assert r.evaluation_statistics['active_point_count']==1

def test_grid_empty_and_continuous_region_nonempty_are_distinct():
    d=data(wind_x_m_s=5.,wind_y_m_s=0.)
    r=st.evaluate_transient_plume_points(d,query_time_s=10.,global_x_m=[1000.],global_y_m=[0.],evaluation_height_m=0.)
    assert r.evaluation_statistics['evaluation_set_empty']
    assert not r.envelope.active_region_empty

def test_one_active_grid_point_and_different_receptors():
    d=data(wind_x_m_s=5.,wind_y_m_s=0.,domain_x_min_m=10.,domain_x_max_m=30.,grid_dx_m=10.,domain_y_min_m=-5.,domain_y_max_m=-4.,grid_dy_m=2.,explicit_output_times_s=[7.],fixed_receptors=[dict(receptor_id='source',receptor_name='source',global_x_m=10.,global_y_m=-5.,evaluation_height_m=0.)])
    f=st.evaluate_transient_plume_field(d,query_time_s=7.,evaluation_height_m=0.)
    assert f.evaluation_statistics['active_point_count']==1
    assert not f.evaluation_statistics['evaluation_set_empty']
    assert f.near_source_warning[0,1]
    assert sum(r.evaluation_statistics['active_point_count'] for r in dr.evaluate_converted_receptors_at_time(d,query_time_s=7.)) !=1

def corrupt(frame,kind):
    i=active_index(frame);field=frame.field;c=frame.concentrations
    if kind in ('nan_mix','negative_mix','inf_mix','minusinf_mix'):
        v={'nan_mix':math.nan,'negative_mix':-1.,'inf_mix':math.inf,'minusinf_mix':-math.inf}[kind]
        return replace(frame,concentrations=replace(c,mixture=replace(c.mixture,kg_m3=changed(c.mixture.kg_m3,i,v))))
    if kind in ('nan_component','negative_component','bad_unit'):
        a=c.components[0];u='ppmv' if kind=='bad_unit' else 'kg_m3';v=math.nan if kind=='nan_component' else -1.
        a=replace(a,concentration=replace(a.concentration,**{u:changed(getattr(a.concentration,u),i,v)}))
        return replace(frame,concentrations=replace(c,components=(a,)+c.components[1:]))
    if kind=='source_zero':
        i=next(j for j in np.ndindex(field.mixture_kg_m3.shape) if field.value_status[j] is VS.NOT_COMPUTABLE)
        return replace(frame,field=replace(field,mixture_kg_m3=changed(field.mixture_kg_m3,i,0.)))
    if kind=='offsource_nan_field':return replace(frame,field=replace(field,mixture_kg_m3=changed(field.mixture_kg_m3,i,math.nan)))
    if kind=='fake_source_state':return replace(frame,field=replace(field,propagation_state=changed(field.propagation_state,i,PS.UPWIND_OR_SOURCE_ZONE)))
    if kind=='count':return replace(frame,field=replace(field,state_counts={'plume_passed':field.mixture_kg_m3.size}))
    if kind=='empty':return replace(frame,field=replace(field,envelope=replace(field.envelope,active_region_empty=True)))
    if kind=='near_type':return replace(frame,field=replace(field,near_source_warning=field.near_source_warning.astype(int)))
    if kind=='coordinate_inf':return replace(frame,field=replace(field,global_x_m=changed(field.global_x_m,i,math.inf)))
    if kind=='shape':return replace(frame,field=replace(field,global_y_m=field.global_y_m[:1]))
    if kind=='time':return replace(frame,output_time_s=20.)
    if kind=='height':return replace(frame,evaluation_height_index=1)
    if kind=='closure_nan':return replace(frame,concentrations=replace(c,mass_closure=replace(c.mass_closure,max_absolute_error=math.nan)))
    if kind in ('max_nan','max_inf'):
        return replace(frame,sampled_maxima=(replace(frame.sampled_maxima[0],value=math.nan if kind=='max_nan' else math.inf),)+frame.sampled_maxima[1:])
    raise AssertionError(kind)

@pytest.mark.parametrize('kind',['nan_mix','negative_mix','inf_mix','minusinf_mix','nan_component','negative_component','bad_unit','source_zero','offsource_nan_field','fake_source_state','count','empty','near_type','coordinate_inf','shape','time','height','closure_nan','max_nan','max_inf'])
def test_untrusted_frame_fails_before_any_write(monkeypatch,kind):
    d=data(domain_x_min_m=-30.,domain_x_max_m=50.,domain_y_min_m=-45.,domain_y_max_m=35.)
    frames=list(dr.iter_transient_plume_frames(d));frames[0]=corrupt(frames[0],kind)
    monkeypatch.setattr(ce,'iter_transient_plume_frames',lambda _:iter(frames))
    calls=[]
    monkeypatch.setattr(ce.Path,'mkdir',lambda *a,**k:calls.append('mkdir'))
    monkeypatch.setattr(ce,'_write_json',lambda *a,**k:calls.append('write'))
    o=export(d)
    assert o.run_status=='failed' and not calls
    assert o.success_directory is None and o.failed_directory is None
    assert o.result_directories_created==0 and o.error is not None

@pytest.mark.parametrize('kind',['nan','negative','state','long','summary','component','unit'])
def test_written_payload_faults_before_manifest_never_succeed(monkeypatch,kind):
    original=ce._write_manifest
    def injected(path):
        if kind=='state':
            f=next(path.glob('state_*'));f.write_text(f.read_text().replace('active_plume','plume_passed'),encoding='utf-8')
        elif kind=='long':
            f=path/'long_table.csv';rows=list(csv.reader(f.open(encoding='utf-8')));rows[1][11]='-1';
            with f.open('w',encoding='utf-8',newline='') as h:csv.writer(h,lineterminator='\n').writerows(rows)
        elif kind=='summary':
            f=path/'run_summary.json';j=json.loads(f.read_text(encoding='utf-8'));j['exported_frames'][0]['evaluation_statistics']['active_point_count']=999;f.write_text(json.dumps(j),encoding='utf-8')
        else:
            pattern='concentration_*_s001_*' if kind=='component' else 'concentration_*_u02*' if kind=='unit' else 'concentration_*'
            f=next(path.glob(pattern));rows=list(csv.reader(f.open(encoding='utf-8')));rows[0][0]='' if kind=='nan' else '-1'
            with f.open('w',encoding='utf-8',newline='') as h:csv.writer(h,lineterminator='\n').writerows(rows)
        original(path)  # malicious data obtains a fresh internally correct SHA
    monkeypatch.setattr(ce,'_write_manifest',injected)
    o=export(data());assert o.run_status=='failed' and o.success_directory is None
    assert not (Path(o.failed_directory)/'sha256_manifest.txt').exists()

def test_valid_source_nan_roundtrip_and_height_subset():
    d=data(eval_heights_m=[0.,1.25,4.5,8.],domain_x_min_m=-30.,domain_x_max_m=50.,domain_y_min_m=-45.,domain_y_max_m=35.)
    o=export(d,request(d,evaluation_heights_m=[8.,1.25]))
    assert o.run_status=='success',o.message
    p=Path(o.success_directory);j=json.loads((p/'run_summary.json').read_text(encoding='utf-8'))
    assert [f['evaluation_height_index'] for f in j['exported_frames']]==[1,3]
    assert all(f['evaluation_statistics']['active_point_count']>0 for f in j['exported_frames'])
    rows=list(csv.DictReader((p/'long_table.csv').open(encoding='utf-8')))
    assert any(r['value']=='' and r['value_status']=='not_computable' for r in rows)

def test_payload_changed_between_validation_and_write(monkeypatch):
    d=data();source=list(dr.iter_transient_plume_frames(d));calls=0
    def stream(_):
        nonlocal calls
        calls+=1
        return iter(source if calls==1 else [corrupt(source[0],'negative_mix'),source[1]])
    monkeypatch.setattr(ce,'iter_transient_plume_frames',stream)
    o=export(d);assert o.run_status=='failed' and o.success_directory is None

def test_collect_validates_corrupt_iterator(monkeypatch):
    d=data();frames=list(dr.iter_transient_plume_frames(d));frames[0]=corrupt(frames[0],'empty')
    monkeypatch.setattr(dr,'iter_transient_plume_frames',lambda _:iter(frames))
    with pytest.raises(ValueError):dr.collect_transient_plume_run(d,max_frames=10,max_concentration_values=100000,resource_budget=budget())

def test_state_matrix_from_other_time_is_rejected():
    d=data(explicit_output_times_s=[0.,10.]);frames=list(dr.iter_transient_plume_frames(d))
    bad=replace(frames[2],field=replace(frames[2].field,propagation_state=frames[0].field.propagation_state))
    with pytest.raises(ValueError):validated_frame(d,bad,10.,0)


def test_only_one_time_has_an_active_receptor():
    d=data(wind_x_m_s=5.,wind_y_m_s=0.,explicit_output_times_s=[0.,10.,35.],
        fixed_receptors=[dict(receptor_id='p',receptor_name='p',global_x_m=20.,global_y_m=-5.,evaluation_height_m=0.)])
    records=list(dr.iter_transient_receptor_time_series(d))
    assert [r.evaluation_statistics['active_point_count'] for r in records]==[0,1,0]


def test_activity_is_height_independent_for_same_geometry():
    d=data(eval_heights_m=[8.,0.,4.5,1.25])
    frames=list(dr.iter_transient_plume_frames(d))
    assert all(np.array_equal(f.field.propagation_state,frames[0].field.propagation_state) for f in frames)
    # Route E cannot physically have only one active height at common (x,y,t).


@pytest.mark.parametrize('t,value',[(7.,math.nan),(math.nextafter(22.,-math.inf),-1.)])
def test_front_nan_and_back_negative_fail_closed(monkeypatch,t,value):
    d=data(wind_x_m_s=5.,wind_y_m_s=0.,domain_x_min_m=10.,domain_x_max_m=20.,
        domain_y_min_m=-5.,domain_y_max_m=-4.,grid_dx_m=10.,grid_dy_m=2.,explicit_output_times_s=[t])
    frames=list(dr.iter_transient_plume_frames(d));f=frames[0]
    frames[0]=replace(f,field=replace(f.field,mixture_kg_m3=changed(f.field.mixture_kg_m3,(0,1),value)))
    monkeypatch.setattr(ce,'iter_transient_plume_frames',lambda _:iter(frames))
    o=export(d);assert o.run_status=='failed' and o.result_directories_created==0


def test_collected_frame_tampering_rejected_by_export(monkeypatch):
    d=data();r=dr.collect_transient_plume_run(d,max_frames=10,max_concentration_values=100000,resource_budget=budget())
    frames=list(r.frames);frames[1]=corrupt(frames[1],'negative_component')
    monkeypatch.setattr(ce,'iter_transient_plume_frames',lambda _:iter(frames))
    o=export(d);assert o.run_status=='failed' and o.result_directories_created==0


def test_valid_underflow_export_stays_active():
    d=data(wind_x_m_s=5.,wind_y_m_s=0.,domain_x_min_m=10.,domain_x_max_m=20.,
        domain_y_min_m=-5.,domain_y_max_m=99995.,grid_dx_m=10.,grid_dy_m=1e5)
    o=export(d);assert o.run_status=='success',o.message
    summary=json.loads((Path(o.success_directory)/'run_summary.json').read_text(encoding='utf-8'))
    assert all(f['natural_underflow_count']==1 and f['evaluation_statistics']['active_point_count']==2 for f in summary['exported_frames'])


def test_schema_results_have_no_unvalidated_success_switches():
    import inspect
    assert not {'skip_validation','trusted_result','already_checked'} & set(inspect.signature(ce.run_controlled_export).parameters)
