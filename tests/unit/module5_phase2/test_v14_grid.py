import math
import pytest
from module5_phase2_support import make_v13
from modules.module5_risk.independent_grid import RiskGridConfig,PopulationAtom,regrid_population,population_on_grid
from modules.module5_risk.v14 import RiskRequestV14,ThermalExposure,calculate_risk_v14,thermal_fatality
from modules.module5_risk.effects import evaluate_fatality
from modules.module5_risk.mapping import map_value
from modules.module5_risk.prepared_mapping import PreparedMapper


def grid(**kwargs):
    d=dict(grid_id='independent',revision=1,project_id='TEST',region_id='R',region_version=1,
        crs_definition=make_v13().risk_grid.crs_definition,xmin=-50,xmax=150,ymin=-50,ymax=50,
        dx=100,dy=100,height_m=0,confirmed=True)
    d.update(kwargs);return RiskGridConfig(**d)


def request():
    r=make_v13(values=(35254.,35254.));g=grid(project_id=r.project_id)
    data=r.model_dump(mode='json');data['risk_grid']=g.definition()[0].model_dump(mode='json')
    for i,p in enumerate(data['population']):
        p['population_cell_id']=f'cell:0:{i}'
        for a in p['allocations']:a['risk_point_id']={'P0':'cell:0:0','P1':'cell:0:1'}[a['risk_point_id']]
    atom=PopulationAtom(atom_id='p',region_id='R',region_version=1,xmin=-50,xmax=150,ymin=-50,ymax=50,people=66,basis='test uniform',source_id='SRC')
    return RiskRequestV14(base=data,independent_grid=g,population_atoms=(atom,),thermal_exposures=(ThermalExposure(scenario_id='S',input_time_s=10,basis='explicit test'),),source_tasks=('test-task',))


def test_v14_runs_and_preserves_input():
    q=request();before=q.model_dump_json();out=calculate_risk_v14(q)
    assert out.status=='succeeded'
    assert out.result.contributions[0].death_probability==pytest.approx(.600005,abs=1e-6)
    assert out.result.exposure_audit[0].effective_duration_s==10
    assert q.model_dump_json()==before
    assert out.result.scenario_fatalities[0].fn_integer_fatalities==math.ceil(out.result.scenario_fatalities[0].expected_fatalities)


@pytest.mark.parametrize('t',[0,10,20,45])
def test_time(t):
    d=make_v13().datasets[0]
    e=thermal_fatality(d,35254,'valid',ThermalExposure(scenario_id='S',input_time_s=t,basis='test'))
    assert e.exposure_time_s==min(t,20)
    assert e.death_probability==0 if t==0 else e.death_probability>0


def test_population_regrid_conservation():
    old=grid();new=grid(revision=2,dx=40,dy=25)
    atom=PopulationAtom(atom_id='p',region_id='R',region_version=1,xmin=-50,xmax=150,ymin=-50,ymax=50,people=15,basis='uniform declared',source_id='test')
    values,audit=regrid_population(old,new,(atom,))
    assert math.fsum(values.values())==pytest.approx(15)
    assert audit['net_people_change']==pytest.approx(0)
    values,audit=regrid_population(old,grid(xmax=250,dx=40),[atom])
    assert any(v is None for v in values.values())
    assert audit['in_scope_people']==pytest.approx(15)


def test_unknown_height_and_m4_no_interpolation():
    q=request();data=q.model_dump(mode='json');g=grid(project_id=q.base.project_id,dx=50)
    data['independent_grid']=g.model_dump(mode='json');data['base']['risk_grid']=g.definition()[0].model_dump(mode='json')
    data['base']['population']=None;data['base']['requested_scope']=['ir']
    out=calculate_risk_v14(data)
    assert all(p.risk_a_inv is None for p in out.result.individual_risk)
    assert out.status=='blocked'


def test_prepared_matches_original():
    q=request();d=q.base.datasets[0];g=q.base.risk_grid
    mapper=PreparedMapper(d,g,'identity')
    for p in g.points:assert mapper.map(p)==map_value(d,p,g,'identity')


@pytest.mark.parametrize('kind',['toxic_dispersion','jet_fire','fireball','vce'])
@pytest.mark.parametrize('value',[0.,1.,1000.,35000.])
def test_prepared_scalar_parity(kind,value):
    from modules.module5_risk.prepared_effect import PreparedEffect
    from modules.module5_risk.phase2_effects import evaluate_phase2_fatality
    from modules.module5_risk.contracts import RiskError
    r=make_v13(kind);d=r.datasets[0];e=r.effects[0] if r.effects else None;x=r.exposures[0] if r.exposures else None
    t=ThermalExposure(scenario_id='S',input_time_s=20,basis='test') if kind in ('jet_fire','fireball') else None
    prepared=PreparedEffect(d,e,x,t);status='valid' if value else 'exact_zero'
    try:expected=evaluate_phase2_fatality(d,value,value_status=status,effect=e,exposure=x)
    except RiskError as exc:
        with pytest.raises(RiskError) as actual:prepared.evaluate(value,status)
        assert actual.value.issue.code==exc.issue.code
    else:
        actual=prepared.evaluate(value,status)
        assert actual.death_probability==expected.death_probability
        assert actual.probit==expected.probit
        assert actual.converted_intensity==expected.converted_intensity
        assert actual.exposure_time_s==expected.exposure_time_s


