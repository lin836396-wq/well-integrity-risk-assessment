"""Internal V1.3 risk request adapter; explicit population support, no solver.

Only one physical consequence is selected per request. Residual branch mass is
retained. User-confirmed test exposure is not engineering qualification.
"""
from uuid import uuid4
import math
from .trial_service import raw,sha
from .m1_population import PopulationTargetManager
from modules.module5_risk.phase2_contracts import RiskRequestV13
from modules.module1_basic_data.population_targets import LocalGeometry,LocalPoint,geometries_overlap

def population_sources(session, region_id, version):
    manager=PopulationTargetManager(session)
    return (*manager.list_population(region_id,version),*manager.list_targets(region_id,version))

def supports(record,point):
    if hasattr(record,'evaluation_height_m') and record.evaluation_height_m!=point.evaluation_height_m:return False
    if point.global_x_m<0 or point.global_y_m<0:return False
    p=LocalGeometry(shape='point',points=(LocalPoint(x_m=point.global_x_m,y_m=point.global_y_m),))
    return geometries_overlap(record.geometry,p)

def make_risk_request(runs, task, *, frequency, probability, residual, basis,
                      population_record=None, allocations=None, exposure_s=None,
                      concentration_min=None,concentration_max=None, confirm_test=False):
    if not confirm_test or not basis.strip():raise ValueError('请填写频率和概率依据，并确认仅作内测。')
    from .vce_center_state import stale_reason
    changed=stale_reason(runs,task)
    if changed:raise ValueError(changed)
    for value in (frequency,probability,residual):
        if type(value) not in (int,float) or not math.isfinite(value) or value<0:raise ValueError('频率及概率必须为有限非负数。')
    if probability>1 or residual>1 or abs(probability+residual-1)>1e-10:raise ValueError('本次分支概率与未计入分支概率合计应为1。')
    d=runs.dataset(task)
    if d.consequence_type=='toxic_dispersion':
        raise ValueError('H₂S分布可查看，但风险计算还需要经实际审核的暴露依据与毒性参数适用范围。本内测界面不能代为批准；请先补齐工程依据。')
    if any(p.evaluation_height_m!=0 for p in d.grid.points):raise ValueError('当前风险模块仅支持地面评价点；请使用评价高度0 m的后果结果。')
    r,state=runs.read(task);sid=d.source_scenario_id;trace=d.m4_publication_trace
    event=trace.physical_event_id if trace else sid
    variant=trace.model_variant_id if trace else d.model_version
    token=uuid4().hex; source='trial-driver-'+token
    src=dict(record_id=source,version='internal-v1',locator='内测用户输入：'+basis,
             sha256_value=sha(raw(dict(frequency=frequency,probability=probability,residual=residual,basis=basis))),
             approval_status='draft',approval_record_id=None)
    sources=[src,dict(record_id=d.source_record_id,version='internal-v1',locator=str(runs.root/task/'dataset.json'),
                     sha256_value=sha((runs.root/task/'dataset.json').read_bytes()),approval_status='draft',approval_record_id=None)]
    cells=[]
    if population_record is not None:
        # Re-read exact record through project/region-scoped manager before use.
        current=population_sources(runs.session(),population_record.region.region_id,population_record.region.region_version)
        if population_record not in current:raise ValueError('人口资料已经改变，请重新选择。')
        if hasattr(population_record,'population_inclusion') and population_record.population_inclusion!='not_included_separate':
            raise ValueError('该目标已计入其他人口或归属未确认，不能重复计入人数。')
        count=getattr(population_record,'maximum_people',getattr(population_record,'capacity_people',None))
        if count is None:raise ValueError('所选人口资料缺少人数，不能补零。')
        points={p.point_id:p for p in d.grid.points}
        allocations=allocations or {}
        if not allocations:raise ValueError('请选择人口范围内的计算点并明确分配人数。')
        for pid,value in allocations.items():
            if pid not in points or not supports(population_record,points[pid]):raise ValueError('人口分配点不在该资料的范围或评价高度内。')
            if type(value) not in (int,float) or not math.isfinite(value) or value<0:raise ValueError('分配人数必须为有限非负数。')
        if not math.isclose(math.fsum(allocations.values()),count,rel_tol=1e-12,abs_tol=1e-9):raise ValueError('分配人数合计必须等于所选资料人数；未分配不表示零人口。')
        record_id=getattr(population_record,'population_id',getattr(population_record,'target_id',''))
        popsource='population-'+record_id
        sources.append(dict(record_id=popsource,version=str(population_record.version),locator='模块1已保存人口资料；仅本选定范围',
                            sha256_value=population_record.content_sha256,approval_status='draft',approval_record_id=None))
        weights={pid:value/count for pid,value in allocations.items()} if count else {next(iter(allocations)):1.0}
        cells=[dict(population_cell_id=record_id,population_membership_id=record_id,population_version=str(population_record.version),
            population_state_id='selected_population',population_count=count,source_record_id=popsource,
            spatial_mapping_record_id='explicit-user-allocation-'+sha(raw(allocations)),
            allocations=[dict(risk_point_id=pid,weight=v) for pid,v in weights.items()],exposure_group='unprotected',occupancy_basis='all_present')]
    effects=[];exposures=[]
    scenario=dict(physical_event_id=event,scenario_id=sid,model_variant_id=variant,consequence_type=d.consequence_type,
        frequency_source_id=source,frequency_allocation_group=event,mutual_exclusion_group=event,
        conditional_probability=probability,annual_frequency=frequency*probability,release_frequency_a_inv=frequency,
        probability_source_id=source,probability_definition='用户指定单个联合末端分支，剩余概率显式保留',factor_ids=('joint_leaf',),
        selected_for_risk=True,result_dataset_id=d.result_dataset_id,effect_config_id='H2S' if effects else None,
        exposure_config_id='exposure' if exposures else None,population_state_id='selected_population' if cells else None,
        release_scenario_id=event,event_branch_id=d.consequence_type,met_bin_id='selected_consequence_conditions')
    publications=()
    if trace:publications=((runs.root/task/'publication.json').read_text(encoding='utf-8'),)
    request=RiskRequestV13(schema_version='m5_risk_exchange_v1.3',project_id=runs.owner,calculation_run_id=token,
        scenario_set_version='internal-selected-'+task,operator_id='interactive-internal-user',risk_grid=d.grid,
        scenarios=(scenario,),datasets=(d,),sources=tuple(sources),effects=tuple(effects),exposures=tuple(exposures),
        population=tuple(cells) if cells else None,criteria=None,mapping_method='identity',mapping_config_version='explicit_selected_points_v1',
        requested_scope=('ir','societal') if cells else ('ir',),selected_scenario_ids=(sid,),
        frequency_trees=(dict(frequency_allocation_group=event,release_scenario_id=event,exhaustive=residual==0,
                            residual_probability=residual,source_record_id=source),),target_classifications=(),ir_qualification=None,
        m4_publications_json=publications)
    return request
