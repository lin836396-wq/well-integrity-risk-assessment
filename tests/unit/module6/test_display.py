from dataclasses import replace
from pathlib import Path
import json
import csv
import ast
import math
import numpy as np
import pytest
from pydantic import ValidationError
from modules.module6_visualization import *
from modules.module6_visualization.adapters import digest
from modules.module6_visualization.contracts import Sample, TimeSample
def publication_path(kind):
    return Path(__file__).resolve().parents[4]/f'04_计算与测试结果/46_D09空间效应发布与真实联调_V0.1/samples/{kind}/publication_m4_effect_field_v1.0.json'

def threshold(unit='mg/m³',value=1.):
    return Threshold(threshold_id='reference',label='诊断参考线非伤害阈值',metric='H2S_concentration',unit=unit,value=value,
                     basis='仅单元测试参考，不是批准工程阈值',kind='reference',exposure_time_s=None,approved=False)

def steady_view(pair,unit='mg/m³',thresholds=()):
    s,r=pair
    return adapt_steady_h2s(r,s,input_bytes=s.model_dump_json().encode(),unit=unit,thresholds=thresholds)

@pytest.mark.parametrize('unit,field',[('kg/m³','kg_m3'),('mg/m³','mg_m3'),('ppmv','ppmv')])
def test_steady_exact_source_and_geometry(steady,unit,field):
    s,r=steady;before=digest(r);v=steady_view(steady,unit)
    a=getattr(r,'component_concentration_'+field)[r.component_ids.index('H2S')]
    assert [p.value for p in v.samples]==list(a.flat)
    x,y,b=plane_grid(v);assert b.shape==(21,41) and np.array_equal(b,a)
    assert digest(r)==before
    assert v.height_m==s.eval_height_m and v.trace.source_version==s.snapshot_id

def test_steady_unknown_mask_never_zero(steady):
    s,r=steady;flags=r.applicability_flag.copy();flags[3,4]='unknown'
    v=steady_view((s,replace(r,applicability_flag=flags)))
    assert v.samples[3*41+4].value is None and math.isnan(plane_grid(v)[2][3,4])

@pytest.mark.parametrize('change',[{'scenario_id':'OTHER'},{'snapshot_id':'OTHER'},{'model_version':'unknown'},{'run_status':'failed'}])
def test_steady_mixed_or_failed_result_rejected(steady,change):
    s,r=steady
    with pytest.raises(ValueError):steady_view((s,replace(r,**change)))

def test_steady_shape_and_coordinate_rejected(steady):
    s,r=steady
    for change in ({'x_global_m':r.x_global_m.T},{'x_global_m':r.x_global_m+1}):
        with pytest.raises(ValueError):steady_view((s,replace(r,**change)))

def test_threshold_semantics_and_distance(steady):
    v=steady_view(steady,thresholds=(threshold(),))
    with pytest.raises(ValueError):steady_view(steady,'ppmv',(threshold(),))
    with pytest.raises(ValueError):threshold().model_copy(update={'kind':'injury'})
    with pytest.raises(ValueError):threshold().model_copy(update={'approved':'true'})
    rows=sampled_threshold_extent(v,origin_xy_m=(0.,0.))
    expected=max(math.hypot(p.x_m,p.y_m) for p in v.samples if p.value>=1)
    assert rows[0]['maximum_sampled_distance_m']==expected
    assert rows[0]['scope']=='finite_sampled_nodes_not_continuous_maximum'

@pytest.mark.parametrize('unit,key',[('kg/m³','kg_m3'),('mg/m³','mg_m3'),('ppmv','ppmv')])
def test_dynamic_exact_frame(dynamic,unit,key):
    s,r=dynamic;v=adapt_dynamic_h2s(r,s,time_s=10.,height_m=3.,unit=unit)
    f=next(f for f in r.frames if f.output_time_s==10 and f.evaluation_height_m==3)
    a=getattr(next(c for c in f.concentrations.components if c.component_id=='H2S').concentration,key)
    assert np.array_equal(plane_grid(v)[2],a,equal_nan=True)
    assert any(p.value is None for p in v.samples)
    assert v.trace.model_version=='gaussian_transient_plume_v0.1'

@pytest.mark.parametrize('time,height',[(11.,0.),(10.,1.),(True,0.),(float('nan'),0.)])
def test_dynamic_no_nearest_fallback(dynamic,time,height):
    s,r=dynamic
    with pytest.raises(ValueError):adapt_dynamic_h2s(r,s,time_s=time,height_m=height)

