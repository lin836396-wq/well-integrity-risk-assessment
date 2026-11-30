"""Versioned M5 V1.3 policy contracts. V1.2 objects are not silently migrated.

Spatial effects retain the upstream/D09 contracts. These records only add
selection, provenance, exposure and criteria; they never request a solver run.
"""
from __future__ import annotations

from typing import Annotated, Literal
from pydantic import Field, StrictBool, StrictInt, model_validator

from .contracts import (Contract, RiskRequest, RiskScenario, Text, Hash, Nonnegative,
                        Positive, Probability, Approval, FNCriterionPoint)
from .results import RiskRunResult, ScenarioFatalities, FNCurvePoint

SCHEMA_V13 = 'm5_risk_exchange_v1.3'
IMPLEMENTATION_V2 = 'm5_phase2_v0.1.1'
RoundingPolicy = Literal['ceil_after_scenario_total']
Category = Literal['高度敏感防护目标', '重要防护目标', '一般防护目标一类',
                   '一般防护目标二类', '一般防护目标三类']
Facility = Literal['new', 'existing']
PositiveInteger = Annotated[StrictInt, Field(gt=0)]


class TargetClassification(Contract):
    """Classification attaches to an existing exact risk point, not new population."""
    risk_point_id: Text
    target_category: Category | None
    facility_status: Facility | None
    source_record_id: Text | None

    @model_validator(mode='before')
    @classmethod
    def explicit_alias(cls, data):
        if isinstance(data, dict) and 'target_class' in data:
            data = dict(data)
            alias = data.pop('target_class')
            if 'target_category' in data and data['target_category'] != alias:
                raise ValueError('target_class conflicts with target_category')
            data['target_category'] = alias
        return data


class IRThresholdV13(Contract):
    target_category: Category
    facility_status: Facility
    value_a_inv: Positive


class CriteriaV13(Contract):
    """Explicit external numeric criteria; missing approval means NOT_JUDGED."""
    schema_version: Literal['m5_criteria_v1.3']
    criteria_config_id: Text
    config_version: Text
    standard_name: Text
    standard_version: Text
    applicability: Text
    source_record_id: Text
    approval_status: Approval
    approval_record_id: Text | None
    ir_thresholds: tuple[IRThresholdV13, ...]
    fn_control_points: tuple[FNCriterionPoint, ...]
    interpolation_method: Literal['log_log_linear']
    ir_equality: Literal['acceptable']
    lower_equality: Literal['acceptable']
    upper_equality: Literal['unacceptable']
    out_of_range_policy: Literal['NOT_JUDGED']
    rounding_policy: RoundingPolicy

    @model_validator(mode='after')
    def controls(self):
        if self.approval_status == 'approved' and not self.approval_record_id:
            raise ValueError('Approved criteria require explicit approval evidence')
        keys = [(x.target_category, x.facility_status) for x in self.ir_thresholds]
        if len(set(keys)) != len(keys):
            raise ValueError('Duplicate target category/facility status')
        if self.fn_control_points and (self.fn_control_points[0].n != 1 or self.fn_control_points[-1].n != 1000):
            raise ValueError('The approved FN domain is exactly 1..1000')
        for p in self.fn_control_points:
            if not p.n.is_integer() or p.lower_a_inv >= p.upper_a_inv:
                raise ValueError('Integer controls and separated lower/upper bounds required')
        for a,b in zip(self.fn_control_points, self.fn_control_points[1:]):
            if a.n >= b.n or a.lower_a_inv < b.lower_a_inv or a.upper_a_inv < b.upper_a_inv:
                raise ValueError('FN controls must increase in N and not increase in frequency')
        return self


class ExposureV13(Contract):
    exposure_config_id: Text
    version: Text
    exposure_time_s: Nonnegative
    duration_source_id: Text
    approval_status: Approval
    zero_exposure_evidence_id: Text | None

    @model_validator(mode='after')
    def zero_evidence(self):
        if self.exposure_time_s == 0 and not self.zero_exposure_evidence_id:
            raise ValueError('Zero duration needs positive zero-exposure evidence, not a default')
        return self


class ScenarioV13(RiskScenario):
    """Flat JOINT leaf probabilities, not independent meteorological marginals.

    Alternative models share the full physical leaf key. Different terminal
    branches may share a release event; a sequential multi-effect event may not.
    """
    release_scenario_id: Text
    event_branch_id: Text
    met_bin_id: Text
    result_dataset_id: Text | None

    @property
    def leaf_key(self) -> tuple:
        return (self.release_scenario_id, self.event_branch_id,
                self.met_bin_id, self.population_state_id)


class FrequencyTreeScope(Contract):
    """Pre-registered flat exhaustive joint leaves or explicit residual mass."""
    frequency_allocation_group: Text
    release_scenario_id: Text
    exhaustive: StrictBool
    residual_probability: Probability
    source_record_id: Text

    @model_validator(mode='after')
    def residual(self):
        if self.exhaustive and self.residual_probability != 0:
            raise ValueError('Exhaustive trees must have zero residual')
        return self


class IRQualification(Contract):
    """No implied engineering approval. Evidence binds scope and exact geometry."""
    scenario_selection_hash: Hash
    risk_grid_sha256: Hash
    scenario_set_version: Text
    applicability_source_id: Text
    mapping_validation_source_id: Text
    scope_approval_source_id: Text


