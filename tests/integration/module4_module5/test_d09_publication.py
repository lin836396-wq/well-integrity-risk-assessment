"""Interface equivalence is not independent physical validation."""
import ast
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import pytest
from pydantic import ValidationError
from contracts.m4_effect_field import GroundGridSpec, M4EffectPublication
from modules.module4_fire_explosion.publication import publish_m4_effect_field
from modules.module4_fire_explosion.router import route_module4
from modules.module4_fire_explosion.jet_fire import vertical_heat_flux_kw_m2, vertical_radiation_parameters
from modules.module4_fire_explosion.fireball import fireball_heat_flux_kw_m2
from modules.module4_fire_explosion.tno import dpbar_from_rbar, load_formal_tno_dataset
from modules.module5_risk.adapters import ingest_m4_publication
from modules.module5_risk.contracts import ConsequenceValue, RiskError, RiskPoint
from modules.module5_risk.effects import evaluate_fatality
from modules.module5_risk.service import calculate_risk
_spec=importlib.util.spec_from_file_location('d09_case_helpers',Path(__file__).with_name('conftest.py'))
_helpers=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_helpers)
inputs,risk_request,M4=_helpers.inputs,_helpers.risk_request,_helpers.M4

ROOT=Path(__file__).resolve().parents[4]

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_real_model_json_pd_ir_fn_and_no_reverse_solver(bundle,kind,tmp_path,monkeypatch):
    s,p,r=bundle(kind)
    target=tmp_path/f'{kind}_中文.json'
    p.to_json_file(target)
    assert M4EffectPublication.from_json_file(target)==p
    assert ingest_m4_publication(target)==p.dataset
    assert ingest_m4_publication(p.model_dump())==p.dataset
    assert not p.dataset.synthetic
    assert p.dataset.m4_publication_trace.input_data_origin=='development_synthetic'
    assert p.dataset.m4_publication_trace.result_origin=='real_model_evaluation'
    def forbidden(*args,**kwargs):raise AssertionError('M5 invoked upstream solver')
    for module,name in [('router','route_module4'),('vce','calculate_vce'),('jet_fire','calculate_jet_fire'),
                        ('jet_fire','vertical_heat_flux_kw_m2'),('fireball','calculate_fireball'),
                        ('fireball','fireball_heat_flux_kw_m2'),('tno','dpbar_from_rbar')]:
        monkeypatch.setattr(f'modules.module4_fire_explosion.{module}.{name}',forbidden)
    monkeypatch.setattr('modules.module4_fire_explosion.publication.publish_m4_effect_field',forbidden)
    got=calculate_risk(r)
    assert got.execution_status=='succeeded'
    assert got.quality_status=='SCREENING_ONLY' and got.judgement_status=='NOT_JUDGED'
    pd=[]
    for row in p.dataset.values:
        q=row.value
        pr=(-77.1+6.91*math.log(q)) if kind=='vce' else (-36.38+2.56*((4/3)*math.log(q)+math.log(20)))
        pd.append(.5*(1+math.erf((pr-5)/math.sqrt(2))))
    assert [c.death_probability for c in got.contributions]==pytest.approx(pd,rel=1e-13,abs=1e-15)
    assert [v.risk_a_inv for v in got.individual_risk]==pytest.approx([x*1e-4 for x in pd],rel=1e-13,abs=1e-19)
    assert got.scenario_fatalities[0].expected_fatalities==pytest.approx(33*math.fsum(pd),rel=1e-13,abs=1e-14)
    if kind!='vce':assert all(c.effect_result.exposure_time_s==20 for c in got.contributions)
    assert any('m4_publication_trace' in t.value for t in got.traceability)
    assert got.fn_curve

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_direct_kernel_publication_equality_exact(bundle,kind):
    s,p,r=bundle(kind)
    direct=route_module4(kind,s).payload
    assert json.loads(p.upstream_result_json)==direct.model_dump(mode='json')
    for point,value in zip(p.dataset.grid.points,p.dataset.values):
        radius=math.hypot(point.global_x_m-s.source_x_m,point.global_y_m-s.source_y_m)
        if kind=='jet_fire':expected=vertical_heat_flux_kw_m2(radius,*vertical_radiation_parameters(s))*1000
        elif kind=='fireball':expected=fireball_heat_flux_kw_m2(radius,direct.fireball_center_height_m,direct.maximum_diameter_m,direct.surface_emissive_power_kw_m2,direct.water_vapor_partial_pressure_pa)*1000
        else:expected=dpbar_from_rbar(load_formal_tno_dataset(),s.r0,radius/direct.sachs_length_scale_m)*s.ambient_pressure_pa_a
        assert value.value==expected

