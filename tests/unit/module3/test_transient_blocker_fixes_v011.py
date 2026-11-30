"""V36 adversarial regression; independent fixed V35 expectations."""
import json, math, csv, tracemalloc
from pathlib import Path
from uuid import uuid4
import numpy as np
import pytest
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot as S
from modules.module3_dispersion.gaussian_transient_plume import single_time as st
from modules.module3_dispersion.gaussian_transient_plume import dynamic_runner as dr
from modules.module3_dispersion.gaussian_transient_plume import controlled_export as ce
from modules.module3_dispersion.gaussian_transient_plume import resource_precheck as rp
from modules.module3_dispersion.gaussian_transient_plume import component_conversion as cc
from modules.module3_dispersion.gaussian_transient_plume.results import ValueStatus
from modules.module3_dispersion.gaussian_transient_plume.dynamic_results import NumericalResultError

ROOT=Path(__file__).resolve().parents[4]
V34=ROOT/'04_计算与测试结果/34_高斯有限持续烟羽资源导出与内部验收_V0.1'
V35=ROOT/'04_计算与测试结果/35_高斯有限持续烟羽动态分支独立审查_V0.1'
OUT=ROOT/'04_计算与测试结果/36_高斯有限持续烟羽独立审查阻断修复_V0.1.1/test_runs'

def data(**kw):
    raw=json.loads((V34/'验收输入快照.json').read_text(encoding='utf-8'))
    raw.update(explicit_output_times_s=[10.],grid_dx_m=40.,grid_dy_m=40.)
    raw.update(kw);return S.model_validate(raw)
def budget(**kw):
    raw=json.loads((V34/'外部资源预算.json').read_text(encoding='utf-8'));raw.update(kw)
    return rp.ResourceBudget(**raw)
def request(**kw):
    r=dict(request_schema_version=ce.EXPORT_REQUEST_SCHEMA_VERSION,run_id='v36-'+uuid4().hex,
        output_times_s=[10.],evaluation_heights_m=[0.],species_ids=['mixture'],units=['kg_m3'],
        export_concentration_matrices=True,export_state_matrices=True,export_coordinate_matrices=True,
        export_receptor_time_series=False,export_summary=True,export_long_table=False)
    r.update(kw);return ce.ExportRequest(**r)
def export(d=None,r=None,b=None):
    return ce.run_controlled_export(d or data(),export_request=r or request(),resource_budget=b or budget(),output_root=OUT)

def test_all_432_v35_binary_boundary_vectors():
    rows=json.loads((V35/'传播边界独立复核.json').read_text(encoding='utf-8'))['cases']
    assert len(rows)==432
    for row in rows:
        ux,uy=row['wind'];codes=['light_gas_buoyancy_not_modeled','longitudinal_dispersion_not_modeled']
        if math.hypot(ux,uy)<.5:codes.append('low_wind_warning')
        d=data(wind_x_m_s=ux,wind_y_m_s=uy,confirmed_warning_codes=codes)
        p=st.evaluate_transient_plume_point(d,query_time_s=row['t'],global_x_m=row['X'],global_y_m=row['Y'],evaluation_height_m=0.)
        assert p.propagation_state.value==row['expected'],row

@pytest.mark.parametrize('t',[20.,35.,1e9])
def test_boundary_scalar_batch_exact_reference(t):
    from fractions import Fraction as F
    d=data(wind_x_m_s=.1,wind_y_m_s=0.,calculation_end_time_s=max(35.,t),confirmed_warning_codes=['light_gas_buoyancy_not_modeled','longitudinal_dispersion_not_modeled','low_wind_warning'])
    edge=10+.1*(t-5);xs=[math.nextafter(edge,-math.inf),edge,math.nextafter(edge,math.inf)]
    r=st.evaluate_transient_plume_points(d,query_time_s=t,global_x_m=xs,global_y_m=[-5.]*3,evaluation_height_m=0.)
    for i,x in enumerate(xs):
        tau=F(t)-(F(x)-F(10))/F(.1)
        active=F(5)<=tau<F(20)
        assert (r.propagation_state[i].value=='release_stopped_but_plume_present')==active
        p=st.evaluate_transient_plume_point(d,query_time_s=t,global_x_m=x,global_y_m=-5.,evaluation_height_m=0.)
        assert p.propagation_state==r.propagation_state[i]

@pytest.mark.parametrize('concentration',[1e308,1e305,1.7e302])
def test_finite_conversion_overflow_structured(concentration):
    with pytest.raises(NumericalResultError) as e:
        cc.convert_mixture_concentrations(data(),mixture_kg_m3=[concentration],value_status=[ValueStatus.COMPUTED],output_time_s=10.,evaluation_height_m=0.,global_x_m=[20.],global_y_m=[10.])
    assert e.value.issue['code']=='numerical_error'
    assert e.value.issue['global_x_m']==20.

