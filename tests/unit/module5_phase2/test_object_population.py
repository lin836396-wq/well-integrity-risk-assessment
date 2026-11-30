import math
import pytest
from modules.module5_risk.object_population import PopulationObject,PopulationPlan,allocate,evaluate_plan
from modules.module5_risk.v14 import calculate_risk_v14,RiskRequestV14
from test_v14_grid import grid,request

def obj(oid='A',total=50,x=0):
    return PopulationObject(object_id=oid,name='同名对象',source_version='v1',total=total,x=x,y=0)

def test_fifty_three_conservation_and_additive_replacement():
    g=grid(dx=70);ids=[c[0] for c in g.cells()];assert len(ids)==3
    a=allocate(g,obj(),{k:50/3 for k in ids},'manual',manual_target=50);assert math.fsum(a.cells.values())==50
    assert sum(float(f'{v:.2f}') for v in a.cells.values())!=50
    b=allocate(g,obj('B',10),{k:10/3 for k in ids},'manual',manual_target=10)
    plan=PopulationPlan(objects=(obj(),obj('B',10)),allocations=(a,b),inventory_confirmed=True)
    values,audit=evaluate_plan(g,plan);assert audit['complete'];assert math.fsum(values.values())==60
    replacement=allocate(g,obj(),{ids[0]:50},'manual',manual_target=50);updated=plan.model_copy(update={'allocations':(replacement,b)})
    values,_=evaluate_plan(g,updated);assert math.fsum(values.values())==60;assert values[ids[0]]==pytest.approx(50+10/3)
    assert g.cells()[-1][2]==g.xmax

@pytest.mark.parametrize('values',[{}, {'cell:0:0':49}, {'cell:0:0':-1},{'cell:0:0':float('nan')},{'cell:0:0':float('inf')},{'bad':50}])
def test_bad_manual(values):
    with pytest.raises(ValueError):allocate(grid(),obj(),values,'manual',manual_target=50)

def test_stale_missing_zero_and_outside():
    g=grid();o=obj();a=allocate(g,o,{'cell:0:0':50},'manual',manual_target=50)
    plan=PopulationPlan(objects=(o,),allocations=(a,),inventory_confirmed=True)
    assert evaluate_plan(g,plan)[0]['cell:0:1']==0
    for other in [grid(revision=2),grid(dx=50)]:
        values,audit=evaluate_plan(other,plan);assert all(v is None for v in values.values());assert not audit['complete']
    changed=plan.model_copy(update={'objects':(obj(total=60),)});assert not evaluate_plan(g,changed)[1]['complete']
    assert not evaluate_plan(g,plan.model_copy(update={'inventory_confirmed':False}))[1]['complete']
    zero=obj(total=0);assert not evaluate_plan(g,PopulationPlan(objects=(zero,),inventory_confirmed=True))[1]['complete']
    assert evaluate_plan(g,PopulationPlan(objects=(zero,),allocations=(allocate(g,zero,{'cell:0:0':0},'manual',manual_target=0),),inventory_confirmed=True))[1]['complete']
    with pytest.raises(ValueError,match='缺少人口区域'):allocate(g,obj(x=1000))

def planned_request(counts):
    q=request();g=q.independent_grid;o=obj(total=66);a=allocate(g,o,counts,'manual',manual_target=66)
    plan=PopulationPlan(objects=(o,),allocations=(a,),inventory_confirmed=True)
    data=q.model_dump(mode='json');data['population_atoms']=[];data['population_plan']=plan.model_dump(mode='json')
    values,_=evaluate_plan(g,plan)
    for p in data['base']['population']:p['population_count']=values[p['population_cell_id']]
    # Distinct actual intensities test population redistribution, not an IR change.
    data['base']['datasets'][0]['values'][1]['value']=1000.
    return RiskRequestV14.model_validate(data)

def test_population_changes_social_not_ir_and_incomplete_remains_unknown():
    a=planned_request({'cell:0:0':60,'cell:0:1':6});b=planned_request({'cell:0:0':6,'cell:0:1':60})
    r1=calculate_risk_v14(a);r2=calculate_risk_v14(b)
    assert r1.result.individual_risk==r2.result.individual_risk
    assert r1.result.scenario_fatalities[0].expected_fatalities!=r2.result.scenario_fatalities[0].expected_fatalities
    data=a.model_dump(mode='json');data['population_plan']['inventory_confirmed']=False
    for p in data['base']['population']:p['population_count']=None
    r3=calculate_risk_v14(data);assert r3.result.individual_risk==r1.result.individual_risk
    assert r3.result.fn_curve==() and r3.result.scenario_fatalities[0].expected_fatalities is None

def test_fn_exact_user_example():
    from modules.module5_risk.phase2_contracts import ScenarioFatalitiesV13
    from modules.module5_risk.phase2_policy import build_fn_v13
    template=calculate_risk_v14(request()).result.scenario_fatalities[0]
    rows=[]
    for sid,f,n in [('A',1e-6,5),('B',2e-6,10)]:
        p=template.population_contributions[0].model_copy(update={'population_count':float(n),'mean_death_probability':1.,'expected_fatalities':float(n)})
        rows.append(ScenarioFatalitiesV13(**{**template.model_dump(),'scenario_id':sid,'annual_frequency':f,'expected_fatalities':float(n),'fn_integer_fatalities':n,'population_contributions':(p,)}))
    curve=build_fn_v13(tuple(rows));values={p.n_threshold:p.exceedance_frequency_a_inv for p in curve}
    assert values[1]==values[5]==pytest.approx(3e-6);assert values[6]==values[10]==2e-6;assert values[11]==0
    assert all(a.exceedance_frequency_a_inv>=b.exceedance_frequency_a_inv for a,b in zip(curve,curve[1:]))
