"""V1.3 risk orchestration. Reads effects only; no upstream solver dependency.

The V1.2 service remains a version-explicit historical replay path. New requests
use this module, which shares the original mapping/Probit/population arithmetic.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
from pydantic import ValidationError

from .adapters import check_supported_source
from .publication_boundary import verified_request_publications, qualifies_formal_ir
from .contracts import Issue, RiskError
from .mapping import map_value
from .results import (TraceEntry, RiskContribution, PopulationContribution,
                      IndividualRiskPoint, GroupRisk)
from .risk import stable_sum
from .phase2_contracts import RiskRequestV13, RiskResultV13, ScenarioFatalitiesV13
from .phase2_effects import validate_phase2_effect, evaluate_phase2_fatality, exposure_audit
from .phase2_policy import (select_scenarios, selection_hash, fatalities_for_fn, positive_fatalities_evidence,
                           build_fn_v13, compare_fn_v13, judge_ir_v13, digest)


def issue(code, field, message, entity='request', severity='error', stage='input', point=None):
    return Issue(code=code,field=field,message=message,severity=severity,stage=stage,
                 entity_id=entity,point_id=point,suggested_action='提供有来源的受控数据；不补零、不重算上游、不自动归一化')


def contract_issues(exc):
    return tuple(issue('unsupported_consequence_type' if e['type']=='unsupported_consequence_type' else 'input_contract_error',
                       '.'.join(map(str,e['loc'])) or 'request',e['msg']) for e in exc.errors())


def validate_risk_inputs_v13(request: RiskRequestV13 | dict) -> tuple[Issue,...]:
    try:
        r = RiskRequestV13.model_validate(request)
    except ValidationError as exc:
        return contract_issues(exc)
    issues = []
    try:
        verified_request_publications(r)
    except RiskError as exc:
        issues.append(exc.issue)
    except (ValidationError, ValueError, OSError) as exc:
        issues.append(issue('d09_publication_invalid','m4_publications_json',str(exc)))
    try:
        select_scenarios(r)
    except RiskError as exc:
        issues.append(exc.issue)
    sources = {s.record_id:s for s in r.sources}
    datasets = {d.result_dataset_id:d for d in r.datasets}
    effects = {e.effect_config_id:e for e in r.effects}
    exposures = {e.exposure_config_id:e for e in r.exposures}
    def source(sid, entity, approved=False):
        if sid not in sources:
            issues.append(issue('traceability_mismatch','source_record_id',f'Missing source {sid}',entity))
        elif approved and sources[sid].approval_status!='approved':
            issues.append(issue('effect_config_unapproved','source_record_id',f'Unapproved source {sid}',entity))
    for tree in r.frequency_trees:
        source(tree.source_record_id,tree.frequency_allocation_group)
    if any(p.evaluation_height_m!=0 for p in r.risk_grid.points):
        issues.append(issue('spatial_domain_not_supported','evaluation_height_m','This phase is limited to ground receptors'))
    for s in r.scenarios:
        source(s.frequency_source_id,s.scenario_id)
        source(s.probability_source_id,s.scenario_id)
        if not s.selected_for_risk:
            continue  # An unselected leaf needs no consequence result.
        d = datasets.get(s.result_dataset_id)
        if d is None:
            issues.append(issue('traceability_mismatch','result_dataset_id','Selected dataset is missing',s.scenario_id))
            continue
        source(d.source_record_id,s.scenario_id)
        if d.consequence_type!=s.consequence_type:
            issues.append(issue('input_contract_error','consequence_type','Scenario/data mismatch',s.scenario_id))
        if d.grid.crs_definition!=r.risk_grid.crs_definition:
            issues.append(issue('coordinate_mismatch','crs_definition','Different source/target coordinate definitions',s.scenario_id))
        effect,exposure = effects.get(s.effect_config_id),exposures.get(s.exposure_config_id)
        if s.effect_config_id is not None and effect is None:
            issues.append(issue('traceability_mismatch','effect_config_id','Missing selected effect configuration',s.scenario_id))
        if s.exposure_config_id is not None and exposure is None:
            issues.append(issue('exposure_missing','exposure_config_id','Missing selected exposure',s.scenario_id))
        if effect:
            source(effect.source_record_id,s.scenario_id,True)
        if exposure:
            source(exposure.duration_source_id,s.scenario_id,True)
            if exposure.zero_exposure_evidence_id:
                source(exposure.zero_exposure_evidence_id,s.scenario_id,True)
        try:
            validate_phase2_effect(d,effect,exposure)
            check_supported_source(d)
            if d.producer_module=='module4' and not d.synthetic:
                if d.m4_publication_trace is None:
                    raise RiskError('continuous_m4_interface_missing','m4_publication_trace','Real M4 requires the verified D09 publication')
                t = d.m4_publication_trace
                if (s.scenario_id,s.physical_event_id,s.model_variant_id)!=(t.scenario_id,t.physical_event_id,t.model_variant_id):
                    raise RiskError('traceability_mismatch','m4_publication_trace','Scenario/event/variant do not match publication')
        except RiskError as exc:
            issues.append(exc.issue.model_copy(update={'entity_id':s.scenario_id}))
    point_ids = {p.point_id for p in r.risk_grid.points}
    seen_members,seen_cells = set(),set()
    for p in r.population or ():
        member,cell = (p.population_state_id,p.population_membership_id),(p.population_state_id,p.population_cell_id)
        if member in seen_members or cell in seen_cells:
            issues.append(issue('population_double_count','population','Duplicate member/cell in one population state',p.population_cell_id))
        seen_members.add(member);seen_cells.add(cell)
        source(p.source_record_id,p.population_cell_id)
        if not {a.risk_point_id for a in p.allocations}.issubset(point_ids):
            issues.append(issue('traceability_mismatch','population.allocations','Unknown risk support point',p.population_cell_id))
    points = {p.point_id:p for p in r.risk_grid.points}
    for target in r.target_classifications:
        old = points[target.risk_point_id].target_category
        if old is not None and old!=target.target_category:
            issues.append(issue('target_classification_conflict','target_category','Legacy point and explicit classification differ',target.risk_point_id))
        if target.source_record_id:
            source(target.source_record_id,target.risk_point_id)
    if r.criteria:
        source(r.criteria.source_record_id,r.criteria.criteria_config_id)
    q = r.ir_qualification
    if q:
        if (q.scenario_selection_hash,q.risk_grid_sha256,q.scenario_set_version)!=(selection_hash(r),r.risk_grid.sha256(),r.scenario_set_version):
            issues.append(issue('traceability_mismatch','ir_qualification','Qualification is not bound to current selection/geometry/version'))
        for sid in (q.scope_approval_source_id,q.mapping_validation_source_id,q.applicability_source_id):
            source(sid,'ir_qualification',True)
    return tuple(issues)


def calculate_risk_v13(request: RiskRequestV13 | dict) -> RiskResultV13:
    started = datetime.now(timezone.utc).isoformat()
    r = None
    selection = None
    trace,issues,audits = [],[],[]
    def result(status, individual=(), groups=(), contributions=(), fatalities=(), fn=(), comparison=None,
               ir_quality='INVALID', social='INVALID'):
        physical = dict(selection=None if selection is None else selection.model_dump(mode='json'),
                        ir=[dict(point=p.point.model_dump(mode='json'),risk_a_inv=p.risk_a_inv) for p in individual],
                        contributions=[p.model_dump(mode='json') for p in contributions],
                        fatalities=[p.model_dump(mode='json') for p in fatalities],
                        fn=[p.model_dump(mode='json') for p in fn])
        return RiskResultV13(project_id=r.project_id if r else 'unvalidated',calculation_run_id=r.calculation_run_id if r else 'unvalidated',
            execution_status=status,quality_status='INVALID' if ir_quality=='INVALID' or (r and 'societal' in r.requested_scope and social=='INVALID') else 'SCREENING_ONLY',
            societal_quality_status=social,judgement_status='NOT_JUDGED',started_at=started,
            finished_at=datetime.now(timezone.utc).isoformat(),input_sha256=r.sha256() if r else None,
            individual_risk=tuple(individual),grouped_risk=tuple(groups),contributions=tuple(contributions),
            scenario_fatalities=tuple(fatalities),fn_curve=tuple(fn),issues=tuple(issues),traceability=tuple(trace),
            selection=selection,screening_comparison=comparison,exposure_audit=tuple(audits),
            ir_quality_status=ir_quality,physical_result_sha256=digest(physical) if contributions else None)
    try:
        r = RiskRequestV13.model_validate(request)
    except ValidationError as exc:
        issues.extend(contract_issues(exc))
        return result('blocked')
    issues.extend(validate_risk_inputs_v13(r))
    trace.extend(TraceEntry(key=k,value=v) for k,v in (
        ('input_contract_version',r.schema_version),('scenario_set_version',r.scenario_set_version),
        ('input_request',r.model_dump_json()),('rounding_policy','ceil_after_scenario_total'),
        ('population_basis','all_present_unprotected_SCREENING_ONLY'),
        ('implementation_scope','restricted_phase2_not_engineering_approval')))
    if issues:
        return result('blocked')
    selection = select_scenarios(r)
    datasets = {d.result_dataset_id:d for d in r.datasets}
    effects = {e.effect_config_id:e for e in r.effects}
    exposures = {e.exposure_config_id:e for e in r.exposures}
    sources = {s.record_id:s for s in r.sources}
    targets = {t.risk_point_id:t for t in r.target_classifications}
    selected = sorted((s for s in r.scenarios if s.selected_for_risk),key=lambda s:s.scenario_id)
    points = sorted(r.risk_grid.points,key=lambda p:p.point_id)
    formal_ir = qualifies_formal_ir(r, selection)
    issues.append(issue('societal_screening_only','societal_quality_status','D06 simplified social risk is SCREENING_ONLY; criteria comparison is not formal approval',severity='warning'))
    if not formal_ir:
        issues.append(issue('ir_qualification_incomplete','ir_qualification','IR values retained; evidence/scope does not qualify a formal conclusion',severity='warning'))
    criteria = r.criteria
    if criteria is not None and sources[criteria.source_record_id].approval_status!='approved':
        criteria = None
    if criteria is None or criteria.approval_status!='approved':
        issues.append(issue('criteria_not_approved','criteria','No approved criteria; valid risk numbers remain available',severity='warning',stage='judgement'))
    contributions,fatalities,individual,groups = [],[],[],[]
    try:
        for s in selected:
            d = datasets[s.result_dataset_id]
            effect,exposure = effects.get(s.effect_config_id),exposures.get(s.exposure_config_id)
            audits.append(exposure_audit(s.scenario_id,s.consequence_type,exposure))
            for code in d.source_warning_codes:
                issues.append(issue(code,'source_warning_codes',f'Preserved upstream: {code}',s.scenario_id,'warning','ingest').model_copy(update={'upstream_code':code}))
            for point in points:
                # D09 NEVER falls through to concentration interpolation.
                method = 'identity' if d.producer_module=='module4' else r.mapping_method
                mapped = map_value(d,point,r.risk_grid,method)
                converted,pd = None,None
                if mapped.value is None:
                    issues.append(issue('coverage_incomplete','value',f'Unknown required value: {mapped.source_state}; request upstream republication',s.scenario_id,stage='mapping',point=point.point_id))
                else:
                    try:
                        converted = evaluate_phase2_fatality(d,mapped.value,value_status=mapped.value_status,effect=effect,exposure=exposure,ln_value=mapped.ln_value)
                        pd = converted.death_probability
                    except RiskError as exc:
                        issues.append(exc.issue.model_copy(update={'entity_id':s.scenario_id,'point_id':point.point_id}))
                contributions.append(RiskContribution(physical_event_id=s.physical_event_id,scenario_id=s.scenario_id,
                    model_variant_id=s.model_variant_id,consequence_type=s.consequence_type,result_dataset_id=d.result_dataset_id,
                    risk_point_id=point.point_id,annual_frequency=s.annual_frequency,death_probability=pd,
                    individual_risk_a_inv=None if pd is None else s.annual_frequency*pd,source_value_keys=mapped.source_value_keys,
                    source_state=mapped.source_state,effect_result=converted))
            if 'societal' not in r.requested_scope:
                continue
            cells = sorted((p for p in r.population or () if p.population_state_id==s.population_state_id),key=lambda p:p.population_cell_id)
            pd_by_point = {c.risk_point_id:c.death_probability for c in contributions if c.scenario_id==s.scenario_id}
            ledger = []
            for p in cells:
                mean = stable_sum(a.weight*pd_by_point[a.risk_point_id] for a in p.allocations) if all(pd_by_point[a.risk_point_id] is not None for a in p.allocations) else None
                n = None if mean is None or p.population_count is None else p.population_count*mean
                ledger.append(PopulationContribution(population_cell_id=p.population_cell_id,population_membership_id=p.population_membership_id,
                    population_count=p.population_count,mean_death_probability=mean,expected_fatalities=n,
                    source_record_id=p.source_record_id,spatial_mapping_record_id=p.spatial_mapping_record_id))
            complete = bool(cells) and all(p.expected_fatalities is not None for p in ledger)
            ns = stable_sum(p.expected_fatalities for p in ledger) if complete else None
            if not complete:
                issues.append(issue('population_incomplete','population','Unknown population/required Pd prevents complete Ns and FN',s.scenario_id,stage='aggregate'))
            total_pop = stable_sum(p.population_count for p in ledger) if cells and all(p.population_count is not None for p in ledger) else None
            evidence = positive_fatalities_evidence(ns, s, cells, contributions)
            fatalities.append(ScenarioFatalitiesV13(scenario_id=s.scenario_id,physical_event_id=s.physical_event_id,
                annual_frequency=s.annual_frequency,expected_fatalities=ns,population_in_scope=total_pop,
                expected_fatalities_underflow=bool(evidence),underflow_evidence=evidence,
                fn_integer_fatalities=fatalities_for_fn(ns,positive_underflow=bool(evidence)),fn_strategy='ceil_after_scenario_total',
                quality_status='SCREENING_ONLY' if complete else 'INVALID',population_contributions=tuple(ledger)))
        for point in points:
            rows = [c for c in contributions if c.risk_point_id==point.point_id]
            known = all(c.individual_risk_a_inv is not None for c in rows)
            value = stable_sum(c.individual_risk_a_inv for c in rows) if known else None
            quality = ('FORMAL' if formal_ir else 'SCREENING_ONLY') if known else 'INVALID'
            target = targets.get(point.point_id)
            if target is not None and (target.source_record_id is None or sources[target.source_record_id].approval_status!='approved'):
                target = None
            individual.append(IndividualRiskPoint(point=point,risk_a_inv=value,
                coverage_ratio=sum(c.individual_risk_a_inv is not None for c in rows)/len(rows),quality_status=quality,
                judgement_status=judge_ir_v13(value,target,criteria,quality_status=quality) if 'judgement' in r.requested_scope else 'NOT_JUDGED'))
            for kind,key in (('physical_event','physical_event_id'),('consequence_type','consequence_type'),('scenario','scenario_id')):
                bins = defaultdict(list)
                for c in rows:
                    bins[getattr(c,key)].append(c.individual_risk_a_inv)
                for gid,values in sorted(bins.items()):
                    groups.append(GroupRisk(group_kind=kind,group_id=gid,risk_point_id=point.point_id,
                        risk_a_inv=None if any(v is None for v in values) else stable_sum(values)))
        social = 'NOT_JUDGED' if 'societal' not in r.requested_scope else 'SCREENING_ONLY' if all(f.expected_fatalities is not None for f in fatalities) else 'INVALID'
        fn = build_fn_v13(tuple(fatalities)) if social=='SCREENING_ONLY' else ()
        comparison = compare_fn_v13(tuple(fatalities),criteria) if social=='SCREENING_ONLY' and 'judgement' in r.requested_scope else None
        if comparison and comparison.overall_status=='criterion_out_of_domain':
            issues.append(issue('criterion_out_of_domain','fn_integer_fatalities','Severity exceeds 1000; retain all frequencies, no full-domain judgement',severity='warning',stage='judgement'))
        ir_quality = 'INVALID' if any(p.risk_a_inv is None for p in individual) else 'FORMAL' if formal_ir else 'SCREENING_ONLY'
        status = 'blocked' if ir_quality=='INVALID' else 'succeeded'
        return result(status,individual,groups,contributions,fatalities,fn,comparison,ir_quality,social)
    except (RiskError,ValidationError,OverflowError,ValueError) as exc:
        issues.append(exc.issue if isinstance(exc,RiskError) else issue('numerical_error','derived',str(exc),stage='aggregate'))
        return result('failed')
