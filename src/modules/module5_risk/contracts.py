"""M5 phase-1 immutable contracts; V1.2 plus the 2026-09-26 owner decisions.

These are a point-based implementation subset, not a frozen public M5 API.
Unknown physical values use None plus a status, never JSON NaN or an invented zero.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from pydantic_core import PydanticCustomError

IMPLEMENTATION_VERSION = "m5_phase1_v0.1"
SCHEMA_VERSION = "m5_risk_exchange_v1.2"
SUPPORTED_CONSEQUENCES = ("toxic_dispersion", "jet_fire", "fireball", "vce")
ConsequenceType = Literal["toxic_dispersion", "jet_fire", "fireball", "vce"]
Approval = Literal["draft", "approved", "withdrawn"]
Quality = Literal["FORMAL", "SCREENING_ONLY", "INVALID", "NOT_JUDGED"]
FnStrategy = Literal["ceil_per_grid_candidate", "ceil_after_scenario_total_candidate"]
Text = Annotated[str, StringConstraints(strict=True, min_length=1, strip_whitespace=True)]
Hash = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]


def number(value: Any) -> float:
    if type(value) not in (int, float):
        raise ValueError("A native real number is required; bool and string are prohibited")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("A finite number is required")
    return float(value)


Real = Annotated[float, BeforeValidator(number)]
Nonnegative = Annotated[Real, Field(ge=0)]
Positive = Annotated[Real, Field(gt=0)]
Probability = Annotated[Real, Field(ge=0, le=1)]


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", revalidate_instances="always", allow_inf_nan=False, validate_default=True)

    def model_copy(self, *, update: dict[str, Any] | None = None, deep: bool = False):
        return type(self).model_validate({**self.model_dump(), **(update or {})})

    @classmethod
    def model_construct(cls, _fields_set=None, **values):
        # Public construction must not create an unvalidated object.
        return cls.model_validate(values)

    @classmethod
    def from_dict(cls, value: dict[str, Any]):
        return cls.model_validate(value)

    @classmethod
    def from_json_file(cls, path: str | Path):
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))

    def to_json_file(self, path: str | Path) -> Path:
        checked = type(self).model_validate(self)
        target = Path(path)
        # Never silently replace a historical snapshot.
        with target.open("x", encoding="utf-8") as stream:
            stream.write(checked.model_dump_json(indent=2))
        return target

    def sha256(self) -> str:
        raw = json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Issue(Contract):
    code: Text
    field: Text
    message: Text
    severity: Literal["error", "warning", "info"]
    suggested_action: Text
    entity_id: Text
    point_id: Text | None = None
    stage: Literal["input", "ingest", "mapping", "effect", "aggregate", "judgement"]
    upstream_code: Text | None = None


class RiskError(ValueError):
    def __init__(self, code: str, field: str, message: str, *, entity_id: str = "request", stage: str = "input"):
        super().__init__(message)
        self.issue = Issue(code=code, field=field, message=message, severity="error", suggested_action="提供可追溯、符合合同的数据；不得修改真实物性以通过校验", entity_id=entity_id, stage=stage)


class SourceRecord(Contract):
    record_id: Text
    version: Text
    locator: Text
    sha256_value: Hash
    approval_status: Approval
    approval_record_id: Text | None

    @model_validator(mode="after")
    def approval(self):
        if self.approval_status == "approved" and not self.approval_record_id:
            raise ValueError("Approved sources require an approval record")
        return self


class RiskPoint(Contract):
    point_id: Text
    global_x_m: Real
    global_y_m: Real
    evaluation_height_m: Nonnegative
    target_category: Text | None = None

    @property
    def coordinate(self) -> tuple[float, float, float]:
        return self.global_x_m, self.global_y_m, self.evaluation_height_m


class GridDefinition(Contract):
    grid_id: Text
    grid_version: Text
    crs_definition: Text
    length_unit: Literal["m"]
    support_type: Literal["node", "point_set"]
    points: tuple[RiskPoint, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique(self):
        if len({p.point_id for p in self.points}) != len(self.points) or len({p.coordinate for p in self.points}) != len(self.points):
            raise ValueError("Duplicate point IDs or coordinates")
        return self


class ConsequenceValue(Contract):
    point_id: Text
    value: Nonnegative | None
    value_status: Literal["valid", "exact_zero", "natural_underflow", "unknown", "failed"]
    source_state: Text
    # Natural log of intensity in the enclosing dataset's unit.
    ln_value: Real | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def status_value(self):
        if self.ln_value is not None and (self.value_status != "natural_underflow" or
                                         self.ln_value >= 0 or math.exp(self.ln_value) != 0):
            raise ValueError("A logged underflow must represent a positive intensity rounding to zero")
        if (self.value_status in ("unknown", "failed")) != (self.value is None):
            raise ValueError("Unknown/failed values must be null; known values must be numeric")
        if self.value_status in ("exact_zero", "natural_underflow") and self.value != 0:
            raise ValueError("Zero statuses require value=0")
        if self.value_status == "valid" and self.value == 0:
            raise ValueError("Zero requires explicit exact_zero or natural_underflow provenance")
        return self


class TypedConsequence(Contract):
    consequence_type: ConsequenceType

    @model_validator(mode="before")
    @classmethod
    def consequence_whitelist(cls, data):
        if isinstance(data, dict) and "consequence_type" in data and data["consequence_type"] not in SUPPORTED_CONSEQUENCES:
            raise PydanticCustomError("unsupported_consequence_type", "不支持的后果类型: {kind}", {"kind": str(data["consequence_type"]), "field": "consequence_type"})
        return data


class M4PublicationTrace(Contract):
    """D09 provenance only. No frequencies, effect coefficients or solver calls."""
    publication_schema_version: Literal["m4_effect_field_v1.0"]
    publication_id: Text
    calculation_batch_id: Text
    scenario_id: Text
    physical_event_id: Text
    model_variant_id: Text
    input_data_origin: Literal["development_synthetic", "engineering_supplied"]
    result_origin: Literal["real_model_evaluation"]
    input_source_description: Text
    source_xyz_m: tuple[Real, Real, Real]
    coordinate_origin_xyz_m: tuple[Real, Real, Real]
    x_axis_definition: Text
    y_axis_definition: Text
    ground_reference: Text
    spatial_semantics: Literal["ground_radial_source_z_zero"]
    model_domain: Text
    completeness: Literal["complete_at_requested_points", "partial_at_requested_points", "no_valid_requested_points"]


class ConsequenceDataset(TypedConsequence):
    """One physical scalar per spatial point. No time-series toxicity in phase 1."""
    result_dataset_id: Text
    producer_module: Literal["module3", "module4"]
    source_scenario_id: Text
    source_run_id: Text
    source_schema_version: Text
    model_version: Text
    implementation_revision: Text
    input_sha256: Hash
    artifact_sha256: Hash
    source_record_id: Text
    result_basis: Literal["concentration", "intensity", "death_probability"]
    result_layer: Literal["raw_numeric", "effect_result"]
    time_mode: Literal["steady", "series", "event_peak"]
    species_id: Text
    quantity: Literal["mass_concentration", "volume_concentration", "heat_flux", "overpressure", "death_probability"]
    unit: Text
    physical_definition: Text
    pressure_basis: Literal["gauge", "absolute"] | None
    pressure_phase: Literal["positive", "negative"] | None
    pressure_statistic: Literal["peak", "impulse"] | None
    pressure_orientation: Literal["side_on", "reflected"] | None
    grid: GridDefinition
    values: tuple[ConsequenceValue, ...]
    execution_status: Literal["succeeded", "failed", "blocked", "timed_out"]
    quality_status: Quality
    synthetic: StrictBool
    source_warning_codes: tuple[Text, ...]
    effect_config_id: Text | None
    exposure_config_id: Text | None
    # Optional additive D09 provenance; legacy publications retain their API.
    m4_publication_trace: M4PublicationTrace | None = None

    @model_validator(mode="after")
    def structure(self):
        expected = "module3" if self.consequence_type == "toxic_dispersion" else "module4"
        if self.producer_module != expected:
            raise ValueError("Producer does not match consequence type")
        if self.m4_publication_trace is not None:
            if self.producer_module != "module4" or self.synthetic:
                raise ValueError("D09 trace describes real M4 model evaluation only")
            if self.m4_publication_trace.scenario_id != self.source_scenario_id:
                raise ValueError("Publication scenario and source scenario disagree")
            identities={"jet_fire":("m4_jet_fire_v1.0","m4_jet_fire_input_v1.0"),
                        "fireball":("m4_fireball_v1.0","m4_fireball_input_v1.0"),
                        "vce":("m4_vce_tno_v1.0","m4_vce_input_v1.0")}
            from common.m4_versions import M4_SOURCE_PAIRS
            if (self.model_version,self.source_schema_version) not in M4_SOURCE_PAIRS.get(self.consequence_type,()):
                raise ValueError("Unregistered D09 model/schema")
            if (self.result_basis,self.result_layer)!=("intensity","raw_numeric"):
                raise ValueError("D09 publishes physical intensity only")
            pressure=(self.pressure_basis,self.pressure_phase,self.pressure_statistic,self.pressure_orientation)
            if self.consequence_type=="vce":
                if (self.quantity,self.unit,self.physical_definition,self.time_mode,pressure)!=(
                    "overpressure","Pa","positive_phase_peak_side_on_overpressure","event_peak",("gauge","positive","peak","side_on")):
                    raise ValueError("D09 VCE requires Pa positive-phase peak side-on gauge pressure")
            elif (self.quantity,self.unit,self.physical_definition,pressure)!=(
                "heat_flux","W/m²","incident_heat_flux_at_receptor",(None,None,None,None)):
                raise ValueError("D09 thermal requires receptor W/m², not SEP or energy")
        ids = [v.point_id for v in self.values]
        if len(ids) != len(set(ids)) or not set(ids).issubset({p.point_id for p in self.grid.points}):
            raise ValueError("Duplicate or dangling value point ID")
        if self.result_basis != "concentration" and any(v.ln_value is not None for v in self.values):
            raise ValueError("Logged point values require a concentration dataset")
        if self.result_basis == "death_probability":
            if self.quantity != "death_probability" or self.unit != "1" or not self.effect_config_id or not self.exposure_config_id:
                raise ValueError("Upstream Pd requires quantity, unit and effect/exposure identity")
            if any(v.value is not None and v.value > 1 for v in self.values):
                raise ValueError("Pd must be in [0,1]")
        return self


class EffectConfig(Contract):
    """Explicit H2S or already-converted Pd configuration; no toxicity defaults."""
    effect_config_id: Text
    version: Text
    formula_id: Literal["probit_log_dose_v1", "upstream_pd"]
    species_id: Text
    a: Real | None
    b: Positive | None
    n: Positive | None
    intensity_unit: Literal["kg/m³", "mg/m³", "ppmv", "1"]
    time_unit: Literal["s", "min", "not_applicable"]
    concentration_min: Nonnegative | None
    concentration_max: Positive | None
    duration_min_s: Positive | None
    duration_max_s: Positive | None
    source_record_id: Text
    approval_status: Approval
    validity_record_id: Text

    @model_validator(mode="after")
    def domain(self):
        if self.formula_id == "probit_log_dose_v1":
            if self.species_id != "H2S" or self.intensity_unit == "1" or self.time_unit == "not_applicable":
                raise ValueError("Only explicitly configured H2S dose is enabled")
            if any(v is None for v in (self.a,self.b,self.n,self.concentration_min,self.concentration_max,self.duration_min_s,self.duration_max_s)):
                raise ValueError("Toxicity coefficients and applicability bounds are mandatory")
            if self.concentration_min >= self.concentration_max or self.duration_min_s > self.duration_max_s:
                raise ValueError("Invalid toxicity applicability bounds")
        elif any(v is not None for v in (self.a,self.b,self.n)) or self.intensity_unit != "1":
            raise ValueError("Upstream Pd must not carry a second conversion formula")
        return self


class ExposureConfig(Contract):
    exposure_config_id: Text
    version: Text
    exposure_time_s: Positive
    duration_source_id: Text
    approval_status: Approval


class RiskScenario(TypedConsequence):
    """Explicit flat mutually-exclusive leaves. conditional_probability is the
    already documented JOINT leaf probability; never multiply it a second time.
    annual_frequency is the leaf frequency, defensively checked against its base.
    """
    physical_event_id: Text
    scenario_id: Text
    model_variant_id: Text
    frequency_source_id: Text
    frequency_allocation_group: Text
    mutual_exclusion_group: Text
    conditional_probability: Probability
    annual_frequency: Nonnegative
    release_frequency_a_inv: Nonnegative
    probability_source_id: Text
    probability_definition: Text
    factor_ids: tuple[Text, ...] = Field(min_length=1)
    selected_for_risk: StrictBool
    result_dataset_id: Text
    effect_config_id: Text | None
    exposure_config_id: Text | None
    population_state_id: Text | None


class PopulationAllocation(Contract):
    risk_point_id: Text
    weight: Probability


class PopulationCell(Contract):
    """Explicit discrete population support / approved quadrature weights.
    No area geometry or centre-point population approximation is invented here.
    """
    population_cell_id: Text
    population_membership_id: Text
    population_version: Text
    population_state_id: Text
    population_count: Nonnegative | None
    source_record_id: Text
    spatial_mapping_record_id: Text
    allocations: tuple[PopulationAllocation, ...] = Field(min_length=1)
    exposure_group: Literal["unprotected"]
    occupancy_basis: Literal["all_present"]

    @model_validator(mode="after")
    def weights(self):
        if len({a.risk_point_id for a in self.allocations}) != len(self.allocations):
            raise ValueError("Duplicate population support")
        if abs(math.fsum(a.weight for a in self.allocations)-1) > 1e-12:
            raise ValueError("Population allocation must conserve count")
        return self


class IRThreshold(Contract):
    target_category: Text
    value_a_inv: Positive


class FNCriterionPoint(Contract):
    n: Positive
    lower_a_inv: Positive
    upper_a_inv: Positive


class RiskCriteriaConfig(Contract):
    criteria_config_id: Text
    config_version: Text
    standard_name: Text
    standard_version: Text
    applicability: Text
    source_record_id: Text
    approval_status: Approval
    approval_record_id: Text | None
    ir_thresholds: tuple[IRThreshold, ...]
    fn_control_points: tuple[FNCriterionPoint, ...]
    interpolation_method: Literal["log_log_linear"]
    ir_equality: Literal["acceptable", "unacceptable"]
    lower_equality: Literal["acceptable", "tolerable_subject_to_controls"]
    upper_equality: Literal["tolerable_subject_to_controls", "unacceptable"]
    out_of_range_policy: Literal["NOT_JUDGED"]
    fn_strategy: FnStrategy

    @model_validator(mode="after")
    def control_points(self):
        if self.approval_status == "approved" and not self.approval_record_id:
            raise ValueError("Approved criteria require approval evidence")
        if len({p.target_category for p in self.ir_thresholds}) != len(self.ir_thresholds):
            raise ValueError("Duplicate target category")
        for p in self.fn_control_points:
            if p.lower_a_inv > p.upper_a_inv:
                raise ValueError("Crossed criterion bounds")
        for a,b in zip(self.fn_control_points,self.fn_control_points[1:]):
            if a.n >= b.n or a.lower_a_inv < b.lower_a_inv or a.upper_a_inv < b.upper_a_inv:
                raise ValueError("FN control points must increase in N and not increase in F")
        return self


class RiskRequest(Contract):
    schema_version: Literal["m5_risk_exchange_v1.2"]
    project_id: Text
    calculation_run_id: Text
    scenario_set_version: Text
    operator_id: Text
    risk_grid: GridDefinition
    scenarios: tuple[RiskScenario, ...]
    datasets: tuple[ConsequenceDataset, ...]
    sources: tuple[SourceRecord, ...]
    effects: tuple[EffectConfig, ...]
    exposures: tuple[ExposureConfig, ...]
    population: tuple[PopulationCell, ...] | None
    criteria: RiskCriteriaConfig | None
    mapping_method: Literal["identity", "bilinear_valid"]
    mapping_config_version: Text
    requested_scope: tuple[Literal["ir", "societal", "judgement"], ...] = Field(min_length=1)
    fn_strategy: FnStrategy = "ceil_after_scenario_total_candidate"

    @model_validator(mode="after")
    def unique_entities(self):
        for seq,key in ((self.datasets,"result_dataset_id"),(self.sources,"record_id"),(self.effects,"effect_config_id"),(self.exposures,"exposure_config_id")):
            if len({getattr(v,key) for v in seq}) != len(seq):
                raise ValueError(f"Duplicate {key}")
        if len(set(self.requested_scope)) != len(self.requested_scope):
            raise ValueError("Duplicate requested_scope")
        return self
