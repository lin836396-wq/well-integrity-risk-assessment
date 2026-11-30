"""M5 orchestrator: validate -> consume published effects -> IR/Ns/FN -> trace.
Phase-1 successful outputs are SCREENING_ONLY, never an engineering approval.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json

from pydantic import ValidationError

from .adapters import check_supported_source, _ingest_m4_historical_dataset
from .contracts import Issue, RiskError, RiskRequest
from .criteria import judge_individual_risk
from .effects import OWNER_PARAMETER_VERSION, evaluate_fatality, validate_effect_inputs
from .frequency import validate_frequencies
from .mapping import map_value
from .results import GroupRisk,IndividualRiskPoint,PopulationContribution,RiskContribution,RiskRunResult,ScenarioFatalities,TraceEntry
from .risk import build_fn,fn_integer,stable_sum
from .synthetic_adapter import SYNTHETIC_INTERFACE_NOTICE


def _issue(code,field,message,entity="request",severity="error",stage="input",point=None):
    return Issue(code=code,field=field,message=message,severity=severity,suggested_action="补齐受控数据或批准依据；未知值不得补零",entity_id=entity,stage=stage,point_id=point)


def _contract_errors(exc: ValidationError) -> tuple[Issue,...]:
    return tuple(_issue(e["type"] if e["type"]=="unsupported_consequence_type" else "input_contract_error",".".join(str(x) for x in e["loc"]) or "request",e["msg"]) for e in exc.errors())


def validate_risk_inputs(request: RiskRequest | dict) -> tuple[Issue,...]:
    # Explicit V1.3 dispatch. V1.2 remains historical replay, never auto-upgraded.
    if (request.get("schema_version") if isinstance(request,dict) else getattr(request,"schema_version",None)) == "m5_risk_exchange_v1.3":
        from .phase2_service import validate_risk_inputs_v13
        return validate_risk_inputs_v13(request)
    try:r=RiskRequest.model_validate(request)
    except ValidationError as exc:return _contract_errors(exc)
    issues=list(validate_frequencies(r.scenarios))
    if not r.scenarios:issues.append(_issue("scenario_set_incomplete","scenarios","Empty scenario set: no complete risk calculation"))
    sources={s.record_id:s for s in r.sources};datasets={d.result_dataset_id:d for d in r.datasets}
    effects={e.effect_config_id:e for e in r.effects};exposures={e.exposure_config_id:e for e in r.exposures}
    def source(sid,field,entity,approved=False):
        if sid not in sources:issues.append(_issue("traceability_mismatch",field,f"Missing source record {sid}",entity))
        elif approved and sources[sid].approval_status!="approved":issues.append(_issue("effect_config_unapproved",field,f"Source {sid} is not approved",entity))
    for s in r.scenarios:
        source(s.frequency_source_id,"frequency_source_id",s.scenario_id)
        source(s.probability_source_id,"probability_source_id",s.scenario_id)
        d=datasets.get(s.result_dataset_id)
        if d is None:
            issues.append(_issue("traceability_mismatch","result_dataset_id",f"Dataset {s.result_dataset_id} missing",s.scenario_id));continue
        if d.consequence_type!=s.consequence_type:issues.append(_issue("input_contract_error","consequence_type","Scenario/data consequence mismatch",s.scenario_id))
        if not s.selected_for_risk:continue
        if d.m4_publication_trace is not None:
            t=d.m4_publication_trace
            if (s.scenario_id,s.physical_event_id,s.model_variant_id)!=(t.scenario_id,t.physical_event_id,t.model_variant_id):
                issues.append(_issue("traceability_mismatch","m4_publication_trace","Scenario/event/variant differs from published effect",s.scenario_id))
            try:_ingest_m4_historical_dataset(d)
            except (RiskError,ValueError) as exc:
                issues.append(exc.issue if isinstance(exc,RiskError) else _issue("artifact_integrity_error","dataset",str(exc),s.scenario_id))
        source(d.source_record_id,"dataset.source_record_id",s.scenario_id)
        if d.grid.crs_definition!=r.risk_grid.crs_definition:issues.append(_issue("coordinate_mismatch","crs_definition","Risk and consequence CRS differ",s.scenario_id))
        effect=effects.get(s.effect_config_id);exposure=exposures.get(s.exposure_config_id)
        if s.effect_config_id is not None and effect is None:issues.append(_issue("traceability_mismatch","effect_config_id","Missing effect configuration",s.scenario_id))
        if s.exposure_config_id is not None and exposure is None:issues.append(_issue("exposure_missing","exposure_config_id","Missing exposure configuration",s.scenario_id))
        if effect:source(effect.source_record_id,"effect.source_record_id",s.scenario_id,True)
        if exposure:source(exposure.duration_source_id,"exposure.duration_source_id",s.scenario_id,True)
        try:
            check_supported_source(d);validate_effect_inputs(d,effect,exposure)
        except RiskError as exc:issues.append(exc.issue.model_copy(update={"entity_id":s.scenario_id}))
    if r.criteria:source(r.criteria.source_record_id,"criteria.source_record_id",r.criteria.criteria_config_id)
    if r.population is not None:
        members=set();ids=set();targets={p.point_id for p in r.risk_grid.points}
        for p in r.population:
            # The same member may appear in different mutually exclusive time states, never twice in one state.
            member=(p.population_state_id,p.population_membership_id)
            if member in members or (p.population_state_id,p.population_cell_id) in ids:
                issues.append(_issue("population_double_count","population_membership_id","Duplicate population membership/cell",p.population_cell_id))
            members.add(member);ids.add((p.population_state_id,p.population_cell_id))
            source(p.source_record_id,"population.source_record_id",p.population_cell_id)
            if not {a.risk_point_id for a in p.allocations}.issubset(targets):issues.append(_issue("traceability_mismatch","population.allocations","Unknown population support point",p.population_cell_id))
    return tuple(issues)


def _utc() -> str:return datetime.now(timezone.utc).isoformat()


def calculate_risk(request: RiskRequest | dict) -> RiskRunResult:
    if (request.get("schema_version") if isinstance(request,dict) else getattr(request,"schema_version",None)) == "m5_risk_exchange_v1.3":
        from .phase2_service import calculate_risk_v13
        return calculate_risk_v13(request)
    started=_utc()
    try:r=RiskRequest.model_validate(request)
    except ValidationError as exc:
        return RiskRunResult(project_id="unvalidated",calculation_run_id="unvalidated",execution_status="blocked",quality_status="INVALID",societal_quality_status="INVALID",judgement_status="NOT_JUDGED",started_at=started,finished_at=_utc(),input_sha256=None,fn_strategy="ceil_after_scenario_total_candidate",individual_risk=(),grouped_risk=(),contributions=(),scenario_fatalities=(),fn_curve=(),issues=_contract_errors(exc),traceability=())
    issues=list(validate_risk_inputs(r));input_hash=r.sha256()
    trace=[TraceEntry(key="input_contract_version",value=r.schema_version),TraceEntry(key="scenario_set_version",value=r.scenario_set_version),TraceEntry(key="operator_id",value=r.operator_id),TraceEntry(key="coordinate_reference",value=r.risk_grid.crs_definition),TraceEntry(key="risk_unit",value="a^-1"),TraceEntry(key="population_basis",value="all_present_unprotected_screening"),TraceEntry(key="fn_strategy",value=r.fn_strategy),TraceEntry(key="mapping_config_version",value=r.mapping_config_version),TraceEntry(key="owner_parameter_version",value=OWNER_PARAMETER_VERSION)]
    for name,objects in (("source",r.sources),("effect",r.effects),("exposure",r.exposures),("scenario",r.scenarios)):
        for i,obj in enumerate(objects):trace.append(TraceEntry(key=f"{name}[{i}]",value=obj.model_dump_json()))
    trace.append(TraceEntry(key="risk_grid",value=r.risk_grid.model_dump_json()))
    trace.append(TraceEntry(key="business_path",value="v1.2_historical_replay_only_not_v1.3_admission"))
    for i,p in enumerate(r.population or ()):
        trace.append(TraceEntry(key=f"population[{i}]",value=p.model_dump_json()))
    if r.criteria:trace.append(TraceEntry(key="criteria",value=r.criteria.model_dump_json()))
    else:trace.append(TraceEntry(key="criteria",value="absent; NOT_JUDGED"))
    for d in r.datasets:
        trace.append(TraceEntry(key=f"dataset:{d.result_dataset_id}",value=json.dumps(d.model_dump(mode="json",exclude={"grid","values"}),ensure_ascii=False,sort_keys=True)))
        trace.append(TraceEntry(key=f"normalized_dataset_sha256:{d.result_dataset_id}",value=d.sha256()))
    def result(status,ir=(),groups=(),contributions=(),fatalities=(),fn=(),quality="INVALID",social="INVALID"):
        return RiskRunResult(project_id=r.project_id,calculation_run_id=r.calculation_run_id,execution_status=status,quality_status=quality,societal_quality_status=social,judgement_status="NOT_JUDGED",started_at=started,finished_at=_utc(),input_sha256=input_hash,fn_strategy=r.fn_strategy,individual_risk=tuple(ir),grouped_risk=tuple(groups),contributions=tuple(contributions),scenario_fatalities=tuple(fatalities),fn_curve=tuple(fn),issues=tuple(issues),traceability=tuple(trace))
    if issues:return result("blocked")
    issues.append(_issue("phase1_screening_only","quality_status","开发实现不是正式工程风险能力批准",severity="warning"))
    if r.criteria is None or r.criteria.approval_status!="approved":issues.append(_issue("criteria_not_approved","criteria","判据未批准，保留数值但不作正式合规判定",severity="warning",stage="judgement"))
    datasets={d.result_dataset_id:d for d in r.datasets};effects={e.effect_config_id:e for e in r.effects};exposures={e.exposure_config_id:e for e in r.exposures}
    selected=sorted((s for s in r.scenarios if s.selected_for_risk),key=lambda s:(s.scenario_id,s.model_variant_id))
    contributions=[];fatalities=[];groups=[];individual=[]
    try:
        for s in selected:
            d=datasets[s.result_dataset_id]
            if d.synthetic and d.producer_module=="module4":issues.append(_issue("synthetic_m4_interface","result_dataset_id",SYNTHETIC_INTERFACE_NOTICE,s.scenario_id,"warning","ingest"))
            for code in d.source_warning_codes:
                issues.append(_issue(code,"source_warning_codes",f"Preserved upstream warning: {code}",s.scenario_id,"warning","ingest").model_copy(update={"upstream_code":code}))
            for point in r.risk_grid.points:
                mapped=map_value(d,point,r.risk_grid,r.mapping_method)
                effect_result=None;pd=None
                if mapped.value is None:
                    issues.append(_issue("coverage_incomplete","value",f"Unknown required consequence: {mapped.source_state}",s.scenario_id,stage="mapping",point=point.point_id))
                else:
                    try:
                        effect_result=evaluate_fatality(d,mapped.value,value_status=mapped.value_status,effect=effects.get(s.effect_config_id),exposure=exposures.get(s.exposure_config_id),ln_value=mapped.ln_value);pd=effect_result.death_probability
                    except RiskError as exc:
                        issues.append(exc.issue.model_copy(update={"entity_id":s.scenario_id,"point_id":point.point_id}))
                    if mapped.value_status=="natural_underflow":issues.append(_issue("natural_underflow","value","数值下溢零，不是物理无暴露证明",s.scenario_id,"warning","effect",point.point_id))
                contributions.append(RiskContribution(physical_event_id=s.physical_event_id,scenario_id=s.scenario_id,model_variant_id=s.model_variant_id,consequence_type=s.consequence_type,result_dataset_id=d.result_dataset_id,risk_point_id=point.point_id,annual_frequency=s.annual_frequency,death_probability=pd,individual_risk_a_inv=None if pd is None else s.annual_frequency*pd,source_value_keys=mapped.source_value_keys,source_state=mapped.source_state,effect_result=effect_result))
            if "societal" not in r.requested_scope:continue
            pops=[] if r.population is None else [p for p in r.population if p.population_state_id==s.population_state_id]
            pd_by_point={c.risk_point_id:c.death_probability for c in contributions if c.scenario_id==s.scenario_id}
            ledger=[]
            for p in sorted(pops,key=lambda p:p.population_cell_id):
                known=all(pd_by_point[a.risk_point_id] is not None for a in p.allocations)
                mean=stable_sum(a.weight*pd_by_point[a.risk_point_id] for a in p.allocations) if known else None
                n=None if mean is None or p.population_count is None else p.population_count*mean
                ledger.append(PopulationContribution(population_cell_id=p.population_cell_id,population_membership_id=p.population_membership_id,population_count=p.population_count,mean_death_probability=mean,expected_fatalities=n,source_record_id=p.source_record_id,spatial_mapping_record_id=p.spatial_mapping_record_id))
            complete=bool(pops) and all(p.expected_fatalities is not None for p in ledger)
            expected=stable_sum(p.expected_fatalities for p in ledger) if complete else None
            if not complete:issues.append(_issue("population_incomplete","population","缺少人口或人口支撑点后果；Ns/FN不补零",s.scenario_id,stage="aggregate"))
            population=stable_sum(p.population_count for p in ledger) if pops and all(p.population_count is not None for p in ledger) else None
            fatalities.append(ScenarioFatalities(scenario_id=s.scenario_id,physical_event_id=s.physical_event_id,annual_frequency=s.annual_frequency,expected_fatalities=expected,population_in_scope=population,fn_integer_fatalities=fn_integer(tuple(p.expected_fatalities for p in ledger),r.fn_strategy) if complete else None,fn_strategy=r.fn_strategy,quality_status="SCREENING_ONLY" if complete else "INVALID",population_contributions=tuple(ledger)))
        for point in r.risk_grid.points:
            rows=[c for c in contributions if c.risk_point_id==point.point_id]
            known=all(c.individual_risk_a_inv is not None for c in rows)
            value=stable_sum(c.individual_risk_a_inv for c in rows) if known else None
            quality="SCREENING_ONLY" if known else "INVALID"
            individual.append(IndividualRiskPoint(point=point,risk_a_inv=value,coverage_ratio=sum(c.individual_risk_a_inv is not None for c in rows)/len(rows),quality_status=quality,judgement_status=judge_individual_risk(value,point.target_category,r.criteria,quality_status=quality)))
            for kind,key in (("physical_event","physical_event_id"),("consequence_type","consequence_type"),("scenario","scenario_id")):
                bins=defaultdict(list)
                for c in rows:bins[getattr(c,key)].append(c.individual_risk_a_inv)
                for gid,vals in sorted(bins.items()):groups.append(GroupRisk(group_kind=kind,group_id=gid,risk_point_id=point.point_id,risk_a_inv=None if any(v is None for v in vals) else stable_sum(vals)))
        social="NOT_JUDGED" if "societal" not in r.requested_scope else ("SCREENING_ONLY" if all(s.expected_fatalities is not None for s in fatalities) else "INVALID")
        fn=build_fn(tuple(fatalities),r.fn_strategy) if social=="SCREENING_ONLY" else ()
        quality="SCREENING_ONLY" if all(p.risk_a_inv is not None for p in individual) else "INVALID"
        return result("succeeded",individual,groups,contributions,fatalities,fn,quality,social)
    except (RiskError,OverflowError,ValidationError) as exc:
        issues.append(exc.issue if isinstance(exc,RiskError) else _issue("numerical_error","derived_value",f"Derived result failed finite/range checks: {exc}",stage="aggregate"))
        return result("failed")
