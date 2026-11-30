import json
import math
from types import SimpleNamespace
import pytest
from modules.module5_risk.contracts import RiskPoint
from modules.module5_risk.prepared_mapping import PreparedMapper
from modules.module5_risk.prepared_effect import PreparedEffect
from modules.module5_risk.coverage_diagnostics import coverage_report
from modules.module4_fire_explosion.tno import dpbar_from_rbar,load_formal_tno_dataset
from services.vce_risk_publication import prepare_vce_publication


def report(p,grid):
    return coverage_report(SimpleNamespace(base=SimpleNamespace(datasets=(p.dataset,),risk_grid=grid,
        sources=(),mapping_method='identity',m4_publications_json=(p.model_dump_json(),))))


def test_independent_points_use_m4_not_monitor_interpolation(bundle,monkeypatch):
    s,p,_=bundle('vce');before=p.model_dump_json()
    monkeypatch.setattr('modules.module4_fire_explosion.publication.route_module4',lambda *a:pytest.fail('unexpected upstream solve'))
    def forbidden(*a,**k):raise AssertionError('must not reintegrate cloud')
    monkeypatch.setattr('services.optimized_vce_link.run_optimized_vce_link',forbidden)
    native=json.loads(p.upstream_result_json);scale=native['sachs_length_scale_m']
    points=tuple(RiskPoint(point_id=f'cell:0:{i}',global_x_m=s.source_x_m+scale*v,
        global_y_m=s.source_y_m,evaluation_height_m=0) for i,v in enumerate((2.,3.,4.)))
    grid=p.dataset.grid.model_copy(update={'grid_id':'independent','points':points})
    assert all(PreparedMapper(p.dataset,grid,'identity').map(pt).value is None for pt in points)
    ticks=[];new=prepare_vce_publication(p,grid,lambda n,t:ticks.append((n,t)))
    assert ticks[-1]==(3,3)
    assert new.dataset.result_dataset_id!=p.dataset.result_dataset_id
    assert new.input_snapshot_json==p.input_snapshot_json
    assert new.upstream_result_json==p.upstream_result_json
    assert new.dataset.m4_publication_trace.physical_event_id==p.dataset.m4_publication_trace.physical_event_id
    assert p.model_dump_json()==before
    mapper=PreparedMapper(new.dataset,grid,'identity');effect=PreparedEffect(new.dataset)
    for pt in points:
        value=mapper.map(pt);radius=math.hypot(pt.global_x_m-s.source_x_m,pt.global_y_m-s.source_y_m)
        expected=dpbar_from_rbar(load_formal_tno_dataset(),s.r0,radius/scale)*s.ambient_pressure_pa_a
        assert value.value==expected
        pr=-77.1+6.91*math.log(expected)
        assert effect.evaluate(value.value,value.value_status).death_probability==pytest.approx(.5*(1+math.erf((pr-5)/math.sqrt(2))),abs=1e-15)
    assert report(new,grid)['scenarios'][0]['counts']=={'valid':3}
    assert prepare_vce_publication(new,grid)==new


def test_tno_near_far_and_boundary_are_not_filled(bundle):
    s,p,_=bundle('vce');scale=json.loads(p.upstream_result_json)['sachs_length_scale_m']
    lo,hi=p.normalized_distance_min,p.normalized_distance_max
    ratios=(lo*.99,lo*1.000001,hi*.999999,hi*1.01,lo,hi)
    points=tuple(RiskPoint(point_id=str(i),global_x_m=s.source_x_m+scale*v,global_y_m=s.source_y_m,
                          evaluation_height_m=0) for i,v in enumerate(ratios))
    grid=p.dataset.grid.model_copy(update={'points':points})
    new=prepare_vce_publication(p,grid);r=report(new,grid)
    assert r['points'][0]['reason']=='tno_near' and r['points'][0]['value'] is None
    assert r['points'][3]['reason']=='tno_far' and r['points'][3]['value'] is None
    assert r['points'][1]['reason']==r['points'][2]['reason']=='valid'
    for row in r['points']:
        assert (row['value'] is not None)==(lo<=row['rbar']<=hi)
    assert sum(r['scenarios'][0]['counts'].values())==6


def test_height_frame_integrity_cancellation_and_type(bundle):
    s,p,_=bundle('vce');grid=p.dataset.grid
    elevated=grid.model_copy(update={'points':tuple(pt.model_copy(update={'evaluation_height_m':1.5}) for pt in grid.points)})
    with pytest.raises(ValueError,match='高度0'):prepare_vce_publication(p,elevated)
    with pytest.raises(ValueError,match='坐标'):prepare_vce_publication(p,grid.model_copy(update={'crs_definition':'other'}))
    shifted=grid.model_copy(update={'points':tuple(pt.model_copy(update={'global_x_m':pt.global_x_m+1}) for pt in grid.points)})
    with pytest.raises(InterruptedError):prepare_vce_publication(p,shifted,cancel=lambda:True)
    bad=p.model_dump(mode='json');bad['dataset']['values'][0]['value']+=1
    with pytest.raises(ValueError):prepare_vce_publication(bad,grid)
    _,thermal,_=bundle('jet_fire')
    with pytest.raises(ValueError,match='VCE'):prepare_vce_publication(thermal,thermal.dataset.grid)


def test_no_implicit_upstream_solve_when_reading_diagnostics(bundle,monkeypatch):
    _,p,_=bundle('vce');grid=p.dataset.grid
    def forbidden(*a,**k):raise AssertionError('read only diagnostics invoked M4')
    monkeypatch.setattr('modules.module4_fire_explosion.publication.publish_m4_effect_field',forbidden)
    assert report(p,grid)['scenarios'][0]['valid']==len(grid.points)