def test_authorized_extraction_ast_and_all_old_thermal_outputs_unchanged():
    saved=json.loads((ROOT/'04_计算与测试结果/46_D09空间效应发布与真实联调_V0.1/work/thermal_before_extraction.json').read_text(encoding='utf-8'))
    from modules.module4_fire_explosion.contracts import JetFireInputSnapshot,FireballInputSnapshot
    for case in saved['cases']:
        cls=JetFireInputSnapshot if case['kind']=='jet_fire' else FireballInputSnapshot
        assert route_module4(case['kind'],cls.model_validate(case['input'])).payload.model_dump(mode='json')==case['result']
    mapping={'jet_fire._vertical':('jet_fire','vertical_heat_flux_kw_m2'),
             'jet_fire._horizontal':('jet_fire','horizontal_heat_flux_kw_m2'),
             'fireball.calculate_fireball':('fireball','fireball_heat_flux_kw_m2')}
    for old,(file,name) in mapping.items():
        tree=ast.parse((ROOT/f'02_软件源代码/src/modules/module4_fire_explosion/{file}.py').read_text(encoding='utf-8-sig'))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name==name)
        assert [ast.dump(n,include_attributes=False) for n in fn.body[1:]]==saved['closures'][old]

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_translation_and_ground_grid_order(kind):
    s,c,g=inputs(kind)
    spec=GroundGridSpec(x_min_m=s.source_x_m+20,x_max_m=s.source_x_m+40,dx_m=10,
        y_min_m=s.source_y_m-10,y_max_m=s.source_y_m+10,dy_m=20,receptor_height_m=0,ordering='Ny_Nx_y_outer_x_inner')
    grid=g.model_copy(update={'support_type':'node','points':spec.points()})
    a=publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=grid,grid_spec=spec)
    assert [(p.global_x_m-s.source_x_m,p.global_y_m-s.source_y_m) for p in grid.points]==[(20,-10),(30,-10),(40,-10),(20,10),(30,10),(40,10)]
    translated=type(s).model_validate({**s.model_dump(),'source_x_m':s.source_x_m+123,'source_y_m':s.source_y_m-45})
    points=tuple(p.model_copy(update={'global_x_m':p.global_x_m+123,'global_y_m':p.global_y_m-45}) for p in grid.points)
    b=publish_m4_effect_field(kind,translated,input_bytes=translated.model_dump_json().encode(),context=c,
        target_grid=g.model_copy(update={'points':points}))
    assert tuple(v.value for v in a.dataset.values)==tuple(v.value for v in b.dataset.values)
    bad=grid.model_copy(update={'points':tuple(reversed(grid.points))})
    with pytest.raises(RiskError):publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=bad,grid_spec=spec)

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_source_and_height_semantics_and_unknown_gate(kind):
    s,c,g=inputs(kind)
    points=(RiskPoint(point_id='P0',global_x_m=s.source_x_m,global_y_m=s.source_y_m,evaluation_height_m=0),
            RiskPoint(point_id='P1',global_x_m=s.source_x_m+25,global_y_m=s.source_y_m,evaluation_height_m=1.5))
    p=publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=g.model_copy(update={'points':points}))
    assert p.dataset.values[1].value is None and p.dataset.values[1].source_state=='unsupported_receptor_height'
    if kind=='fireball':assert p.dataset.values[0].value>0
    else:assert p.dataset.values[0].value is None and p.dataset.values[0].source_state=='source_singularity'
    r=calculate_risk(risk_request(p))
    assert r.individual_risk[1].risk_a_inv is None and r.scenario_fatalities[0].expected_fatalities is None
    assert not r.fn_curve and r.quality_status=='INVALID'
    elevated=type(s).model_validate({**s.model_dump(),'source_z_m':2.0})
    ep=publish_m4_effect_field(kind,elevated,input_bytes=elevated.model_dump_json().encode(),context=c,target_grid=g)
    assert ep.dataset.m4_publication_trace.source_xyz_m[2]==2
    assert all(v.value is None and v.source_state=='unsupported_source_elevation' for v in ep.dataset.values)

