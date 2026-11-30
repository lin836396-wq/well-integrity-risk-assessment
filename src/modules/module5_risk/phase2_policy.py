"""V1.3 selection, frequency and criteria policy; no consequence computation."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import hashlib
import json
import math

from .contracts import RiskError, number
from .frequency import PROBABILITY_TOLERANCE, FREQUENCY_ATOL, FREQUENCY_RTOL
from .phase2_contracts import (CriteriaV13, RiskRequestV13, SelectionRecord,
    SelectionEntry, ScenarioFatalitiesV13, FNCurvePointV13, ScreeningComparison,
    FNComparisonPoint, TargetClassification)
from .risk import stable_sum


def digest(data) -> str:
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                    allow_nan=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def selection_hash(request: RiskRequestV13) -> str:
    return digest(dict(scenario_set_version=request.scenario_set_version,
                       selected_scenario_ids=sorted(request.selected_scenario_ids)))


def select_scenarios(request: RiskRequestV13) -> SelectionRecord:
    """Validate the FULL registered flat tree, then account for selection.

    Alternative models are counted once in the tree and at most once in risk.
    Input probabilities/frequencies are never normalized or replaced.
    """
    r = RiskRequestV13.model_validate(request)
    leaves = defaultdict(list)
    groups = defaultdict(list)
    variant_groups = {}
    release_groups = {}
    trees = {t.frequency_allocation_group:t for t in r.frequency_trees}
    def fail(code, field, message):
        raise RiskError(code, field, message, stage='aggregate')
    for s in sorted(r.scenarios, key=lambda x:x.scenario_id):
        if len(set(s.factor_ids)) != len(s.factor_ids):
            fail('probability_balance_error', 'factor_ids', 'Repeated factor on a joint-leaf path')
        previous = variant_groups.setdefault(s.mutual_exclusion_group, s.leaf_key)
        if previous != s.leaf_key:
            fail('duplicate_physical_event', 'mutual_exclusion_group', 'One alternative group cannot contain different terminal leaves')
        previous = release_groups.setdefault(s.release_scenario_id, s.frequency_allocation_group)
        if previous != s.frequency_allocation_group:
            fail('duplicate_physical_event', 'frequency_allocation_group', 'A release cannot acquire duplicate base frequency groups')
        expected = s.release_frequency_a_inv * s.conditional_probability
        if not math.isclose(expected, s.annual_frequency, rel_tol=FREQUENCY_RTOL, abs_tol=FREQUENCY_ATOL):
            fail('risk_balance_error', 'annual_frequency', 'Leaf frequency must equal base frequency times the supplied joint probability')
        leaves[s.leaf_key].append(s)
    chosen_leaves = set()
    for key, rows in leaves.items():
        first = rows[0]
        identity = lambda s:(s.consequence_type, s.mutual_exclusion_group, s.frequency_allocation_group,
            s.release_frequency_a_inv, s.annual_frequency, s.conditional_probability,
            s.frequency_source_id, s.probability_source_id, s.factor_ids)
        if any(identity(s) != identity(first) for s in rows):
            fail('duplicate_physical_event', 'physical_leaf', 'Alternative models or sequential effects do not describe one identical terminal leaf')
        if len({s.model_variant_id for s in rows}) != len(rows) or sum(s.selected_for_risk for s in rows)>1:
            fail('duplicate_physical_event', 'selected_scenario_ids', 'At most one source/model per physical leaf; no joint sequential-effect model is approved')
        if any(s.selected_for_risk for s in rows):
            chosen_leaves.add(key)
        groups[first.frequency_allocation_group].append(first)
    if set(groups) != set(trees):
        fail('probability_balance_error', 'frequency_trees', 'Each base-frequency group needs exactly one explicit full-tree scope')
    residual_frequencies = []
    for group, rows in groups.items():
        tree,first = trees[group],rows[0]
        if any((s.release_scenario_id,s.release_frequency_a_inv,s.frequency_source_id) !=
               (tree.release_scenario_id,first.release_frequency_a_inv,first.frequency_source_id) for s in rows):
            fail('probability_balance_error', 'frequency_allocation_group', 'Tree mixes release identity or base frequency')
        total = stable_sum(s.conditional_probability for s in rows)
        if abs(stable_sum((total,tree.residual_probability))-1) > PROBABILITY_TOLERANCE:
            fail('probability_balance_error', 'conditional_probability', 'Registered leaves plus explicit residual do not conserve probability')
        residual = first.release_frequency_a_inv * tree.residual_probability
        total_f = stable_sum([s.annual_frequency for s in rows]+[residual])
        if not math.isclose(total_f,first.release_frequency_a_inv,rel_tol=FREQUENCY_RTOL,abs_tol=FREQUENCY_ATOL):
            fail('risk_balance_error', 'annual_frequency', 'Full registered tree does not conserve frequency')
        residual_frequencies.append(residual)
    selected = [s for s in r.scenarios if s.selected_for_risk]
    omitted = [SelectionEntry(scenario_id=s.scenario_id,annual_frequency_a_inv=s.annual_frequency,
        model_alternative_of_selected_leaf=s.leaf_key in chosen_leaves)
        for s in sorted(r.scenarios,key=lambda s:s.scenario_id) if not s.selected_for_risk]
    complete = len(chosen_leaves)==len(leaves) and all(t.residual_probability==0 and t.exhaustive for t in r.frequency_trees)
    scope = 'single' if len(selected)==1 else 'complete_set' if complete else 'user_selected_subset'
    return SelectionRecord(selected_scenario_ids=tuple(sorted(r.selected_scenario_ids)), omitted=tuple(omitted),
        scenario_selection_hash=selection_hash(r), calculation_scope=scope,
        selected_frequency_a_inv=stable_sum(s.annual_frequency for s in selected),
        omitted_physical_leaf_frequency_a_inv=stable_sum(rows[0].annual_frequency for k,rows in leaves.items() if k not in chosen_leaves),
        residual_frequency_a_inv=stable_sum(residual_frequencies),physical_leaf_coverage_complete=complete)


def ignition_leaf_probabilities(p_imm: float, p_delay_given_no_imm: float) -> tuple[float,float,float]:
    """Conditional delay only; never apply this to already-joint leaf probabilities."""
    a,b = number(p_imm),number(p_delay_given_no_imm)
    if not 0<=a<=1 or not 0<=b<=1:
        raise RiskError('probability_balance_error','ignition','Probabilities must be within [0,1]')
    return a,(1-a)*b,(1-a)*(1-b)


def fixed_installation_category1_probability(*, installation_type: str, flammable_category: str,
                                           applicability_record_id: str) -> float:
    """Explicit table F.1 lookup, not inferred from consequence type."""
    if installation_type != 'fixed_installation' or flammable_category != '1' or type(applicability_record_id) is not str or not applicability_record_id.strip():
        raise RiskError('applicability_unapproved','ignition','Explicit fixed installation/category 1 applicability required')
    return 0.065


def positive_fatalities_evidence(expected, scenario, population, contributions):
    """A finite Probit has positive normal CDF even when erfc rounds to zero."""
    if expected != 0:
        return ()
    positive = {c.risk_point_id for c in contributions if c.scenario_id == scenario.scenario_id
                and c.effect_result is not None and (c.death_probability > 0 or c.effect_result.probit is not None)}
    return tuple((p.population_membership_id, a.risk_point_id)
                 for p in population if p.population_state_id == scenario.population_state_id and p.population_count
                 for a in p.allocations if a.weight > 0 and a.risk_point_id in positive)


def fatalities_for_fn(expected: float | None, *, positive_underflow=False) -> int | None:
    if expected is None:
        return None
    value = number(expected)
    if value < 0:
        raise RiskError('range_error','expected_fatalities','Negative expected fatalities')
    return 1 if value == 0 and positive_underflow else math.ceil(value)


def build_fn_v13(rows: tuple[ScenarioFatalitiesV13,...]) -> tuple[FNCurvePointV13,...]:
    rows = tuple(ScenarioFatalitiesV13.model_validate(s) for s in rows)
    if not rows:
        raise RiskError('scenario_set_incomplete','scenario_fatalities','No selected scenarios; not a successful zero FN')
    if len({s.scenario_id for s in rows}) != len(rows):
        raise RiskError('duplicate_physical_event','scenario_id','Repeated FN scenario')
    for s in rows:
        if s.expected_fatalities is None or any(p.expected_fatalities is None for p in s.population_contributions):
            raise RiskError('population_incomplete','expected_fatalities','Unknown Ns cannot be omitted from FN')
        if s.fn_integer_fatalities != fatalities_for_fn(s.expected_fatalities, positive_underflow=s.expected_fatalities_underflow) or s.expected_fatalities != stable_sum(p.expected_fatalities for p in s.population_contributions):
            raise RiskError('risk_balance_error','fn_integer_fatalities','FN severity must be ceil of stable total of continuous cell expectations')
    # The fixed criterion domain plus the actual severity breakpoints (including
    # >1000) is bounded by 1000 + scenario count, not by maximum severity.
    thresholds = sorted(set(range(1,1001)) | {s.fn_integer_fatalities for s in rows if s.fn_integer_fatalities>0})
    result = []
    for n in thresholds:
        members = sorted((s for s in rows if s.fn_integer_fatalities>=n),key=lambda s:s.scenario_id)
        result.append(FNCurvePointV13(n_threshold=n,exceedance_frequency_a_inv=stable_sum(s.annual_frequency for s in members),
            included_scenario_ids=tuple(s.scenario_id for s in members),n_basis='ceil_scenario_expected_fatalities',judgement_status='NOT_JUDGED'))
    return tuple(result)


def judge_ir_v13(value: float | None, target: TargetClassification | None,
                 config: CriteriaV13 | None, *, quality_status: str) -> str:
    if value is not None and number(value)<0:
        raise ValueError('IR must be nonnegative')
    if config is not None:
        config = CriteriaV13.model_validate(config)
    if target is not None:
        target = TargetClassification.model_validate(target)
    if value is None or target is None or config is None or config.approval_status!='approved' or quality_status!='FORMAL':
        return 'NOT_JUDGED'
    limit = next((p.value_a_inv for p in config.ir_thresholds if
                  (p.target_category,p.facility_status)==(target.target_category,target.facility_status)),None)
    return 'NOT_JUDGED' if limit is None else 'acceptable' if value<=limit else 'unacceptable'


def fn_bounds(n: int, config: CriteriaV13) -> tuple[float,float]:
    if type(n) is not int or not 1<=n<=1000:
        raise ValueError('FN criterion domain is integer 1..1000')
    config = CriteriaV13.model_validate(config)
    pts = config.fn_control_points
    if not pts:
        raise ValueError('No FN controls configured')
    exact = next((p for p in pts if p.n==n),None)
    if exact:
        return exact.lower_a_inv,exact.upper_a_inv
    a,b = next((a,b) for a,b in zip(pts,pts[1:]) if a.n<n<b.n)
    # Power-law evaluation is the same double-log straight line, anchored at
    # a control point to avoid exp(log(control)) perturbing equality boundaries.
    def interpolate(v0,v1):
        # A reciprocal straight line is identified from decimal configuration
        # values, NOT a hard-coded GB coefficient. Evaluate k/N consistently;
        # multiplying by rounded 1/N can misclassify an exact boundary by 1 ULP.
        k0 = Decimal(str(v0))*Decimal(str(a.n))
        k1 = Decimal(str(v1))*Decimal(str(b.n))
        if k0==k1:
            return float(k0)/n
        slope = math.log10(v1/v0)/math.log10(b.n/a.n)
        return v0*(n/a.n)**slope
    return interpolate(a.lower_a_inv,b.lower_a_inv),interpolate(a.upper_a_inv,b.upper_a_inv)


def compare_fn_v13(rows: tuple[ScenarioFatalitiesV13,...], config: CriteriaV13 | None) -> ScreeningComparison | None:
    if config is None:
        return None
    config = CriteriaV13.model_validate(config)
    if config.approval_status!='approved' or not config.fn_control_points:
        return None
    curve = build_fn_v13(rows)
    points = []
    for p in curve:
        if p.n_threshold>1000:
            continue
        lo,hi = fn_bounds(p.n_threshold,config)
        f = p.exceedance_frequency_a_inv
        region = 'acceptable' if f<=lo else 'unacceptable' if f>=hi else 'tolerable_subject_to_controls'
        points.append(FNComparisonPoint(n=p.n_threshold,frequency_a_inv=f,lower_a_inv=lo,upper_a_inv=hi,region=region))
    rank = {'acceptable':0,'tolerable_subject_to_controls':1,'unacceptable':2}
    outside = tuple(sorted(s.scenario_id for s in rows if s.fn_integer_fatalities>1000))
    return ScreeningComparison(criteria_sha256=config.sha256(),points=tuple(points),
        worst_in_domain=max((p.region for p in points),key=rank.get),
        overall_status='criterion_out_of_domain' if outside else 'screening_comparison',out_of_domain_scenario_ids=outside)
