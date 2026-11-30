import math
import pytest
from modules.module5_risk.object_population import PopulationObject,PopulationPlan,ObjectAllocation,allocate,evaluate_plan
from modules.module5_risk.population_geometry import PopulationPolygon,coverage
from test_v14_grid import grid


def person(parts,oid='v',total=150):
    return PopulationObject(object_id=oid,name='人口区域',source_version='1',total=total,x=1,y=1,polygons=parts)

def polygon(points,holes=()):return PopulationPolygon(exterior=points,holes=holes)
def square(x0=0,x1=10):return polygon(((x0,0),(x1,0),(x1,10),(x0,10)))
def plan(p,a):return PopulationPlan(objects=(p,),allocations=(a,),inventory_confirmed=True)


def test_user_20_30_50_nonrectangular_and_repeat():
    p=person((polygon(((0,0),(3,0),(3,5),(2,5),(2,3),(1,3),(1,2),(0,2))),))
    g=grid(xmin=0,xmax=3,ymin=0,ymax=5,dx=1,dy=5)
    a=allocate(g,p);assert list(a.cells.values())==[30,45,75]
    assert allocate(g,p)==a
    p2=p.model_copy(update={'object_id':'other'});b=allocate(g,p2)
    values,audit=evaluate_plan(g,PopulationPlan(objects=(p,p2),allocations=(a,b),inventory_confirmed=True))
    assert math.fsum(values.values())==300 and values['cell:0:2']==150 and audit['complete']


def test_partial_sixty_percent_and_boundary_only():
    p=person((square(),));g=grid(xmin=0,xmax=6,ymin=0,ymax=10,dx=2,dy=10)
    a=allocate(g,p);assert math.fsum(a.cells.values())==90 and a.outside_people==60
    values,audit=evaluate_plan(g,plan(p,a));assert audit['complete'] and audit['outside_people']==60
    with pytest.raises(ValueError,match='范围内目标'):allocate(g,p,{'cell:0:0':150},'manual')
    b=allocate(g,p,{'cell:0:0':90},'manual');assert b.outside_people==60
    edge=grid(xmin=10,xmax=12,ymin=0,ymax=10,dx=2,dy=10)
    a=allocate(edge,p);assert a.cells=={} and a.target_people==0 and a.outside_people==150
    assert evaluate_plan(edge,plan(p,a))[1]['states'][p.object_id]=='评价范围外'


def test_holes_multipart_and_invalid_no_repair():
    g=grid(xmin=0,xmax=5,ymin=0,ymax=3,dx=1,dy=1)
    p=person((polygon(((0,0),(3,0),(3,3),(0,3)),(((1,1),(2,1),(2,2),(1,2)),)),polygon(((4,0),(5,0),(5,1),(4,1)))),total=90)
    a=allocate(g,p);assert 'cell:1:1' not in a.cells;assert 'cell:0:3' not in a.cells
    assert a.cells['cell:0:4']==10 and math.fsum(a.cells.values())==90
    invalid=person((polygon(((0,0),(3,3),(0,3),(3,0))),))
    with pytest.raises(ValueError,match='边界无效'):allocate(g,invalid)
    assert not evaluate_plan(g,PopulationPlan(objects=(invalid,),inventory_confirmed=True))[1]['complete']


def test_triangle_partial_edge_cells_fractional_and_roundtrip():
    g=grid(xmin=0,xmax=3,ymin=0,ymax=3,dx=1,dy=1)
    p=person((polygon(((0,0),(3,0),(0,3))),),total=50)
    a=allocate(g,p);assert a.cells['cell:0:2']==pytest.approx(50/9)
    assert 'cell:1:2' not in a.cells;assert math.fsum(a.cells.values())==pytest.approx(50)
    assert PopulationPlan.model_validate_json(plan(p,a).model_dump_json())==plan(p,a)


def test_stale_geometry_grid_population_and_legacy_replay():
    p=person((square(),));g=grid(xmin=0,xmax=10,ymin=0,ymax=10,dx=5,dy=5);a=allocate(g,p)
    for changed in (p.model_copy(update={'polygons':(square(0,8),)}),p.model_copy(update={'total':160})):
        values,audit=evaluate_plan(g,PopulationPlan(objects=(changed,),allocations=(a,),inventory_confirmed=True))
        assert not audit['complete'] and all(v is None for v in values.values())
    assert not evaluate_plan(g.model_copy(update={'revision':2}),plan(p,a))[1]['complete']
    old=PopulationObject(object_id='v',name='v',source_version='old',total=150,x=1,y=1)
    row=ObjectAllocation(source=old,grid_sha256=g.sha256(),method='uniform',cells={'cell:0:0':150})
    legacy=PopulationPlan(policy='object_cells_v1',objects=(old,),allocations=(row,),inventory_confirmed=True)
    original=legacy.model_dump_json();assert 'polygons' not in original and 'target_people' not in original
    assert evaluate_plan(g,legacy)[1]['complete']
    updated=legacy.model_copy(update={'policy':'object_area_v2'})
    assert not evaluate_plan(g,updated)[1]['complete'];assert legacy.model_dump_json()==original
    with pytest.raises(ValueError,match='旧均分'):allocate(g,old,['cell:0:0'],'uniform')


def test_missing_boundary_manual_scope_must_be_explicit():
    p=person(());g=grid()
    with pytest.raises(ValueError,match='缺少人口区域'):allocate(g,p)
    with pytest.raises(ValueError,match='范围内目标人口'):allocate(g,p,{'cell:0:0':90},'manual')
    a=allocate(g,p,{'cell:0:0':90},'manual',manual_target=90)
    assert a.outside_people==60 and a.scope=='user_confirmed_current_risk_extent'
    assert evaluate_plan(g,plan(p,a))[1]['complete']