def test_horizontal_jet_never_promoted_to_isotropic_field():
    s,c,g=inputs('jet_fire')
    h=M4.jet_input('horizontal');h=type(h).model_validate({**h.model_dump(),'source_z_m':0})
    c=c.model_copy(update={'scenario_id':h.scenario_id})
    p=publish_m4_effect_field('jet_fire',h,input_bytes=h.model_dump_json().encode(),context=c,target_grid=g)
    assert all(v.value is None and v.source_state=='horizontal_jet_spatial_mapping_unapproved' for v in p.dataset.values)
    assert json.loads(p.upstream_result_json)['minor_injury_distance_from_leak_m']>json.loads(p.upstream_result_json)['minor_injury_distance_from_source_m']

@pytest.mark.parametrize('kind',['jet_fire','fireball','vce'])
def test_optional_progress_is_counted_and_does_not_change_publication(kind):
    s,c,g=inputs(kind);events=[]
    baseline=publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=g)
    measured=publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=g,
        progress_callback=lambda done,total:events.append((done,total)))
    assert measured==baseline
    assert events and events[-1]==(len(g.points),len(g.points))
    assert all(0<done<=total==len(g.points) for done,total in events)
    assert [done for done,_ in events]==sorted({done for done,_ in events})

def test_optional_progress_cancel_stops_without_result():
    s,c,g=inputs('jet_fire');checks=[]
    def cancelled():
        checks.append(1);return len(checks)>1
    with pytest.raises(InterruptedError,match='取消'):
        publish_m4_effect_field('jet_fire',s,input_bytes=s.model_dump_json().encode(),context=c,
            target_grid=g,cancel_check=cancelled)

@pytest.mark.parametrize('kind,reason',[('vce','tno_query_out_of_range'),('jet_fire','outside_configured_distance')])
def test_out_of_domain_not_zero(kind,reason):
    s,c,g=inputs(kind)
    g=g.model_copy(update={'points':(RiskPoint(point_id='far',global_x_m=1e9,global_y_m=0,evaluation_height_m=0),)})
    p=publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=g)
    assert p.dataset.values[0].value is None and p.dataset.values[0].source_state==reason

@pytest.mark.parametrize('change',[{'unit':'kPa'},{'pressure_basis':'absolute'},{'pressure_orientation':'reflected'},
    {'physical_definition':'pressure_impulse'},{'source_schema_version':'invented'},{'model_version':'future'}])
def test_pressure_and_version_rejected(bundle,change):
    _,p,_=bundle('vce')
    data=p.model_dump();data['dataset'].update(change)
    with pytest.raises(ValidationError):ingest_m4_publication(data)

@pytest.mark.parametrize('kind',['jet_fire','fireball'])
def test_thermal_canonical_units_and_not_sep(bundle,kind):
    _,p,_=bundle(kind)
    for change in ({'unit':'kW/m²'},{'unit':'Pa'},{'physical_definition':'surface_emissive_power'}):
        data=p.model_dump();data['dataset'].update(change)
        with pytest.raises(ValidationError):ingest_m4_publication(data)

@pytest.mark.parametrize('kind',['pool_fire','generic_unknown',True])
def test_unsupported_consequence_rejected(kind):
    s,c,g=inputs('vce')
    with pytest.raises(RiskError) as exc:publish_m4_effect_field(kind,s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=g)
    assert exc.value.issue.code=='unsupported_consequence_type'

def test_trace_tamper_old_input_hash_and_version_gate(bundle):
    s,p,r=bundle('vce')
    for field,value in [('schema_version','unknown'),('input_snapshot_json','{}'),('upstream_result_sha256','0'*64)]:
        with pytest.raises(ValidationError):M4EffectPublication.model_validate({**p.model_dump(),field:value})
    d=p.dataset.model_copy(update={'values':(p.dataset.values[0].model_copy(update={'value':1.}),*p.dataset.values[1:])})
    with pytest.raises(RiskError):ingest_m4_publication(d)
    assert calculate_risk(r.model_copy(update={'datasets':(d,)})).execution_status=='blocked'
    changed=r.scenarios[0].model_copy(update={'physical_event_id':'wrong-event'})
    assert calculate_risk(r.model_copy(update={'scenarios':(changed,)})).execution_status=='blocked'

def test_duplicate_ids_variants_and_missing_population_still_block(bundle):
    _,p,r=bundle('vce')
    with pytest.raises(ValidationError):r.model_copy(update={'datasets':(p.dataset,p.dataset)})
    duplicate=r.scenarios[0].model_copy(update={'model_variant_id':'alternative'})
    got=calculate_risk(r.model_copy(update={'scenarios':(*r.scenarios,duplicate)}))
    assert got.execution_status=='blocked'
    assert any(i.code=='duplicate_physical_event' for i in got.issues)
    got=calculate_risk(r.model_copy(update={'population':None}))
    assert got.scenario_fatalities[0].expected_fatalities is None and not got.fn_curve