def test_receptor_exact_and_first_sampled_hit(dynamic):
    s,r=dynamic;v=adapt_receptor_series(r,s,receptor_id='R-ACTIVE',thresholds=(threshold(),))
    raw=[a for a in r.receptor_time_series if a.receptor_id=='R-ACTIVE']
    assert [p.value for p in v.series]==[float(next(c for c in a.concentrations.components if c.component_id=='H2S').concentration.mg_m3) for a in raw]
    assert v.receptor_xyz_m==(30.,25.,0.)
    expected=next((a.time_s for a in v.series if a.value>=1),None)
    assert sampled_arrivals(v)[0]['first_sampled_hit_s']==expected
    assert sampled_arrivals(v)[0]['method']=='no_temporal_interpolation'
    with pytest.raises(ValueError):adapt_receptor_series(r,s,receptor_id='nearest')

def test_dynamic_wrong_coordinates_time_and_input_binding(dynamic):
    s,r=dynamic
    with pytest.raises(ValueError):adapt_dynamic_h2s(replace(r,summary=replace(r.summary,snapshot_id='OTHER')),s,time_s=10.,height_m=0.)
    record=r.receptor_time_series[0]
    bad=replace(record,point=replace(record.point,global_x_m=record.point.global_x_m+1))
    with pytest.raises(ValueError):adapt_receptor_series(replace(r,receptor_time_series=(bad,*r.receptor_time_series[1:])),s,receptor_id=record.receptor_id)

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_three_real_m4_publications_exact(kind):
    from contracts.m4_effect_field import M4EffectPublication
    p=M4EffectPublication.from_json_file(publication_path(kind));v=adapt_m4_publication(p)
    assert [s.value for s in v.samples]==[r.value for r in p.dataset.values]
    assert [(s.x_m,s.y_m,s.z_m) for s in v.samples]==[p.coordinate for p in p.dataset.grid.points]
    assert 'development_synthetic' in v.trace.origin
    assert v.unit==('Pa' if kind=='vce' else 'W/m²')
    assert len(v.table)==3

@pytest.mark.parametrize('change',[('consequence_type','pool_fire'),('unit','kPa'),('physical_definition','absolute_pressure'),('source_scenario_id','OTHER')])
def test_m4_contract_semantics_reject(change):
    raw=json.loads(publication_path('vce').read_text(encoding='utf-8'));raw['dataset'][change[0]]=change[1]
    with pytest.raises(ValueError):adapt_m4_publication(raw)

def test_m4_bare_payload_rejected():
    raw=json.loads(publication_path('vce').read_text(encoding='utf-8'))
    with pytest.raises(ValueError):adapt_m4_publication(raw['dataset'])

def test_radius_only_is_never_spatial_field():
    from contracts.m4_effect_field import M4EffectPublication
    from modules.module4_fire_explosion.contracts import JetFireInputSnapshot,JetFireResult
    p=M4EffectPublication.from_json_file(publication_path('jet_fire'))
    s=JetFireInputSnapshot.model_validate_json(p.input_snapshot_json);r=JetFireResult.model_validate_json(p.upstream_result_json)
    v=adapt_m4_distances(s,r,crs_definition=p.dataset.grid.crs_definition,origin='development_synthetic')
    assert not v.samples and v.capability=='partial'
    assert v.table[0].value==r.minor_injury_distance_from_leak_m

def test_flammable_slice_reads_intervals_not_recalculates(linked):
    s,r=linked;v=adapt_flammable_slice(r,s,height_m=1.)
    assert v.table[0].value==r.summary.total_flammable_volume_m3
    assert v.trace.quality_status=='engineering_estimate'
    assert 'infinite space' in v.reasons[0]
    for sample,c in zip(v.samples,r.cell_details):
        if sample.value is not None:assert sample.value==float(any(a.lower_m<1<a.upper_m for a in c.intervals))
    no=adapt_flammable_slice(replace(r,cell_details=()),s,height_m=1.)
    assert no.capability=='partial' and not no.samples and no.table==v.table

def test_flammable_wrong_source_or_incomplete_cells(linked):
    s,r=linked
    for bad in (replace(r,summary=replace(r.summary,source_snapshot_id='OTHER')),replace(r,cell_details=r.cell_details[:-1])):
        with pytest.raises(ValueError):adapt_flammable_slice(bad,s,height_m=1.)

def test_risk_exact_grid_and_fn(risk_real):
    q,r=risk_real;v=adapt_risk(r,q,kind='D5I',height_m=0.)
    assert [p.value for p in v.samples]==[p.risk_a_inv for p in r.individual_risk]
    assert plane_grid(v)[2].shape==(3,3)
    f=adapt_risk(r,q,kind='D5S')
    assert f.fn_points==tuple((p.n_threshold,p.exceedance_frequency_a_inv) for p in r.fn_curve)
    assert f.trace.quality_status=='SCREENING_ONLY'