@pytest.mark.parametrize('status',[ValueStatus.NOT_COMPUTABLE,ValueStatus.CALCULATION_FAILED])
def test_nan_off_source_rejected(status):
    with pytest.raises(NumericalResultError):
        cc.convert_mixture_concentrations(data(),mixture_kg_m3=[math.nan],value_status=[status],global_x_m=[20.],global_y_m=[10.])

def test_numerical_error_export_never_success():
    d=data(release_rate_kg_s=1e308,source_height_m=0.,source_x_m=0.,source_y_m=0.,release_start_time_s=0.,release_end_time_s=.001,calculation_end_time_s=.01,explicit_output_times_s=[.0001],eval_heights_m=[0.],fixed_receptors=[],domain_x_min_m=-1e-6,domain_x_max_m=1e-6,domain_y_min_m=-1e-6,domain_y_max_m=1e-6,grid_dx_m=1e-6,grid_dy_m=1e-6)
    o=export(d,request(output_times_s=[.0001]))
    assert o.run_status=='failed' and o.success_directory is None
    # V38 validates the entire stream before the first artifact write.
    assert o.failed_directory is None and o.result_directories_created == 0
    assert o.error['code']=='numerical_error'

@pytest.mark.parametrize('b',[None,'small'])
def test_time_count_blocks_before_schedule_calculation_or_directory(monkeypatch,b):
    d=data(explicit_output_times_s=None) if False else data()
    raw=d.model_dump();raw.pop('explicit_output_times_s');raw['output_interval_s']=1e-7;d=S.model_validate(raw)
    def forbidden(*a,**kw):raise AssertionError('precheck ordering violation')
    monkeypatch.setattr(rp,'derive_output_times',forbidden)
    monkeypatch.setattr(ce,'derive_output_times',forbidden)
    monkeypatch.setattr(ce,'iter_transient_plume_frames',forbidden)
    monkeypatch.setattr(ce.Path,'mkdir',forbidden)
    o=ce.run_controlled_export(d,export_request=request(),resource_budget=None if b is None else budget(max_output_times=1),output_root=OUT)
    assert o.run_status=='blocked'

@pytest.mark.parametrize('step',[40.,10.])
def test_memory_and_actual_file_bytes_under_published_bounds(step):
    d=data(grid_dx_m=step,grid_dy_m=step);r=request(export_long_table=True,export_receptor_time_series=True)
    estimate=rp.estimate_resources(d,r)
    tracemalloc.start();o=export(d,r);_,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    assert o.run_status=='success',o.message
    size=sum(p.stat().st_size for p in Path(o.success_directory).iterdir())
    assert size<=estimate.estimated_output_bytes
    assert peak<=estimate.streaming_working_set_bytes
    assert estimate.memory_safety_factor==4

def test_long_text_not_assumed_fixed_size():
    d=data(snapshot_id='x'*200000);r=request(export_concentration_matrices=False,export_coordinate_matrices=False,export_state_matrices=False)
    o=export(d,r,budget(max_estimated_output_bytes=131072))
    assert o.run_status=='blocked'

@pytest.mark.parametrize('fault',['missing','extra','plan','hash'])
def test_manifest_three_way_plan_faults(monkeypatch,fault):
    original=ce._write_manifest
    def inject(staging):
        if fault=='missing':next(staging.glob('concentration_*')).rename(staging.parent/('moved-'+uuid4().hex+'.csv'))
        if fault=='extra':(staging/'unrequested.txt').write_text('extra')
        if fault=='plan':(staging/'expected_artifacts.json').write_text('[]')
        original(staging)
        if fault=='hash':next(staging.glob('concentration_*')).write_text('changed')
    monkeypatch.setattr(ce,'_write_manifest',inject)
    o=export();assert o.run_status=='failed' and o.success_directory is None

@pytest.mark.parametrize('selected',[[2.],[3.,1.],[0.,3.],[3.,2.,1.,0.]])
def test_subset_original_height_keys_preserved(selected):
    d=data(eval_heights_m=[0.,1.,2.,3.]);r=request(evaluation_heights_m=selected,export_long_table=True,species_ids=['CH4','H2S'],units=['kg_m3','mg_m3','ppmv'])
    o=export(d,r);assert o.run_status=='success',o.message
    p=Path(o.success_directory);rows=list(csv.DictReader((p/'long_table.csv').open(encoding='utf-8')))
    assert all(int(row['height_index'])==int(float(row['evaluation_height_m'])) for row in rows)
    saved=json.loads((p/'input_snapshot.json').read_text(encoding='utf-8'));assert saved==d.model_dump(mode='json')
    summary=json.loads((p/'run_summary.json').read_text(encoding='utf-8'))
    assert all(f['evaluation_height_index']==int(f['evaluation_height_m']) for f in summary['exported_frames'])
    for h in selected:assert list(p.glob(f'concentration_t0000_h{int(h):03d}_*'))

