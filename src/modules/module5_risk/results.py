"""Auditable phase-1 result records, not a module6 display/export contract."""
from typing import Literal, Annotated
from pydantic import StrictInt, Field
from .contracts import Contract, FnStrategy, Hash, Issue, Nonnegative, Probability, Quality, Real, Text, RiskPoint
from .effects import EffectResult


class RiskContribution(Contract):
    physical_event_id: Text
    scenario_id: Text
    model_variant_id: Text
    consequence_type: Text
    result_dataset_id: Text
    risk_point_id: Text
    annual_frequency: Nonnegative
    death_probability: Probability | None
    individual_risk_a_inv: Nonnegative | None
    source_value_keys: tuple[Text, ...]
    source_state: Text
    effect_result: EffectResult | None


class IndividualRiskPoint(Contract):
    point: RiskPoint
    risk_a_inv: Nonnegative | None
    coverage_ratio: Probability | None
    quality_status: Quality
    judgement_status: Text


class GroupRisk(Contract):
    group_kind: Literal["physical_event", "consequence_type", "scenario"]
    group_id: Text
    risk_point_id: Text
    risk_a_inv: Nonnegative | None


class PopulationContribution(Contract):
    population_cell_id: Text
    population_membership_id: Text
    population_count: Nonnegative | None
    mean_death_probability: Probability | None
    expected_fatalities: Nonnegative | None
    source_record_id: Text
    spatial_mapping_record_id: Text


class ScenarioFatalities(Contract):
    scenario_id: Text
    physical_event_id: Text
    annual_frequency: Nonnegative
    expected_fatalities: Nonnegative | None
    population_in_scope: Nonnegative | None
    fn_integer_fatalities: Annotated[StrictInt, Field(ge=0)] | None = None
    fn_strategy: FnStrategy
    quality_status: Quality
    population_contributions: tuple[PopulationContribution, ...]


class FNCurvePoint(Contract):
    n_threshold: Nonnegative
    exceedance_frequency_a_inv: Nonnegative
    included_scenario_ids: tuple[Text, ...]
    n_basis: FnStrategy
    judgement_status: Text


class TraceEntry(Contract):
    key: Text
    value: Text


class RiskRunResult(Contract):
    schema_version: Literal["m5_risk_result_v1.2"] = "m5_risk_result_v1.2"
    implementation_version: Literal["m5_phase1_v0.1"] = "m5_phase1_v0.1"
    project_id: Text
    calculation_run_id: Text
    execution_status: Literal["blocked", "succeeded", "failed"]
    quality_status: Quality
    societal_quality_status: Quality
    judgement_status: Literal["NOT_JUDGED"]
    started_at: Text
    finished_at: Text
    input_sha256: Hash | None
    fn_strategy: FnStrategy
    individual_risk: tuple[IndividualRiskPoint, ...]
    grouped_risk: tuple[GroupRisk, ...]
    contributions: tuple[RiskContribution, ...]
    scenario_fatalities: tuple[ScenarioFatalities, ...]
    fn_curve: tuple[FNCurvePoint, ...]
    issues: tuple[Issue, ...]
    traceability: tuple[TraceEntry, ...]