def test_risk_unknown_kept_and_blocked_status(risk_real):
    from modules.module5_risk.phase2_policy import digest as rdigest
    q,r=risk_real;rows=(r.individual_risk[0].model_copy(update={'risk_a_inv':None,'quality_status':'INVALID'}),*r.individual_risk[1:])
    # Explicit malformed-coverage presentation vector. Does not qualify formal risk.
    physical=dict(selection=r.selection.model_dump(mode='json'),ir=[dict(point=p.point.model_dump(mode='json'),risk_a_inv=p.risk_a_inv) for p in rows],contributions=[p.model_dump(mode='json') for p in r.contributions],fatalities=[p.model_dump(mode='json') for p in r.scenario_fatalities],fn=[p.model_dump(mode='json') for p in r.fn_curve])
    bad=r.model_copy(update={'individual_risk':rows,'execution_status':'blocked','ir_quality_status':'INVALID','physical_result_sha256':rdigest(physical)})
    v=adapt_risk(bad,q,kind='D5I',height_m=0.)
    assert v.capability=='partial' and v.samples[0].value is None
    assert np.isnan(plane_grid(v)[2]).sum()==1
    assert adapt_risk(bad,q,kind='D5S').capability=='unavailable'

def test_risk_identity_quality_and_coords_fail(risk_real):
    q,r=risk_real
    for changes in ({'input_sha256':'0'*64},{'calculation_run_id':'OTHER'},{'ir_quality_status':'FORMAL'}):
        with pytest.raises(ValueError):adapt_risk(r.model_copy(update=changes),q,kind='D5I',height_m=0.)
    v=adapt_risk(r,q,kind='D5I',height_m=0.)
    wrong=Marker(marker_id='T',label='目标',kind='target',x_m=100.,y_m=0.,crs_definition='WRONG',source_record='test')
    with pytest.raises(ValueError):v.model_copy(update={'markers':(wrong,)})

def test_fn_is_cumulative_not_event_frequency(risk_real):
    q,r=risk_real;f=adapt_risk(r,q,kind='D5S')
    with pytest.raises(ValueError):f.model_copy(update={'fn_points':((1.,1e-5),(2.,2e-5))})
    with pytest.raises(ValueError):f.model_copy(update={'fn_points':((2.,1e-5),(1.,1e-6))})

def test_export_roundtrip_null_csv_and_no_overwrite(dynamic,tmp_path):
    s,r=dynamic;v=adapt_dynamic_h2s(r,s,time_s=10.,height_m=0.)
    folder=export_view(v,tmp_path/'display')
    assert DisplayView.from_json_file(folder/'view.json')==v
    rows=list(csv.DictReader((folder/'samples.csv').open(encoding='utf-8-sig')))
    assert [None if p['value']=='NULL' else float(p['value']) for p in rows]==[p.value for p in v.samples]
    assert len(rows)==len(v.samples)
    assert (folder/'display.png').stat().st_size>1000
    with pytest.raises(FileExistsError):export_view(v,folder)
    write_gallery((folder,),tmp_path/'index.html')
    with pytest.raises(FileNotFoundError):write_gallery((folder/'nonexistent',),tmp_path/'other.html')

def test_immutable_extra_fields_and_nonfinite(steady):
    v=steady_view(steady)
    with pytest.raises(ValueError):v.unit='Pa'
    with pytest.raises(ValueError):v.model_copy(update={'extra':'anything'})
    for value in (True,'1',float('inf'),float('nan'),-1):
        with pytest.raises(ValueError):v.samples[0].model_copy(update={'value':value})

def test_no_solver_calls_in_module6_source():
    # No solver is called to create expectations.
    root=Path(__file__).resolve().parents[3]/'src/modules/module6_visualization'
    forbidden={'run_dispersion','route_module3','route_module4','calculate_risk_v13','calculate_vce','calculate_jet_fire','calculate_fireball','evaluate_transient_plume_field','collect_transient_plume_run','gaussian_mixture_concentration','run_steady_gaussian_vce_link'}
    files=list(root.glob('*.py'));assert files
    for p in files:
        tree=ast.parse(p.read_text(encoding='utf-8'))
        names={n.func.id if isinstance(n.func,ast.Name) else n.func.attr if isinstance(n.func,ast.Attribute) else '' for n in ast.walk(tree) if isinstance(n,ast.Call)}
        assert not names & forbidden

