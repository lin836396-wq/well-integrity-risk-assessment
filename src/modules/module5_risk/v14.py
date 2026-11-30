"""Versioned V1.4 extension. V1.2/V1.3 replay remains unchanged.

The envelope explicitly carries independent cells and thermal exposure policy.
Shared source, frequency, dose, criteria and publication checks are retained.
"""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Literal
import math
from pydantic import model_validator,model_serializer
from .contracts import Contract,Text,Nonnegative,RiskError
from .effects import (EffectResult,conversion_factor,log_dose_probit,probit_to_probability,
                      THERMAL_A,THERMAL_B,THERMAL_N)
from .phase2_contracts import RiskRequestV13,RiskResultV13,ScenarioFatalitiesV13,ExposureAudit
from .phase2_effects import evaluate_phase2_fatality,exposure_audit
from .phase2_service import validate_risk_inputs_v13,issue
from .phase2_policy import select_scenarios,build_fn_v13,compare_fn_v13,fatalities_for_fn,digest,positive_fatalities_evidence
from .results import RiskContribution,PopulationContribution,IndividualRiskPoint,GroupRisk,TraceEntry
from .prepared_mapping import PreparedMapper
from .prepared_effect import PreparedEffect
from .independent_grid import RiskGridConfig,PopulationAtom,RiskTarget,MAX_RISK_WORK,population_on_grid
from .scenario_frequency import evaluate,exposure_seconds,TOXIC_POLICY
from .object_population import PopulationPlan,evaluate_plan

HEIGHT_QUERY_METHODS = ('m3_snapshot_h2s_point_query_v1', 'degadis_saved_profile_h2s_point_query_v1',
                        'degadis_saved_profile_h2s_point_query_v2')

class ThermalExposure(Contract):
    scenario_id: Text
    input_time_s: Nonnegative
    basis: Text
    policy: Literal['explicit_capped_20s_v1.4']='explicit_capped_20s_v1.4'
    @property
    def effective_time_s(self):return min(self.input_time_s,20.)


class ToxicExposure(Contract):
    """Explicit risk duration, not an approval of the inherited effect profile."""
    scenario_id: Text
    input_time_s: Nonnegative
    policy: Literal['user_duration_h2s_capped_30min_v1.4']='user_duration_h2s_capped_30min_v1.4'
    @property
    def effective_time_s(self):return min(self.input_time_s,1800.)


