"""D09 v1.0 additive publication envelope, reusing the M5 scalar field contract.

This module contains data validation only. Importing/reading it never evaluates
Module 4. Thermal access uses the owner-authorized extraction of local kernels.
Units are canonical at this boundary; legacy M5 datasets keep their unit rules.
"""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import Field, StrictStr, model_validator

from modules.module5_risk.contracts import (
    Contract, ConsequenceDataset, GridDefinition, Hash, Positive, Real, RiskPoint,
    Text,
)


def field_digest(dataset: ConsequenceDataset) -> str:
    """Canonical payload hash excluding only its self-referential hash field."""
    content = dataset.model_dump(mode="json", exclude={"artifact_sha256"})
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class GroundGridSpec(Contract):
    """Global metre coordinates; row-major [Ny,Nx], Y outer / X inner."""
    x_min_m: Real
    x_max_m: Real
    dx_m: Positive
    y_min_m: Real
    y_max_m: Real
    dy_m: Positive
    receptor_height_m: Real
    ordering: Literal["Ny_Nx_y_outer_x_inner"]

    @model_validator(mode="after")
    def bounds(self):
        if self.x_min_m >= self.x_max_m or self.y_min_m >= self.y_max_m:
            raise ValueError("Grid minima must be below maxima")
        if self.receptor_height_m != 0:
            raise ValueError("D09 ground grid supports height exactly zero only")
        return self

    def points(self) -> tuple[RiskPoint, ...]:
        from common.grid import deterministic_grid_axis
        checked = GroundGridSpec.model_validate(self)
        x = deterministic_grid_axis(checked.x_min_m, checked.x_max_m, checked.dx_m).to_float64()
        y = deterministic_grid_axis(checked.y_min_m, checked.y_max_m, checked.dy_m).to_float64()
        return tuple(RiskPoint(point_id=f"y{i}_x{j}", global_x_m=float(a),
                               global_y_m=float(b), evaluation_height_m=0)
                     for i,b in enumerate(y) for j,a in enumerate(x))


class PublicationContext(Contract):
    """Caller-owned identities and frame, never invented by the publisher."""
    publication_id: Text
    calculation_batch_id: Text
    scenario_id: Text
    physical_event_id: Text
    model_variant_id: Text
    source_record_id: Text
    input_data_origin: Literal["development_synthetic", "engineering_supplied"]
    input_source_description: Text
    coordinate_origin_xyz_m: tuple[Real, Real, Real]
    x_axis_definition: Text
    y_axis_definition: Text
    ground_reference: Text


class M4EffectPublication(Contract):
    """Scalar samples, not an infinite continuous/CFD field or approval record."""
    schema_version: Literal["m4_effect_field_v1.0"]
    publisher_version: Literal["m4_effect_publication_v0.1"]
    input_snapshot_json: StrictStr = Field(min_length=1)
    upstream_result_json: StrictStr = Field(min_length=1)
    upstream_result_sha256: Hash
    tno_dataset_sha256: Hash | None
    tno_dataset_version: Text | None
    normalized_distance_min: Positive | None
    normalized_distance_max: Positive | None
    grid_spec: GroundGridSpec | None
    point_order: Literal["supplied_point_order", "Ny_Nx_y_outer_x_inner"]
    dataset: ConsequenceDataset

    @model_validator(mode="after")
    def integrity(self):
        d = self.dataset
        trace = d.m4_publication_trace
        if trace is None or d.producer_module != "module4" or d.synthetic:
            raise ValueError("D09 real-model provenance is mandatory")
        if d.consequence_type not in ("jet_fire","fireball","vce"):
            raise ValueError("Unsupported D09 consequence type")
        if d.quality_status != "SCREENING_ONLY" or d.execution_status != "succeeded":
            raise ValueError("D09 publication is screening-only, never engineering approval")
        if d.source_run_id != trace.calculation_batch_id or d.result_dataset_id != trace.publication_id:
            raise ValueError("Publication/run identity mismatch")
        if tuple(v.point_id for v in d.values) != tuple(p.point_id for p in d.grid.points):
            raise ValueError("Every requested point must have an ordered value or explicit null status")
        known = sum(v.value is not None for v in d.values)
        complete = ("no_valid_requested_points" if not known else
                    "complete_at_requested_points" if known == len(d.values) else "partial_at_requested_points")
        if trace.completeness != complete:
            raise ValueError("Completeness does not agree with coverage states")
        tno_fields=(self.tno_dataset_sha256,self.tno_dataset_version,self.normalized_distance_min,self.normalized_distance_max)
        if d.consequence_type=="vce":
            if any(v is None for v in tno_fields) or self.normalized_distance_min >= self.normalized_distance_max:
                raise ValueError("Complete TNO identity/applicability interval required")
        elif any(v is not None for v in tno_fields):
            raise ValueError("Thermal publications must not claim a TNO blast dataset")
        if hashlib.sha256(self.input_snapshot_json.encode("utf-8")).hexdigest() != d.input_sha256:
            raise ValueError("Input artifact hash mismatch")
        if hashlib.sha256(self.upstream_result_json.encode("utf-8")).hexdigest() != self.upstream_result_sha256:
            raise ValueError("Upstream result artifact hash mismatch")
        def reject_constant(value):
            raise ValueError(f"Non-finite embedded JSON: {value}")
        inp=json.loads(self.input_snapshot_json,parse_constant=reject_constant)
        res=json.loads(self.upstream_result_json,parse_constant=reject_constant)
        for doc in (inp,res):
            if not isinstance(doc,dict) or doc.get("scenario_id") != d.source_scenario_id:
                raise ValueError("Embedded artifact scenario mismatch")
            if doc.get("model_version") != d.model_version:
                raise ValueError("Embedded artifact model mismatch")
            if tuple(doc.get(f"source_{axis}_m") for axis in "xyz") != trace.source_xyz_m:
                raise ValueError("Source XYZ mismatch")
        if inp.get("input_schema_version") != d.source_schema_version:
            raise ValueError("Input schema mismatch")
        if res.get("tno_dataset_version") != self.tno_dataset_version or res.get("calculation_status") != "success":
            raise ValueError("Upstream TNO identity/status mismatch")
        if self.grid_spec is None:
            if self.point_order != "supplied_point_order" or d.grid.support_type != "point_set":
                raise ValueError("Explicit point-set order required")
        elif (self.point_order != self.grid_spec.ordering or d.grid.support_type != "node"
              or tuple((p.point_id,p.coordinate) for p in d.grid.points) !=
              tuple((p.point_id,p.coordinate) for p in self.grid_spec.points())):
            raise ValueError("Grid coordinates or row-major order mismatch")
        if field_digest(d) != d.artifact_sha256:
            raise ValueError("Scalar artifact fingerprint mismatch")
        return self
