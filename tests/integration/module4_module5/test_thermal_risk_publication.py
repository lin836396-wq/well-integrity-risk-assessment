import json
import math
from types import SimpleNamespace
import pytest
from modules.module5_risk.contracts import RiskPoint
from modules.module5_risk.prepared_mapping import PreparedMapper
from modules.module5_risk.coverage_diagnostics import coverage_report
from services.thermal_risk_publication import prepare_thermal_publication


def independent_grid(s,p,radii):
    return p.dataset.grid.model_copy(update={'grid_id':'risk-new','points':tuple(
        RiskPoint(point_id=f'cell:0:{i}',global_x_m=s.source_x_m+r,global_y_m=s.source_y_m,
                  evaluation_height_m=0) for i,r in enumerate(radii))})


@pytest.mark.parametrize('kind',['jet_fire','fireball'])
def test_risk_points_use_original_kernel_and_frozen_input(bundle,kind,monkeypatch):
    s,p,_=bundle(kind);before=p.model_dump_json();radii=(11.,31.,73.)
    monkeypatch.setattr('modules.module4_fire_explosion.publication.route_module4',lambda *a:pytest.fail('unexpected upstream solve'))
    grid=independent_grid(s,p,radii)
    assert all(PreparedMapper(p.dataset,grid,'identity').map(pt).value is None for pt in grid.points)
    progress=[];new=prepare_thermal_publication(p,grid,lambda n,t:progress.append((n,t)))
    assert progress[-1]==(3,3) and new.dataset.unit=='W/m²'
    assert new.input_snapshot_json==p.input_snapshot_json and new.upstream_result_json==p.upstream_result_json
    assert new.dataset.source_run_id==p.dataset.source_run_id
    assert new.dataset.m4_publication_trace.physical_event_id==p.dataset.m4_publication_trace.physical_event_id
    assert p.model_dump_json()==before and new.dataset.result_dataset_id!=p.dataset.result_dataset_id
    native=json.loads(p.upstream_result_json)
    if kind=='jet_fire':
        from modules.module4_fire_explosion.jet_fire import vertical_radiation_parameters,vertical_heat_flux_kw_m2
        expected=[vertical_heat_flux_kw_m2(r,*vertical_radiation_parameters(s))*1000 for r in radii]
    else:
        from modules.module4_fire_explosion.fireball import fireball_heat_flux_kw_m2
        expected=[fireball_heat_flux_kw_m2(r,native['fireball_center_height_m'],native['maximum_diameter_m'],
                  native['surface_emissive_power_kw_m2'],native['water_vapor_partial_pressure_pa'])*1000 for r in radii]
    assert [v.value for v in new.dataset.values]==pytest.approx(expected,rel=1e-12)
    assert prepare_thermal_publication(new,grid)==new
    assert prepare_thermal_publication(p,grid).dataset.artifact_sha256==new.dataset.artifact_sha256


def test_jet_singularity_and_distance_limit_remain_unknown(bundle):
    s,p,_=bundle('jet_fire');g=independent_grid(s,p,(0.,20.,s.max_calculation_distance_m+1))
    new=prepare_thermal_publication(p,g)
    assert [v.source_state for v in new.dataset.values]==['source_singularity','within_model_domain','outside_configured_distance']
    assert new.dataset.values[0].value is None and new.dataset.values[2].value is None
    r=coverage_report(SimpleNamespace(base=SimpleNamespace(datasets=(new.dataset,),risk_grid=g,sources=(),
                      mapping_method='identity',m4_publications_json=(new.model_dump_json(),))))
    assert r['scenarios'][0]['valid']==1 and 'TNO有效地面距离' not in r['scenarios'][0]['message']


@pytest.mark.parametrize('kind',['jet_fire','fireball'])
def test_frame_height_integrity_cancel_and_historical_unknown(bundle,kind,monkeypatch):
    s,p,_=bundle(kind);g=independent_grid(s,p,(11.,31.))
    with pytest.raises(ValueError,match='坐标'):prepare_thermal_publication(p,g.model_copy(update={'crs_definition':'other'}))
    high=g.model_copy(update={'points':tuple(pt.model_copy(update={'evaluation_height_m':1.5}) for pt in g.points)})
    with pytest.raises(ValueError,match='高度0'):prepare_thermal_publication(p,high)
    with pytest.raises(InterruptedError):prepare_thermal_publication(p,g,cancel=lambda:True)
    bad=p.model_dump(mode='json');bad['dataset']['values'][0]['value']+=1
    with pytest.raises(ValueError):prepare_thermal_publication(bad,g)
    def forbidden(*a,**kw):pytest.fail('existing point publication must not recalculate')
    monkeypatch.setattr('modules.module4_fire_explosion.publication.publish_m4_effect_field',forbidden)
    assert prepare_thermal_publication(p,p.dataset.grid)==p


def test_other_model_rejected(bundle):
    _,p,_=bundle('vce')
    with pytest.raises(ValueError,match='喷射火和火球'):prepare_thermal_publication(p,p.dataset.grid)