class RiskRequestV14(Contract):
    schema_version: Literal['m5_risk_workspace_v1.4']='m5_risk_workspace_v1.4'
    base: RiskRequestV13
    independent_grid: RiskGridConfig
    thermal_exposures: tuple[ThermalExposure,...]=()
    toxic_exposures: tuple[ToxicExposure,...]=()
    population_atoms: tuple[PopulationAtom,...]=()
    population_plan: PopulationPlan | None = None
    targets: tuple[RiskTarget,...]=()
    source_tasks: tuple[Text,...]
    population_policy: Literal['area_and_exact_target_population_v1'] | None = None
    selection_basis: dict[str,dict] = {}
    steady_factors: dict[str,dict] = {}
    height_alignment: tuple[dict,...] = ()

    @model_serializer(mode='wrap')
    def compatible_serialization(self,handler):
        value=handler(self)
        # Optional extension must not change the canonical hash of existing
        # V1.4 requests/results which predate explicit toxic durations.
        if not self.toxic_exposures:value.pop('toxic_exposures',None)
        if self.population_plan is None:value.pop('population_plan',None)
        if self.population_policy is None:value.pop('population_policy',None)
        if not self.selection_basis:value.pop('selection_basis',None)
        if not self.steady_factors:value.pop('steady_factors',None)
        if not self.height_alignment:value.pop('height_alignment',None)
        return value

    @model_validator(mode='after')
    def bindings(self):
        generated,_=self.independent_grid.definition(self.targets)
        if generated!=self.base.risk_grid:raise ValueError('风险网格单元中心/目标位置与本次评价点合同不一致。')
        if self.height_alignment:
            import hashlib
            grid_hash=hashlib.sha256(generated.model_dump_json().encode()).hexdigest()
            heights=sorted({p.evaluation_height_m for p in generated.points})
            if len({a.get('source_task') for a in self.height_alignment})!=len(self.height_alignment):
                raise ValueError('扩散高度对齐记录重复。')
            for a in self.height_alignment:
                ds=[d for d in self.base.datasets if d.source_run_id==a.get('source_run_id') and d.consequence_type=='toxic_dispersion']
                if (len(ds)!=1 or a.get('source_task') not in self.source_tasks
                        or a.get('method') not in HEIGHT_QUERY_METHODS
                        or a.get('source_input_sha256')!=ds[0].input_sha256
                        or a.get('grid_sha256')!=grid_hash or a.get('evaluation_heights_m')!=heights):
                    raise ValueError('扩散高度对齐记录与当前输入、网格或来源不一致。')
        if self.independent_grid.project_id!=self.base.project_id:raise ValueError('风险网格不属于当前项目。')
        if len(set(self.source_tasks))!=len(self.source_tasks):raise ValueError('同一后果结果不能重复参与风险评价。')
        selected=[s for s in self.base.scenarios if s.selected_for_risk]
        if self.selection_basis:
            if set(self.selection_basis)!={s.scenario_id for s in selected}:
                raise ValueError('参与场景明细与选中的事故分支不一致。')
            if len(self.source_tasks)!=len(selected):
                raise ValueError('每一项选中事故分支必须绑定一个后果任务。')
            for task,scene in zip(self.source_tasks,selected):
                record=self.selection_basis[scene.scenario_id]
                if record.get('task')!=task or record.get('result_id')!=scene.result_dataset_id:
                    raise ValueError('参与场景与后果来源不一致。')
                values,probability,annual=evaluate(self.steady_factors.get(scene.scenario_id,record.get('factors',{})),scene.consequence_type)
                if (values['frequency'],probability,annual)!=(scene.release_frequency_a_inv,scene.conditional_probability,scene.annual_frequency):
                    raise ValueError('联合频率与保存的场景参数不一致。')
        toxic={s.scenario_id for s in selected if s.consequence_type=='toxic_dispersion'}
        if len({e.scenario_id for e in self.toxic_exposures})!=len(self.toxic_exposures) or not {e.scenario_id for e in self.toxic_exposures}<=toxic:
            raise ValueError('毒性暴露时间必须唯一绑定到已选毒性事故。')
        thermal={s.scenario_id for s in selected if s.consequence_type in ('jet_fire','fireball')}
        if {e.scenario_id for e in self.thermal_exposures}!=thermal or len(self.thermal_exposures)!=len(thermal):
            raise ValueError('风险评价 → 暴露参数：每个已选热事故需要单独填写暴露时间及依据。')
        if any(s.exposure_config_id is not None for s in selected if s.scenario_id in thermal):
            raise ValueError('热事故不能同时采用旧固定时间与新显式时间配置。')
        if len(selected)*len(generated.points)>MAX_RISK_WORK:
            raise ValueError(f'本次预计{len(selected)*len(generated.points):,}个场景-评价点组合，超过预算{MAX_RISK_WORK:,}；请明确调整范围或网格。')
        if len({t.target_id for t in self.targets})!=len(self.targets):raise ValueError('目标标识重复。')
        if self.base.population:
            if self.population_plan is not None:
                if self.population_atoms:raise ValueError('对象分配与旧空间人口不能重复计入。')
                expected,_=evaluate_plan(self.independent_grid,self.population_plan)
            else:
                if not self.population_atoms and not self.population_policy:raise ValueError('风险人口缺少原始空间范围，不能仅按单元序号恢复。')
                expected,_=population_on_grid(self.independent_grid,self.population_atoms)
                if not self.population_atoms and self.population_policy:expected={}
            actual={p.population_cell_id:p for p in self.base.population}
            expected_points={pid:pid for pid in expected}
            if self.population_policy:
                from .social_population import population_account
                _,extra,_=population_account(self.independent_grid,self.population_plan,self.population_atoms,self.targets)
                expected.update({pid:row[0] for pid,row in extra.items()})
                expected_points.update({pid:row[1] for pid,row in extra.items()})
            if set(actual)!=set(expected):raise ValueError('人口单元与当前独立风险网格不一致。')
            for pid,count in expected.items():
                p=actual[pid]
                if p.population_count!=count or len(p.allocations)!=1 or p.allocations[0].risk_point_id!=expected_points[pid] or p.allocations[0].weight!=1:
                    raise ValueError('人口数量或空间关联与原始资料映射不一致。')
        return self


