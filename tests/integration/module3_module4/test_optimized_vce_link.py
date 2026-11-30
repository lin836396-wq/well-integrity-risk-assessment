"""V140: independent frozen-integrator comparisons, not screening self-tests."""
import importlib.util
from dataclasses import asdict
from pathlib import Path
import numpy as np
import pytest
from services.optimized_vce_link import (run_optimized_vce_link,ColumnQueries,LinkBudgetError,LinkCancelled)
from services import module3_vce_adapter as old
from leak_risk_desktop.flammable_projection import cell_geometry

spec=importlib.util.spec_from_file_location('legacy_v140',Path(__file__).with_name('test_steady_gaussian_vce_link.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)


@pytest.mark.parametrize('updates',[
    {},{'source_height_m':20.},
    {'source_height_m':1.5,'stability_class':'F'},
    {'release_rate_kg_s':500.},
    {'wind_x_m_s':2.,'wind_y_m_s':2.},
    {'domain_x_max_m':32.5,'release_rate_kg_s':80.},
])
def test_same_cells_intervals_volume_boundaries_and_tno(updates):
    s=h.linked_snapshot(x_max=102.5).model_copy(update=updates)
    m3=h.run_dispersion(s)
    expected=old.run_steady_gaussian_vce_link(s,h.options(),module3_result=m3)
    actual,p=run_optimized_vce_link(s,h.options(),module3_result=m3)
    assert actual.summary==expected.summary
    assert actual.cell_details==expected.cell_details
    assert actual.boundary_hits==expected.boundary_hits
    assert actual.downstream_vce_result==expected.downstream_vce_result
    assert p['stats']['refined_cells']<=p['stats']['original_cells']
    assert {(c['cell_i'],c['cell_j']) for c in p['positive_cells']}=={
        (c.cell_i,c.cell_j) for c in expected.cell_details if c.intervals}


def test_all_height_bound_against_frozen_queries_including_elevated_peak():
    s=h.linked_snapshot().model_copy(update={'source_height_m':40.,'release_rate_kg_s':500.})
    limits=old.calculate_ch4_h2s_mixture_limits(s.components);molar=old.mixture_molar_mass_kg_mol(s)
    q=ColumnQueries(s,limits,molar,h.options().vertical_search)
    for x in (1.,5.,25.,80.,200.):
        for y in (-10.,0.,10.):
            bound=q.bounds([x],[y])[0]
            for z in (0.,1.,39.9,40.,40.1,80.,10000.):
                c=old.mass_concentration_to_volume_percent(float(old.evaluate_steady_mixture_kg_m3(s,x,y,z)),
                   s.ambient_temperature_k,molar,s.ambient_pressure_pa)
                assert c<=bound


def test_no_cloud_preserves_no_result_error():
    s=h.linked_snapshot(rate=1e-8);m3=h.run_dispersion(s)
    for runner in (old.run_steady_gaussian_vce_link,run_optimized_vce_link):
        with pytest.raises(old.M3VceLinkError) as caught:runner(s,h.options(),module3_result=m3)
        assert caught.value.code=='no_flammable_volume'


def test_budget_is_candidate_not_original_and_cancel_is_cooperative():
    s=h.linked_snapshot();m3=h.run_dispersion(s);events=[]
    _,p=run_optimized_vce_link(s,h.options(),module3_result=m3,fine_cell_limit=10,progress_callback=events.append)
    assert p['stats']['original_cells']>10>=p['stats']['refined_cells']
    with pytest.raises(LinkBudgetError,match='筛选后仍需精算'):
        run_optimized_vce_link(s,h.options(),module3_result=m3,fine_cell_limit=1)
    def cancel():return any(e['stage']=='正在精算可燃区间与体积' for e in progress)
    progress=[]
    with pytest.raises(LinkCancelled):run_optimized_vce_link(s,h.options(),module3_result=m3,progress_callback=progress.append,cancel_check=cancel)
    assert [e['completed'] for e in events if e['stage']=='正在精算可燃区间与体积']==list(range(9))


def test_cell_outline_preserves_holes_and_disconnected_islands():
    occupied=[(i,j) for i in range(3) for j in range(3) if (i,j)!=(1,1)]+[(4,4)]
    p=dict(x_edges_m=list(range(6)),y_edges_m=list(range(6)),positive_cells=[dict(cell_i=i,cell_j=j) for i,j in occupied])
    polygons,edges=cell_geometry(p)
    assert len(polygons)==9 and len(edges)==20  # 12 outer + 4 hole + 4 island
    assert ((1,1),(2,1)) in edges or ((2,1),(1,1)) in edges


def test_near_source_over_ufl_and_multiple_vertical_intervals_not_discarded():
    s=h.linked_snapshot(rate=80).model_copy(update={'source_height_m':5.})
    limits=old.calculate_ch4_h2s_mixture_limits(s.components);molar=old.mixture_molar_mass_kg_mol(s)
    q=ColumnQueries(s,limits,molar,h.options().vertical_search)
    found=False
    for x in (5.,10.,20.,30.,40.):
        expected=old._cell_interval_result(s,x,0.,limits,molar,h.options().vertical_search)
        actual=q.column(x,0.)
        assert actual.intervals==expected.intervals
        if len(expected.intervals)>1:
            found=True;assert q.bounds([x],[0.])[0]>limits.ufl_vol_percent
    assert found
