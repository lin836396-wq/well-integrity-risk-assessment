"""V197 regression: execute the real M6 personal-risk drawing branch."""
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import sys
import json

from test_risk_v14_editor import app
PHASE2_TESTS=Path(__file__).parents[1]/'module5_phase2'
if str(PHASE2_TESTS) not in sys.path:sys.path.insert(0,str(PHASE2_TESTS))
_spec=importlib.util.spec_from_file_location('v197_phase2_social_fixture',PHASE2_TESTS/'test_social_population_v155.py')
_fixture_module=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_fixture_module)
extended,target=_fixture_module.extended,_fixture_module.target
from leak_risk_desktop.m6_gis_data import SpatialContext
from leak_risk_desktop.m6_risk import RiskResultsPage
from leak_risk_desktop.m6_spatial import CoordinateFrame
from modules.module5_risk.coverage_diagnostics import coverage_report
from modules.module5_risk.independent_grid import RiskGridConfig
from modules.module5_risk.v14 import RiskRequestV14,calculate_risk_v14


class _Runs:
    owner='TEST'
    def request(self,task):
        raise KeyError(task)


def _fixture():
    q=extended([target()])
    data=q.model_dump(mode='json')
    crs=json.dumps(dict(coordinate_system_id='V197-FIXED',length_unit='m',
        x_axis_direction='east',y_axis_direction='north',
        origin_description='fixed regression origin',epsg_code=None),sort_keys=True)
    data['independent_grid']['crs_definition']=crs
    data['base']['risk_grid']['crs_definition']=crs
    for dataset in data['base']['datasets']:dataset['grid']['crs_definition']=crs
    grid=RiskGridConfig.model_validate(data['independent_grid'])
    for allocation in data['population_plan']['allocations']:
        allocation['grid_sha256']=grid.sha256()
    # A saved unknown consequence stays unknown in the result and on the map.
    data['base']['datasets'][0]['values'][1].update(
        value=None,value_status='unknown',source_state='unknown')
    q=RiskRequestV14.model_validate(data)
    result=calculate_risk_v14(q)
    population=q.population_plan.objects[0]
    population_record=SimpleNamespace(
        population_id=population.object_id,name=population.name,version=1,
        content_sha256='population-sha',maximum_people=population.total,
        geometry=SimpleNamespace(shape='point',points=(
            SimpleNamespace(x_m=population.x,y_m=population.y),)))
    source_target=q.targets[0]
    target_record=SimpleNamespace(
        target_id=source_target.target_id,name=source_target.name,version=1,
        etag='target-etag',content_sha256='target-sha',category=source_target.category,
        evaluation_height_m=source_target.height_m,capacity_people=source_target.population_count,
        population_inclusion=source_target.population_inclusion,
        geometry=SimpleNamespace(shape='point',points=(
            SimpleNamespace(x_m=source_target.x_m,y_m=source_target.y_m),)))
    grid=q.independent_grid
    context=SpatialContext(
        grid.region_id,grid.region_version,'固定风险结果',grid.crs_definition,
        CoordinateFrame(200,100,grid.xmin,grid.xmax,grid.ymin,grid.ymax),
        None,(),(population_record,),(target_record,),(),'test')
    return q,result,context


def _page(q,result,context):
    editor=SimpleNamespace(
        key=f'{q.independent_grid.region_id}:{q.independent_grid.region_version}',
        config=q.independent_grid,population_plan=q.population_plan,data={},_rows=[],host=None)
    host=SimpleNamespace(risk_page=editor,trial_runs=lambda:_Runs())
    page=RiskResultsPage(host)
    page.request=q;page.result=result;page.context=context;page.population_issues=[]
    page.coverage=coverage_report(q);page.map.smooth_risk=False
    page.contribution.addItem('所选场景合计',None)
    return page


def test_real_risk_result_draw_uses_saved_values_and_all_freshness_helpers(app):
    q,result,context=_fixture();page=_page(q,result,context)
    expected={p.point.point_id:p.risk_a_inv for p in result.result.individual_risk}
    coordinates={p.point.point_id:(p.point.global_x_m,p.point.global_y_m)
                 for p in result.result.individual_risk}
    fn_before=tuple((p.n_threshold,p.exceedance_frequency_a_inv)
                    for p in result.result.fn_curve)

    # This is the V196 failing entry.  It executes plan_basis,
    # population_basis and target_basis without replacing or mocking them.
    page.draw_ir();app.processEvents()
    assert page.values==expected
    assert sum(v is not None for v in page.values.values())==1
    assert sum(v is None for v in page.values.values())==1
    assert coordinates=={pid:((x0+x1)/2,(y0+y1)/2)
                         for pid,x0,x1,y0,y1 in q.independent_grid.cells()}
    assert page.map.values is page.values and page.map.grid==q.independent_grid
    assert page.map.context is context
    assert min(v for v in page.values.values() if v is not None)==min(
        p.risk_a_inv for p in result.result.individual_risk if p.risk_a_inv is not None)
    assert max(v for v in page.values.values() if v is not None)==max(
        p.risk_a_inv for p in result.result.individual_risk if p.risk_a_inv is not None)

    axes=len(page.map.fig.axes);values=dict(page.values)
    page.tabs.setCurrentIndex(1);page.tabs.setCurrentIndex(0);page.draw_ir();app.processEvents()
    assert page.values==values and len(page.map.fig.axes)==axes
    page.draw_fn();app.processEvents()
    assert tuple((p.n_threshold,p.exceedance_frequency_a_inv)
                 for p in result.result.fn_curve)==fn_before
    page.deleteLater();app.processEvents()