def test_known_zero_unknown_and_invalid_numbers_keep_distinct_semantics(bundle):
    _,p,_=bundle('vce')
    zero=ConsequenceValue(point_id='zero',value=0,value_status='exact_zero',source_state='explicit_zero_test_vector_not_model_output')
    unknown=ConsequenceValue(point_id='unknown',value=None,value_status='unknown',source_state='not_covered')
    assert zero.value==0 and unknown.value is None
    assert evaluate_fatality(p.dataset,0,value_status='exact_zero').death_probability==0
    for value in [float('nan'),float('inf'),-float('inf'),-1,True,'1']:
        with pytest.raises(ValidationError):ConsequenceValue(point_id='bad',value=value,value_status='valid',source_state='bad')
    with pytest.raises(ValidationError):ConsequenceValue(point_id='bad',value=0,value_status='unknown',source_state='bad')

def test_json_no_overwrite_and_copy_revalidates(bundle,tmp_path):
    _,p,_=bundle('vce');path=tmp_path/'pub.json';p.to_json_file(path)
    with pytest.raises(FileExistsError):p.to_json_file(path)
    with pytest.raises(ValidationError):p.model_copy(update={'schema_version':'bad'})
    raw=p.model_dump();raw['unexpected']=True
    with pytest.raises(ValidationError):M4EffectPublication.model_validate(raw)
    assert p.dataset.input_sha256==hashlib.sha256(p.input_snapshot_json.encode()).hexdigest()

@pytest.mark.parametrize('factory,key',[(M4.direct_vce_input,'direct_vs_path'),(M4.grid_vce_input,'grid_path')])
def test_vce_old_reference_paths_remain_unchanged(factory,key):
    reference=json.loads((ROOT/'04_计算与测试结果/42_模块4_TNO正式曲线资产化与VCE闭环_V1.0/VCE正式参考算例结果.json').read_text(encoding='utf-8'))
    got=route_module4('vce',factory()).payload
    for field in ('flammable_volume_m3','combustion_energy_j','sachs_length_scale_m',
                  'minor_injury_radius_m','severe_injury_radius_m','fatality_radius_m'):
        assert getattr(got,field)==reference[key][field]

def test_extracted_thermal_matches_independent_equations_at_nonthreshold_points():
    s,c,g=inputs('jet_fire')
    for radius in (5.,13.,47.):
        pw=101325*(70/100)*math.exp(14.4114-5328/298.15)
        expected=2.02*(pw*radius)**(-.09)*(.15*1*50000)/(4*math.pi*radius**2)
        assert vertical_heat_flux_kw_m2(radius,*vertical_radiation_parameters(s))==expected
    f=M4.fireball_input()
    direct=route_module4('fireball',f).payload
    # Reference values follow the original documented static-fireball equations,
    # not the extracted point function or a damage-radius inversion.
    diameter=6.48*(1e6)**.325
    duration=.852*(1e6)**.26
    sep=50000*1e6*(.00325*(2e6)**.32)/(math.pi*diameter**2*duration)
    tc=293.15-273.15
    pw=.6*610.94*math.exp(17.625*tc/(243.04+tc))
    for radius in (0.,300.,713.):
        path=math.hypot(diameter,radius)-diameter/2
        v=pw*path
        trans=1.53*v**(-.06) if v<1e4 else 2.02*v**(-.09) if v<1e5 else 2.85*v**(-.12)
        expected=sep*diameter**2/(4*(diameter**2+radius**2))*trans
        got=fireball_heat_flux_kw_m2(radius,direct.fireball_center_height_m,direct.maximum_diameter_m,direct.surface_emissive_power_kw_m2,direct.water_vapor_partial_pressure_pa)
        assert got==pytest.approx(expected,rel=2e-15,abs=0)

def test_duplicate_points_and_contract_type_mismatch_rejected():
    s,c,g=inputs('vce')
    with pytest.raises(ValidationError):g.model_copy(update={'points':(g.points[0],g.points[0])})
    with pytest.raises(RiskError):publish_m4_effect_field('fireball',s,input_bytes=s.model_dump_json().encode(),context=c,target_grid=g)
    with pytest.raises(RiskError):publish_m4_effect_field('vce',s,input_bytes=b'{}',context=c,target_grid=g)