class RiskResultV14(Contract):
    schema_version: Literal['m5_risk_result_v1.4']='m5_risk_result_v1.4'
    implementation_version: Literal['m5_independent_grid_v0.1']='m5_independent_grid_v0.1'
    input_sha256: Text
    grid: RiskGridConfig
    targets: tuple[RiskTarget,...]
    result: RiskResultV13
    status: Literal['succeeded','partial','blocked']


def validate_risk_inputs_v14(request):
    """Retain V1.3 gates, with an explicit same-frame serialization adapter."""
    from .local_frame import same_frame
    q=RiskRequestV14.model_validate(request);r=q.base
    equivalent={s.scenario_id for s in r.scenarios for d in r.datasets if s.result_dataset_id==d.result_dataset_id and same_frame(d.grid.crs_definition,r.risk_grid.crs_definition)}
    issues=[i for i in validate_risk_inputs_v13(r) if not (i.code=='coordinate_mismatch' and i.field=='crs_definition' and i.entity_id in equivalent)]
    # V1.4 extends receptor support only for traced steady H2S queries.
    # Ground-only restrictions remain for other models and legacy requests.
    selected=[s for s in r.scenarios if s.selected_for_risk]
    traced={a.get('source_dataset_id') for a in q.height_alignment if a.get('method') in HEIGHT_QUERY_METHODS}
    if (selected and all(s.consequence_type=='toxic_dispersion' for s in selected)
            and len(traced)==len(selected) and set(q.source_tasks)=={a.get('source_task') for a in q.height_alignment}
            and all(d.species_id=='H2S' and (d.model_version=='gaussian_briggs_v1.1' or
                (d.model_version,d.source_schema_version)==('degadis_diagnostic_v0.1.2','degadis_ordinary_h2s_publication_v1')) for d in r.datasets)):
        issues=[i for i in issues if not (i.code=='spatial_domain_not_supported' and i.field=='evaluation_height_m')]
    durations={e.scenario_id:e for e in q.toxic_exposures}
    datasets={d.result_dataset_id:d for d in r.datasets}
    for scene in selected:
        dataset=datasets.get(scene.result_dataset_id)
        if scene.consequence_type!='toxic_dispersion' or dataset is None:
            continue
        if (dataset.model_version!='gaussian_briggs_v1.1' and scene.scenario_id not in q.steady_factors
                and not scene.probability_definition.startswith(TOXIC_POLICY)):
            continue
        try:
            if not scene.probability_definition.startswith(TOXIC_POLICY):
                raise ValueError('旧口径稳态有毒扩散结果，请重新填写条件概率并计算风险。')
            values,probability,annual=evaluate(q.steady_factors.get(scene.scenario_id,{}),'toxic_dispersion')
            if (scene.release_frequency_a_inv,scene.conditional_probability,scene.annual_frequency)!=(values['frequency'],probability,annual):
                raise ValueError('联合频率与本次五项参数不一致。')
            duration=durations.get(scene.scenario_id)
            exposure_seconds(duration.input_time_s if duration else None)
        except ValueError as exc:
            issues.append(issue('input_contract_error','steady_toxic_branch',str(exc),scene.scenario_id))
    effects={e.effect_config_id:e for e in r.effects}
    for exposure in q.toxic_exposures:
        scenario=next(s for s in r.scenarios if s.scenario_id==exposure.scenario_id)
        effect=effects.get(scenario.effect_config_id);t=exposure.effective_time_s
        # The inherited approved profile is still checked above. Explicit zero
        # is a deliberate input, never a missing field converted to zero.
        if effect and t>0 and not effect.duration_min_s<=t<=effect.duration_max_s:
            issues.append(issue('effect_out_of_range','exposure_time_s','风险暴露时间超出已批准H₂S参数适用范围，请核对本场景暴露时间及参数配置。',scenario.scenario_id))
    return tuple(issues)