class RiskRequestV13(RiskRequest):
    schema_version: Literal['m5_risk_exchange_v1.3']
    scenarios: tuple[ScenarioV13, ...]
    exposures: tuple[ExposureV13, ...]
    criteria: CriteriaV13 | None
    fn_strategy: RoundingPolicy = 'ceil_after_scenario_total'
    selected_scenario_ids: tuple[Text, ...] = Field(min_length=1)
    frequency_trees: tuple[FrequencyTreeScope, ...]
    target_classifications: tuple[TargetClassification, ...]
    ir_qualification: IRQualification | None
    # Full immutable UTF-8 JSON envelopes; never inferred from naked datasets.
    m4_publications_json: tuple[Text, ...] = ()

    @model_validator(mode='after')
    def selection_structure(self):
        for seq,key in ((self.scenarios, 'scenario_id'), (self.frequency_trees, 'frequency_allocation_group'),
                        (self.target_classifications, 'risk_point_id')):
            if len({getattr(x,key) for x in seq}) != len(seq):
                raise ValueError(f'Duplicate {key}')
        ids = set(self.selected_scenario_ids)
        if len(ids) != len(self.selected_scenario_ids) or not ids.issubset({s.scenario_id for s in self.scenarios}):
            raise ValueError('Duplicate or unknown selected scenario ID')
        if any(s.selected_for_risk != (s.scenario_id in ids) for s in self.scenarios):
            raise ValueError('selected_for_risk must agree with explicit selection list')
        if not {t.risk_point_id for t in self.target_classifications}.issubset({p.point_id for p in self.risk_grid.points}):
            raise ValueError('Target classification must reference an existing point')
        return self


class SelectionEntry(Contract):
    scenario_id: Text
    annual_frequency_a_inv: Nonnegative
    model_alternative_of_selected_leaf: StrictBool


class SelectionRecord(Contract):
    selected_scenario_ids: tuple[Text, ...]
    omitted: tuple[SelectionEntry, ...]
    scenario_selection_hash: Hash
    calculation_scope: Literal['single', 'user_selected_subset', 'complete_set']
    selected_frequency_a_inv: Nonnegative
    omitted_physical_leaf_frequency_a_inv: Nonnegative
    residual_frequency_a_inv: Nonnegative
    physical_leaf_coverage_complete: StrictBool


class ScenarioFatalitiesV13(ScenarioFatalities):
    fn_strategy: RoundingPolicy
    expected_fatalities_underflow: StrictBool = Field(default=False, exclude_if=lambda v: not v)
    # (positive population membership, positive-weight receptor with strictly positive Pd).
    underflow_evidence: tuple[tuple[Text, Text], ...] = Field(default=(), exclude_if=lambda v: not v)

    @model_validator(mode='after')
    def check_underflow_evidence(self):
        if self.expected_fatalities_underflow != bool(self.underflow_evidence):
            raise ValueError('Positive underflow in scenario fatalities requires population/receptor evidence')
        if self.underflow_evidence:
            members = {p.population_membership_id for p in self.population_contributions
                       if p.population_count and p.expected_fatalities == 0}
            if (self.expected_fatalities != 0 or self.fn_integer_fatalities != 1
                    or any(m not in members for m, _ in self.underflow_evidence)
                    or any(p.expected_fatalities != 0 for p in self.population_contributions)):
                raise ValueError('Underflow evidence requires a complete zero-rounded ledger with positive population')
        return self

    @property
    def fatalities_for_fn(self):
        """Logical V1.3 alias; serialize only existing fn_integer_fatalities."""
        return self.fn_integer_fatalities


class FNCurvePointV13(FNCurvePoint):
    n_threshold: PositiveInteger
    n_basis: Literal['ceil_scenario_expected_fatalities']


class FNComparisonPoint(Contract):
    n: PositiveInteger
    frequency_a_inv: Nonnegative
    lower_a_inv: Positive
    upper_a_inv: Positive
    region: Literal['acceptable', 'tolerable_subject_to_controls', 'unacceptable']


class ScreeningComparison(Contract):
    criteria_sha256: Hash
    points: tuple[FNComparisonPoint, ...]
    worst_in_domain: Text
    overall_status: Literal['screening_comparison', 'criterion_out_of_domain']
    judgement_status: Literal['NOT_JUDGED'] = 'NOT_JUDGED'
    out_of_domain_scenario_ids: tuple[Text, ...]


class ExposureAudit(Contract):
    scenario_id: Text
    exposure_config_id: Text | None
    raw_duration_s: Nonnegative | None
    effective_duration_s: Nonnegative | None
    reason: Text
    evidence_id: Text


class RiskResultV13(RiskRunResult):
    schema_version: Literal['m5_risk_result_v1.3'] = 'm5_risk_result_v1.3'
    implementation_version: Literal['m5_phase2_v0.1.1'] = IMPLEMENTATION_V2
    fn_strategy: RoundingPolicy = 'ceil_after_scenario_total'
    scenario_fatalities: tuple[ScenarioFatalitiesV13, ...]
    fn_curve: tuple[FNCurvePointV13, ...]
    selection: SelectionRecord | None
    screening_comparison: ScreeningComparison | None
    exposure_audit: tuple[ExposureAudit, ...]
    ir_quality_status: Literal['FORMAL', 'SCREENING_ONLY', 'INVALID', 'NOT_JUDGED']
    physical_result_sha256: Hash | None
