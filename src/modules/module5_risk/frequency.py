"""Explicit joint-leaf frequencies and mutually exclusive model selection."""
from collections import defaultdict
import math
from .contracts import Issue, RiskScenario

PROBABILITY_TOLERANCE = 1e-12
FREQUENCY_ATOL = 1e-15
FREQUENCY_RTOL = 1e-12


def validate_frequencies(scenarios: tuple[RiskScenario, ...]) -> tuple[Issue, ...]:
    scenarios = tuple(RiskScenario.model_validate(s) for s in scenarios)
    issues = []
    def fail(code,field,message,s):
        issues.append(Issue(code=code,field=field,message=message,severity="error",suggested_action="补齐事件、互斥分支及频率来源；不得归一化或重复计频",entity_id=s.scenario_id,stage="aggregate"))
    variants=defaultdict(list); groups=defaultdict(list); events=defaultdict(set)
    seen=set(); physical_leaves={}; scenario_events={}
    for s in scenarios:
        key=(s.scenario_id,s.model_variant_id)
        if key in seen: fail("duplicate_physical_event","model_variant_id","Duplicate scenario/variant",s)
        seen.add(key)
        if s.scenario_id in scenario_events and scenario_events[s.scenario_id] != s.physical_event_id:
            fail("duplicate_physical_event","scenario_id","Scenario ID must identify exactly one physical event",s)
        scenario_events[s.scenario_id]=s.physical_event_id
        variants[s.mutual_exclusion_group].append(s)
        events[s.physical_event_id].add(s.frequency_allocation_group)
        if len(set(s.factor_ids)) != len(s.factor_ids):
            fail("probability_balance_error","factor_ids","Repeated probability factor",s)
        if s.selected_for_risk:
            groups[s.frequency_allocation_group].append(s)
            leaf=(s.physical_event_id,s.scenario_id)
            if leaf in physical_leaves: fail("duplicate_physical_event","scenario_id","Same physical leaf selected more than once",s)
            physical_leaves[leaf]=s
    for members in variants.values():
        first=members[0]
        identity=lambda s:(s.physical_event_id,s.scenario_id,s.consequence_type,s.frequency_source_id,s.frequency_allocation_group,s.conditional_probability,s.annual_frequency,s.release_frequency_a_inv,s.probability_source_id,s.probability_definition,s.factor_ids)
        if any(identity(s)!=identity(first) for s in members):
            fail("duplicate_physical_event","mutual_exclusion_group","Variant group must represent the same physical leaf and frequency",first)
        if sum(s.selected_for_risk for s in members)!=1:
            fail("duplicate_physical_event","selected_for_risk","Exactly one model variant must be selected",first)
    for event, allocated in events.items():
        if len(allocated)!=1:
            s=next(s for s in scenarios if s.physical_event_id==event)
            fail("duplicate_physical_event","frequency_allocation_group","A physical event cannot acquire a second base frequency in another group",s)
    for members in groups.values():
        first=members[0]
        if any((s.physical_event_id,s.frequency_source_id,s.release_frequency_a_inv)!=(first.physical_event_id,first.frequency_source_id,first.release_frequency_a_inv) for s in members):
            fail("probability_balance_error","frequency_allocation_group","Allocation group mixes different base events or frequencies",first)
        total_p=math.fsum(s.conditional_probability for s in members)
        if abs(total_p-1)>PROBABILITY_TOLERANCE:
            fail("probability_balance_error","conditional_probability",f"Joint leaf probabilities sum to {total_p!r}, not one",first)
        for s in members:
            expected=s.release_frequency_a_inv*s.conditional_probability
            if not math.isclose(s.annual_frequency,expected,rel_tol=FREQUENCY_RTOL,abs_tol=FREQUENCY_ATOL):
                fail("risk_balance_error","annual_frequency",f"Leaf frequency differs from base times joint probability: {expected!r}",s)
        try: total_f=math.fsum(s.annual_frequency for s in members)
        except OverflowError: total_f=math.inf
        if not math.isfinite(total_f) or not math.isclose(total_f,first.release_frequency_a_inv,rel_tol=FREQUENCY_RTOL,abs_tol=FREQUENCY_ATOL):
            fail("risk_balance_error","annual_frequency","Branch frequencies do not conserve base frequency",first)
    return tuple(issues)