def thermal_fatality(dataset,value,status,config):
    # Validate original semantics with the old approved intensity validator;
    # the new exposure calculation is explicit and never alters old policy.
    from .effects import validate_effect_inputs
    validate_effect_inputs(dataset,None,None)
    if not math.isfinite(value) or value<0 or status not in ('valid','exact_zero','natural_underflow') or ((value==0)!=(status in ('exact_zero','natural_underflow'))):
        raise RiskError('input_contract_error','value','后果数值与有效状态不一致。')
    factor=conversion_factor(dataset.unit,'W/m²');converted=value*factor
    if not math.isfinite(converted) or (value>0 and converted==0):raise RiskError('numerical_error','heat_flux','热通量换算溢出。')
    t=config.effective_time_s
    pr=log_dose_probit(converted,t,THERMAL_A,THERMAL_B,THERMAL_N) if converted>0 and t>0 else None
    return EffectResult(death_probability=probit_to_probability(pr) if pr is not None else 0.,probit=pr,
        converted_intensity=converted,input_unit=dataset.unit,formula_unit='W/m²',conversion_factor=factor,
        exposure_time_s=t,model_name=dataset.consequence_type+'_explicit_exposure',
        parameter_version='owner_v1.4_explicit_capped_20s',value_status=status)


def calculate_risk_v14(request,progress=None,cancel=None):
    from collections import defaultdict
    from services.optimized_vce_link import check_cancel
    q=RiskRequestV14.model_validate(request);r=q.base
    issues=list(validate_risk_inputs_v14(q))
    if issues:
        raise ValueError('风险评价检查未通过：'+'；'.join(f'{i.entity_id}：{i.message}' for i in issues))
    selection=select_scenarios(r)
    start=datetime.now(timezone.utc).isoformat()
    datasets={d.result_dataset_id:d for d in r.datasets};exposures={e.exposure_config_id:e for e in r.exposures}
    effects={e.effect_config_id:e for e in r.effects};thermal={e.scenario_id:e for e in q.thermal_exposures}
    toxic={e.scenario_id:e for e in q.toxic_exposures}
    selected=sorted((s for s in r.scenarios if s.selected_for_risk),key=lambda s:s.scenario_id)
    points=sorted(r.risk_grid.points,key=lambda p:p.point_id)
    contributions=[];audits=[];fatalities=[];individual=[];groups=[]
    total=len(selected)*len(points);completed=0
    population_audit=None
    if q.population_policy:
        from .social_population import population_account
        population_audit=population_account(q.independent_grid,q.population_plan,q.population_atoms,q.targets)[2]
    for s in selected:
        d=datasets[s.result_dataset_id];effect=effects.get(s.effect_config_id);exposure=exposures.get(s.exposure_config_id)
        from .coverage_diagnostics import explain_point
        import json
        publication=next((p for raw in r.m4_publications_json for p in [json.loads(raw)] if p['dataset']['result_dataset_id']==d.result_dataset_id),None)
        mapper=PreparedMapper(d,r.risk_grid,'identity' if d.producer_module=='module4' else r.mapping_method)
        evaluator=PreparedEffect(d,effect,exposure,thermal.get(s.scenario_id))
        if s.scenario_id in toxic:
            e=toxic[s.scenario_id]
            evaluator.seconds=e.effective_time_s;evaluator.duration=e.effective_time_s/60.
            evaluator.name='h2s_explicit_risk_duration'
        if s.scenario_id in thermal:
            e=thermal[s.scenario_id]
            audits.append(ExposureAudit(scenario_id=s.scenario_id,exposure_config_id='thermal:'+s.scenario_id,
                raw_duration_s=e.input_time_s,effective_duration_s=e.effective_time_s,
                reason='explicit_thermal_20s_cap_v1.4',evidence_id=e.basis))
        elif s.scenario_id in toxic:
            e=toxic[s.scenario_id]
            audits.append(ExposureAudit(scenario_id=s.scenario_id,exposure_config_id='risk-toxic:'+s.scenario_id,
                raw_duration_s=e.input_time_s,effective_duration_s=e.effective_time_s,
                reason=e.policy,evidence_id='explicit_input_in_request:'+s.scenario_id))
        else:audits.append(exposure_audit(s.scenario_id,s.consequence_type,exposure))
        for point in points:
            check_cancel(cancel)
            mapped=mapper.map(point)
            converted=None
            if mapped.value is None:
                detail=explain_point(d,point,mapped,publication)
                text=detail['reason_cn']+f'；位置({point.global_x_m:g},{point.global_y_m:g},{point.evaluation_height_m:g}) m。'
                if 'rbar' in detail:text+=f'距中心{detail["radius_m"]:.6g} m；无量纲距离{detail["rbar"]:.6g}，允许{detail["rbar_min"]:g}～{detail["rbar_max"]:g}，不外推。'
                issues.append(issue('coverage_incomplete','value',text,s.scenario_id,point=point.point_id,stage='mapping'))
            else:
                try:
                    converted=evaluator.evaluate(mapped.value,mapped.value_status,mapped.ln_value)
                except RiskError as exc:issues.append(exc.issue.model_copy(update={'entity_id':s.scenario_id,'point_id':point.point_id}))
            pd=converted.death_probability if converted else None
            contributions.append(RiskContribution(physical_event_id=s.physical_event_id,scenario_id=s.scenario_id,
                model_variant_id=s.model_variant_id,consequence_type=s.consequence_type,result_dataset_id=d.result_dataset_id,
                risk_point_id=point.point_id,annual_frequency=s.annual_frequency,death_probability=pd,
                individual_risk_a_inv=s.annual_frequency*pd if pd is not None else None,
                source_value_keys=mapped.source_value_keys,source_state=mapped.source_state,effect_result=converted))
            completed+=1
            if progress and (completed==total or completed%max(1,total//100)==0):
                progress(dict(stage='正在汇总风险贡献',completed=completed,total=total,message=f'已处理{completed}/{total}个场景评价点'))
        if 'societal' not in r.requested_scope:continue
        pdmap={c.risk_point_id:c.death_probability for c in contributions if c.scenario_id==s.scenario_id}
        ledger=[]
        for p in r.population or ():
            if p.population_state_id!=s.population_state_id:continue
            mean=math.fsum(a.weight*pdmap[a.risk_point_id] for a in p.allocations) if all(pdmap[a.risk_point_id] is not None for a in p.allocations) else None
            expected=None if mean is None or p.population_count is None else mean*p.population_count
            # Explicitly confirmed zero people contributes zero deaths even if
            # the consequence is unknown. The IR/coverage remains unknown.
            if q.population_policy and p.population_count==0:expected=0.
            if q.population_policy and p.population_count and mean is None:
                issues.append(issue('population_effect_missing','death_probability',
                    f'人口来源 {p.population_membership_id}：{p.population_count:g}人所在位置的后果未知；请核对上游有效域和评价高度，不补零。',s.scenario_id,point=p.allocations[0].risk_point_id))
            ledger.append(PopulationContribution(population_cell_id=p.population_cell_id,population_membership_id=p.population_membership_id,
                population_count=p.population_count,mean_death_probability=mean,
                expected_fatalities=expected,
                source_record_id=p.source_record_id,spatial_mapping_record_id=p.spatial_mapping_record_id))
        ns=math.fsum(p.expected_fatalities for p in ledger) if ledger and all(p.expected_fatalities is not None for p in ledger) else None
        if population_audit is not None and population_audit['issues']:
            ns=None
            for problem in population_audit['issues']:
                issues.append(issue('population_incomplete','population_sources',problem,s.scenario_id))
        elif not q.population_policy and any(t.population_inclusion!='included_no_repeat' for t in q.targets):
            ns=None
            issues.append(issue('population_incomplete','targets','防护目标人口尚未确认已纳入，社会风险未形成完整结果。',s.scenario_id))
        evidence = positive_fatalities_evidence(ns, s, r.population or (), contributions)
        fatalities.append(ScenarioFatalitiesV13(scenario_id=s.scenario_id,physical_event_id=s.physical_event_id,
            annual_frequency=s.annual_frequency,expected_fatalities=ns,expected_fatalities_underflow=bool(evidence),
            underflow_evidence=evidence,fn_integer_fatalities=fatalities_for_fn(ns,positive_underflow=bool(evidence)),
            population_in_scope=math.fsum(p.population_count for p in ledger) if ledger and all(p.population_count is not None for p in ledger) else None,
            fn_strategy='ceil_after_scenario_total',quality_status='SCREENING_ONLY' if ns is not None else 'INVALID',population_contributions=tuple(ledger)))
    by_point=defaultdict(list)
    for c in contributions:by_point[c.risk_point_id].append(c)
    for point in points:
        rows=by_point[point.point_id]
        known=all(c.individual_risk_a_inv is not None for c in rows)
        individual.append(IndividualRiskPoint(point=point,risk_a_inv=math.fsum(c.individual_risk_a_inv for c in rows) if known else None,
            coverage_ratio=sum(c.individual_risk_a_inv is not None for c in rows)/len(rows),
            quality_status='SCREENING_ONLY' if known else 'INVALID',judgement_status='NOT_JUDGED'))
        for c in rows:groups.append(GroupRisk(group_kind='scenario',group_id=c.scenario_id,risk_point_id=point.point_id,risk_a_inv=c.individual_risk_a_inv))
    social='NOT_JUDGED' if 'societal' not in r.requested_scope else 'SCREENING_ONLY' if all(s.expected_fatalities is not None for s in fatalities) else 'INVALID'
    fn=build_fn_v13(tuple(fatalities)) if social=='SCREENING_ONLY' else ()
    criteria=r.criteria
    if criteria and (criteria.approval_status!='approved' or next(s for s in r.sources if s.record_id==criteria.source_record_id).approval_status!='approved'):criteria=None
    comparison=compare_fn_v13(tuple(fatalities),criteria) if social=='SCREENING_ONLY' and criteria is not None else None
    complete=all(p.risk_a_inv is not None for p in individual) and social!='INVALID'
    status='succeeded' if complete else 'partial' if any(p.risk_a_inv is not None for p in individual) else 'blocked'
    issues.append(issue('screening_only','scope','所选场景筛查结果；未获得正式工程合规资格。',severity='warning'))
    result=RiskResultV13(project_id=r.project_id,calculation_run_id=r.calculation_run_id,execution_status='succeeded' if complete else 'blocked',
        quality_status='SCREENING_ONLY' if complete else 'INVALID',societal_quality_status=social,judgement_status='NOT_JUDGED',
        started_at=start,finished_at=datetime.now(timezone.utc).isoformat(),input_sha256=q.sha256(),fn_strategy='ceil_after_scenario_total',individual_risk=tuple(individual),
        grouped_risk=tuple(groups),contributions=tuple(contributions),scenario_fatalities=tuple(fatalities),fn_curve=fn,issues=tuple(issues),
        traceability=(TraceEntry(key='input_contract_version',value=q.schema_version),TraceEntry(key='input_request_v1.4',value=q.model_dump_json()),),
        selection=selection,screening_comparison=comparison,exposure_audit=tuple(audits),
        ir_quality_status='SCREENING_ONLY' if all(p.risk_a_inv is not None for p in individual) else 'INVALID',
        physical_result_sha256=digest([c.model_dump(mode='json') for c in contributions]))
    return RiskResultV14(input_sha256=q.sha256(),grid=q.independent_grid,targets=q.targets,result=result,status=status)