@pytest.mark.parametrize('b',[None,True,'forged'])
def test_collect_without_real_budget_never_calculates(monkeypatch,b):
    monkeypatch.setattr(dr,'iter_transient_plume_frames',lambda *a:pytest.fail('calculation reached'))
    with pytest.raises((ValueError,TypeError)):
        dr.collect_transient_plume_run(data(),max_frames=10,max_concentration_values=100000,resource_budget=b)

def test_collect_rechecks_changed_policy_not_old_pass():
    d=data();r=request();old=rp.precheck_resources(d,r,budget());assert old.allowed
    with pytest.raises(ValueError):
        dr.collect_transient_plume_run(d,max_frames=10,max_concentration_values=100000,resource_budget=budget(max_grid_points=1))
    result=dr.collect_transient_plume_run(d,max_frames=10,max_concentration_values=100000,resource_budget=budget())
    assert result.summary.resource_budget_status=='pass'

def test_changed_selection_rechecks_no_stale_export_pass():
    d=data();r=request();assert rp.precheck_resources(d,r,budget(max_selected_output_files=20)).allowed
    r=r.model_copy(update={'evaluation_heights_m':[0.,3.],'species_ids':['mixture','CH4','H2S'],'units':['kg_m3','mg_m3','ppmv']})
    assert export(d,r,budget(max_selected_output_files=20)).run_status=='blocked'

def test_huge_time_count_collect_no_materialization(monkeypatch):
    raw=data().model_dump();raw.pop('explicit_output_times_s');raw['output_interval_s']=1e-7
    d=S.model_validate(raw)
    monkeypatch.setattr(dr,'iter_output_times',lambda *a:pytest.fail('too early'))
    with pytest.raises(ValueError):
        dr.collect_transient_plume_run(d,max_frames=10**10,max_concentration_values=10**12,resource_budget=budget())

def test_boundary_receptor_export_uses_correct_state():
    d=data(wind_x_m_s=.1,wind_y_m_s=0.,explicit_output_times_s=[20.],confirmed_warning_codes=['light_gas_buoyancy_not_modeled','longitudinal_dispersion_not_modeled','low_wind_warning'],fixed_receptors=[dict(receptor_id='edge',receptor_name='edge',global_x_m=11.5,global_y_m=-5.,evaluation_height_m=0.)])
    o=export(d,request(output_times_s=[20.],export_receptor_time_series=True));assert o.run_status=='success'
    row=next(csv.DictReader((Path(o.success_directory)/'receptor_time_series.csv').open(encoding='utf-8')))
    assert row['propagation_state']=='release_stopped_but_plume_present'

def test_numerical_invalid_maximum_never_ignored():
    from modules.module3_dispersion.gaussian_transient_plume.results import PropagationState
    for invalid in [math.inf,-math.inf,-1.,math.nan]:
        with pytest.raises(NumericalResultError):
            dr.select_frame_sampled_maximum(values=[[invalid]],species_id='mixture',quantity='mass_concentration',unit='kg/m3',output_time_s=10.,evaluation_height_index=0,evaluation_height_m=0.,global_x_m=[[10.]],global_y_m=[[10.]],propagation_state=[[PropagationState.ACTIVE_PLUME]],value_status=[[ValueStatus.COMPUTED]])

def test_budget_block_precedes_existing_run_id(monkeypatch):
    monkeypatch.setattr(ce.Path,'exists',lambda *a:pytest.fail('filesystem consulted before budget'))
    # resolve() on Windows may consult stat, but run_id existence must not.
    o=ce.run_controlled_export(data(),export_request=request(),resource_budget=budget(max_grid_points=1),output_root=OUT)
    assert o.run_status=='blocked'

def test_common_height_full_and_subset_bitwise():
    d=data(eval_heights_m=[0.,1.,2.,3.]);full=export(d,request(evaluation_heights_m=[0.,1.,2.,3.]));sub=export(d,request(evaluation_heights_m=[2.]))
    assert full.run_status==sub.run_status=='success'
    a=Path(full.success_directory)/'concentration_t0000_h002_s000_u00.csv'
    b=Path(sub.success_directory)/a.name
    assert a.read_bytes()==b.read_bytes()

def test_exception_before_write_does_not_create_success(monkeypatch):
    monkeypatch.setattr(ce,'_write_numeric_matrix',lambda *a:(_ for _ in ()).throw(OSError('injected write failure')))
    o=export();assert o.run_status=='failed' and o.success_directory is None
