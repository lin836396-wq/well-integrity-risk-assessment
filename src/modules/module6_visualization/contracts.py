"""M6 display-only v0.1. No effect/risk calculations or engineering approval."""
from __future__ import annotations
from typing import Literal
from pydantic import Field, StrictBool, model_validator
from modules.module5_risk.contracts import Contract, Text, Hash, Real, Nonnegative, Positive

DISPLAY_VERSION = 'm6_display_v0.1'

class DisplayError(ValueError):
    def __init__(self, code: str, field: str, message: str):
        self.code, self.field, self.message = code, field, message
        super().__init__(f'{code} [{field}]: {message}')

class SourceFingerprint(Contract):
    role: Text
    locator: Text
    sha256_value: Hash

class DisplayTrace(Contract):
    scenario_ids: tuple[Text, ...] = Field(min_length=1)
    run_id: Text
    model_version: Text
    input_version: Text
    source_version: Text
    crs_definition: Text
    quality_status: Text
    origin: Text
    warnings: tuple[Text, ...]
    fingerprints: tuple[SourceFingerprint, ...] = Field(min_length=1)

class Threshold(Contract):
    threshold_id: Text
    label: Text
    metric: Text
    unit: Text
    value: Positive
    basis: Text
    kind: Literal['reference', 'injury', 'risk_criterion']
    exposure_time_s: Nonnegative | None
    approved: StrictBool

    @model_validator(mode='after')
    def injury_basis(self):
        if self.kind == 'injury' and (not self.approved or self.exposure_time_s is None):
            raise ValueError('An injury threshold needs approved basis and explicit exposure duration')
        return self

class Sample(Contract):
    point_id: Text
    x_m: Real
    y_m: Real
    z_m: Nonnegative
    value: Nonnegative | None
    status: Text

class TimeSample(Contract):
    time_s: Nonnegative
    value: Nonnegative | None
    status: Text

class Marker(Contract):
    marker_id: Text
    label: Text
    kind: Literal['well', 'target']
    x_m: Real
    y_m: Real
    crs_definition: Text
    source_record: Text

class TableRow(Contract):
    label: Text
    value: Real | None
    unit: Text
    meaning: Text

class M4DistanceReference(Contract):
    """Display geometry copied from verified M4 input/publication, not inferred."""
    consequence_type: Literal['jet_fire', 'fireball', 'vce']
    source_xyz_m: tuple[Real, Real, Real]
    distance_semantics: Text
    ground_radial_supported: StrictBool

class DisplayView(Contract):
    """Versioned presentation payload; never a new upstream result contract."""
    schema_version: Literal['m6_display_v0.1'] = DISPLAY_VERSION
    display_id: Literal['D31', 'D32', 'D34', 'D4', 'D5I', 'D5S']
    title: Text
    capability: Literal['available', 'partial', 'unavailable']
    reasons: tuple[Text, ...]
    trace: DisplayTrace
    metric: Text
    unit: Text
    height_m: Nonnegative | None
    time_s: Nonnegative | None
    samples: tuple[Sample, ...] = ()
    series: tuple[TimeSample, ...] = ()
    # Already accumulated F-N, not independent event frequencies.
    fn_points: tuple[tuple[Positive, Nonnegative], ...] = ()
    fn_controls: tuple[tuple[Positive, Positive, Positive], ...] = ()
    thresholds: tuple[Threshold, ...] = ()
    markers: tuple[Marker, ...] = ()
    table: tuple[TableRow, ...] = ()
    receptor_id: Text | None = None
    receptor_xyz_m: tuple[Real, Real, Nonnegative] | None = None
    m4_distance_reference: M4DistanceReference | None = None

    @model_validator(mode='after')
    def coherent(self):
        if len(set(self.trace.scenario_ids)) != len(self.trace.scenario_ids):
            raise ValueError('Duplicate scenario identity')
        if len({s.point_id for s in self.samples}) != len(self.samples) or len({(s.x_m,s.y_m,s.z_m) for s in self.samples}) != len(self.samples):
            raise ValueError('Duplicate points')
        if any(s.z_m != self.height_m for s in self.samples):
            raise ValueError('A spatial plane must have exactly one registered height')
        if any(a.time_s >= b.time_s for a,b in zip(self.series,self.series[1:])):
            raise ValueError('Times must strictly increase; no duplicates or silent sorting')
        if any(t.unit != self.unit or t.metric != self.metric for t in self.thresholds):
            raise ValueError('Threshold quantity/unit mismatch')
        if len({t.threshold_id for t in self.thresholds}) != len(self.thresholds):
            raise ValueError('Duplicate threshold ID')
        if any(m.crs_definition != self.trace.crs_definition for m in self.markers):
            raise ValueError('Overlay CRS mismatch; no implicit reprojection')
        if any(a[0] >= b[0] or a[1] < b[1] for a,b in zip(self.fn_points,self.fn_points[1:])):
            raise ValueError('F-N must increase in N and not increase in cumulative F')
        if any(a[0] >= b[0] for a,b in zip(self.fn_controls,self.fn_controls[1:])) or any(lo>=hi for _,lo,hi in self.fn_controls):
            raise ValueError('Invalid FN controls')
        if self.display_id != 'D5S' and (self.fn_points or self.fn_controls):
            raise ValueError('F-N belongs to a separate display')
        if self.capability=='unavailable' and (self.samples or self.series or self.fn_points):
            raise ValueError('Unavailable views cannot carry plottable values')
        if self.m4_distance_reference is not None and self.display_id!='D4':
            raise ValueError('M4 distance geometry is exclusive to D4')
        return self