def test_independent_linear_contour_and_unknown_cells(steady):
    from modules.module6_visualization.presentation import contour_segments
    v=steady_view(steady)
    # Analytic c=x+y on an exact 2x2 grid, contour 0.5 has x+y=0.5.
    samples=tuple(Sample(point_id=f'{x}-{y}',x_m=float(x),y_m=float(y),z_m=v.height_m,
                         value=float(x+y),status='diagnostic') for y in (0,1) for x in (0,1))
    v=v.model_copy(update={'samples':samples,'markers':()});before=digest(v)
    segments=contour_segments(v,.5)
    assert len(segments)==2
    assert {p for line in segments for p in line}=={(.5,0.),(.25,.25),(0.,.5)}
    assert all(x+y==.5 for line in segments for x,y in line)
    assert digest(v)==before
    unknown=v.model_copy(update={'samples':(samples[0].model_copy(update={'value':None}),*samples[1:])})
    assert contour_segments(unknown,.5)==()

def test_missing_receptor_samples_cannot_claim_no_arrival(dynamic):
    s,r=dynamic;v=adapt_receptor_series(r,s,receptor_id='R-ACTIVE',thresholds=(threshold(),))
    v=v.model_copy(update={'series':(TimeSample(time_s=0.,value=None,status='unknown'),TimeSample(time_s=5.,value=0.,status='exact_zero'))})
    hit=sampled_arrivals(v)[0]
    assert hit['first_sampled_hit_s'] is None and hit['unknown_before_hit'] is True

def test_dynamic_missing_duplicate_or_relabelled_frame_rejected(dynamic):
    s,r=dynamic
    for frames in ((*r.frames[:-1],r.frames[0]),(replace(r.frames[0],output_time_s=1.),*r.frames[1:])):
        with pytest.raises(ValueError):adapt_dynamic_h2s(replace(r,frames=frames),s,time_s=10.,height_m=0.)

def test_dynamic_failed_and_nonfinite_not_painted_zero(dynamic):
    from modules.module3_dispersion.gaussian_transient_plume.results import ValueStatus
    s,r=dynamic;i=next(i for i,f in enumerate(r.frames) if f.output_time_s==10 and f.evaluation_height_m==0)
    f=r.frames[i];statuses=f.field.value_status.copy();statuses[0,0]=ValueStatus.CALCULATION_FAILED
    bad=replace(f,field=replace(f.field,value_status=statuses))
    with pytest.raises(ValueError):adapt_dynamic_h2s(replace(r,frames=(*r.frames[:i],bad,*r.frames[i+1:])),s,time_s=10.,height_m=0.)

def test_flammable_unknown_search_range_rejected(linked):
    s,r=linked;c=replace(r.cell_details[0],searched_upper_m=float('nan'))
    with pytest.raises(ValueError):adapt_flammable_slice(replace(r,cell_details=(c,*r.cell_details[1:])),s,height_m=1.)

@pytest.mark.parametrize('which',['series','fn','radius','unavailable'])
def test_other_exports_metadata_and_pixels(dynamic,risk_real,tmp_path,which):
    if which=='series':v=adapt_receptor_series(dynamic[1],dynamic[0],receptor_id='R-ACTIVE',thresholds=(threshold(),))
    elif which=='fn':v=adapt_risk(risk_real[1],risk_real[0],kind='D5S')
    elif which=='unavailable':
        v=adapt_risk(risk_real[1],risk_real[0],kind='D5S').model_copy(update={'capability':'unavailable','fn_points':(),'fn_controls':(),'reasons':('缺少上游累计F-N，不能生成',)})
    else:
        from contracts.m4_effect_field import M4EffectPublication
        from modules.module4_fire_explosion.contracts import JetFireInputSnapshot,JetFireResult
        p=M4EffectPublication.from_json_file(publication_path('jet_fire'))
        v=adapt_m4_distances(JetFireInputSnapshot.model_validate_json(p.input_snapshot_json),JetFireResult.model_validate_json(p.upstream_result_json),crs_definition=p.dataset.grid.crs_definition,origin='development_synthetic')
    folder=export_view(v,tmp_path/which)
    from PIL import Image
    with Image.open(folder/'display.png') as image:
        assert DisplayView.model_validate_json(image.info['Description'])==v
        assert image.width==1240 and image.height>=760

def test_distance_export_preserves_threshold_provenance(steady,tmp_path):
    v=steady_view(steady,thresholds=(threshold(),));folder=export_view(v,tmp_path/'extent',distance_origin_xy_m=(0.,0.))
    rows=list(csv.DictReader((folder/'sampled_threshold_distances.csv').open(encoding='utf-8-sig')))
    assert rows[0]['maximum_sampled_distance_m']==str(max(math.hypot(p.x_m,p.y_m) for p in v.samples if p.value>=1))
    assert json.loads(rows[0]['threshold_basis'])[0]['approved'] is False
    assert rows[0]['scope']=='finite_sampled_nodes_not_continuous_maximum'