def test_nonuniform_bilinear_unknown_and_height():
    from modules.module5_risk.contracts import RiskPoint
    r=make_v13('toxic_dispersion',values=(1,3,5,7));data=r.datasets[0].model_dump(mode='json')
    coordinates=[(0,0),(30,0),(0,80),(30,80)]
    for p,(x,y) in zip(data['grid']['points'],coordinates):p.update(global_x_m=x,global_y_m=y)
    data['grid']['support_type']='node'
    d=type(r.datasets[0]).model_validate(data);g=r.risk_grid
    points=[RiskPoint(point_id='t',global_x_m=x,global_y_m=y,evaluation_height_m=z) for x,y,z in [(15,40,0),(5,5,0),(30,80,0),(31,40,0),(15,40,1)]]
    mapper=PreparedMapper(d,g,'bilinear_valid')
    for p in points:assert mapper.map(p)==map_value(d,p,g,'bilinear_valid')
    assert mapper.map(points[0]).value==4
    assert mapper.map(points[-1]).value is None
    data['values'][0].update(value=None,value_status='unknown',source_state='unknown')
    mapper=PreparedMapper(data,g,'bilinear_valid');assert mapper.map(points[0]).value is None


def test_grid_change_cannot_reuse_population_index():
    q=request();data=q.model_dump(mode='json');g=grid(project_id=q.base.project_id,dx=50)
    data['independent_grid']=g.model_dump(mode='json');data['base']['risk_grid']=g.definition()[0].model_dump(mode='json')
    with pytest.raises(ValueError,match='人口单元'):RiskRequestV14.model_validate(data)


def test_cancel_and_missing_target_population():
    from services.optimized_vce_link import LinkCancelled
    from modules.module5_risk.independent_grid import RiskTarget
    with pytest.raises(LinkCancelled):calculate_risk_v14(request(),cancel=lambda:True)
    q=request();t=RiskTarget(target_id='target',name='需核对人口',x_m=0,y_m=0,height_m=0)
    data=q.model_dump(mode='json');data['targets']=[t.model_dump(mode='json')]
    out=calculate_risk_v14(data)
    assert out.result.individual_risk[0].risk_a_inv is not None
    assert out.result.scenario_fatalities[0].expected_fatalities is None
    assert out.status=='partial'


def test_explicit_population_edit_after_regrid_preserves_outside():
    from modules.module5_risk.independent_grid import replace_population_cell
    g=grid(dx=50,dy=50)
    a=PopulationAtom(atom_id='original',region_id='R',region_version=1,xmin=-50,xmax=150,ymin=-50,ymax=50,people=80,basis='test uniform',source_id='test')
    _,x0,x1,y0,y1=g.cells()[0]
    edit=PopulationAtom(atom_id='edit',region_id='R',region_version=1,xmin=x0,xmax=x1,ymin=y0,ymax=y1,people=3,basis='explicit edit',source_id='test-user')
    new=replace_population_cell(g,[a],edit);values,_=population_on_grid(g,new)
    assert values['cell:0:0']==3
    assert all(v==10 for k,v in values.items() if k!='cell:0:0')
    assert math.fsum(values.values())==73
    assert a.people==80


def test_multiple_independent_leaves_sum_ir_not_population_and_ceil_each():
    from copy import deepcopy
    data=request().model_dump(mode='json');base=data['base']
    second=deepcopy(base['scenarios'][0]);second.update(scenario_id='S2',physical_event_id='EVENT2',
        release_scenario_id='TEST-RELEASE-EVENT2',event_branch_id='TEST-LEAF-S2',
        frequency_allocation_group='ALLOC2',mutual_exclusion_group='MX2',result_dataset_id='D2')
    dataset=deepcopy(base['datasets'][0]);dataset.update(result_dataset_id='D2',source_scenario_id='UP-S2',source_run_id='UP-R2')
    tree=deepcopy(base['frequency_trees'][0]);tree.update(frequency_allocation_group='ALLOC2',release_scenario_id='TEST-RELEASE-EVENT2')
    base['scenarios'].append(second);base['datasets'].append(dataset);base['frequency_trees'].append(tree)
    base['selected_scenario_ids'].append('S2');data['source_tasks'].append('other-task')
    data['thermal_exposures'].append(dict(scenario_id='S2',input_time_s=10,basis='test'))
    out=calculate_risk_v14(data);single=calculate_risk_v14(request())
    assert out.status=='succeeded'
    assert out.result.individual_risk[0].risk_a_inv==2*single.result.individual_risk[0].risk_a_inv
    assert len(out.result.scenario_fatalities)==2
    assert all(s.fn_integer_fatalities==math.ceil(s.expected_fatalities) for s in out.result.scenario_fatalities)
    assert all(a.exceedance_frequency_a_inv>=b.exceedance_frequency_a_inv for a,b in zip(out.result.fn_curve,out.result.fn_curve[1:]))
    data['source_tasks'][1]=data['source_tasks'][0]
    with pytest.raises(ValueError,match='重复'):RiskRequestV14.model_validate(data)


def test_target_uses_own_position_and_missing_height_stays_unknown():
    from leak_risk_desktop.m6_risk import target_rows
    from modules.module5_risk.independent_grid import RiskTarget
    q=request();data=q.model_dump(mode='json')
    t=RiskTarget(target_id='far',name='未发布位置',x_m=500,y_m=0,height_m=0,
        category='一般防护目标二类',facility_status='existing',basis='test',population_inclusion='included_no_repeat')
    data['targets']=[t.model_dump(mode='json')]
    data['base']['risk_grid']=q.independent_grid.definition([t])[0].model_dump(mode='json')
    q=RiskRequestV14.model_validate(data);out=calculate_risk_v14(q)
    assert out.status=='partial'
    assert target_rows(q,out)[0][6]=='未知'
    assert out.result.individual_risk[0].risk_a_inv is not None
