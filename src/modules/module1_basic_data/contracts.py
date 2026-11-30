"""M1 phase-1 contracts, M1-TECH-001 V0.1 (§7, §8, §13, §14).

Not an engineering qualification. Lifecycle/audit fields for all records live
in RecordVersion; business schemas contain no solver or scenario defaults.
"""
from __future__ import annotations
import hashlib
import json
import math
from datetime import datetime
from typing import Annotated, Any, Literal
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictInt, StrictStr, StringConstraints, field_validator, model_validator

IMPLEMENTATION_VERSION = 'm1_phase1_v0.1.1'
CONTEXT_SCHEMA = 'm1_to_m2_context_v1.0'
Kind = Literal['project_record','coordinate_system','well_record','gas_mixture','source_record']
Lifecycle = Literal['draft','validated','published','superseded','withdrawn']
Quality = Literal['formal','screening_only','invalid','not_judged']
Origin = Literal['engineering_observed','engineering_approved','development_synthetic','test_fixture']
Text = Annotated[str, StringConstraints(strict=True, min_length=1, strip_whitespace=True)]
Hash = Annotated[str, StringConstraints(strict=True, pattern=r'^[0-9a-f]{64}$')]

def real(v: Any) -> float:
    if type(v) not in (int,float): raise ValueError('native real number required')
    try:
        if not math.isfinite(v): raise ValueError('finite number required')
        return float(v)
    except OverflowError as e: raise ValueError('finite number required') from e

Real = Annotated[float, BeforeValidator(real)]
Nonnegative = Annotated[Real, Field(ge=0)]
Positive = Annotated[Real, Field(gt=0)]
Fraction = Annotated[Real, Field(ge=0,le=1)]
Version = Annotated[StrictInt,Field(gt=0)]

def instant(v: Any) -> str:
    if type(v) is not str: raise ValueError('ISO8601 text required')
    t=datetime.fromisoformat(v)
    if t.utcoffset() is None: raise ValueError('timezone required')
    return t.isoformat()
Timestamp = Annotated[str,BeforeValidator(instant)]

def _pairs(pairs):
    d={}
    for k,v in pairs:
        if k in d: raise ValueError('duplicate JSON key: '+k)
        d[k]=v
    return d
def parse_json(text: str) -> Any:
    return json.loads(text,object_pairs_hook=_pairs,
                      parse_constant=lambda v: (_ for _ in ()).throw(ValueError('nonfinite JSON: '+v)))
def canonical(value: Any) -> str:
    if isinstance(value,BaseModel): value=value.model_dump(mode='json')
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()

class Contract(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,revalidate_instances='always',allow_inf_nan=False,validate_default=True)
    def model_copy(self, *, update=None, deep=False):
        return type(self).model_validate({**self.model_dump(),**(update or {})})
    @classmethod
    def model_construct(cls,_fields_set=None,**values): return cls.model_validate(values)
    @classmethod
    def from_dict(cls,data): return cls.model_validate(data)
    @classmethod
    def from_json(cls,text): return cls.model_validate(parse_json(text))
    @classmethod
    def model_validate_json(cls,json_data,**kwargs):
        # Use the same duplicate-key and nonfinite-token gate at every JSON entry.
        return cls.model_validate(parse_json(json_data),**kwargs)
    def to_json(self): return canonical(self)+'\n'

class Issue(Contract):
    code: Text
    field: Text
    message: Text
    severity: Literal['error','warning']
    suggested_action: Text

class ValidationReport(Contract):
    errors: tuple[Issue,...]
    warnings: tuple[Issue,...]
    quality_status: Quality
    content_sha256: Hash
    rule_version: Literal['m1_validation_v0.1']='m1_validation_v0.1'

class RecordRef(Contract):
    kind: Kind
    record_id: Text
    version: Version

class SourceRecord(Contract):
    source_record_id: Text
    version: Text
    source_type: Literal['survey','laboratory','report','standard','map','observation','user_confirmed','synthetic']
    title: Text
    locator: Text
    observed_at: Timestamp | None = None
    effective_period: tuple[Timestamp,Timestamp] | None = None
    file_asset_id: Text | None = None
    sha256: Hash | None = None
    approval_status: Literal['draft','approved','withdrawn']
    approved_by: Text | None = None
    approved_at: Timestamp | None = None
    quality_origin: Origin
    notes: StrictStr | None = None
    @model_validator(mode='after')
    def consistency(self):
        if (self.approved_by is None)!=(self.approved_at is None): raise ValueError('approval actor/time must pair')
        if self.approval_status=='approved' and self.approved_by is None: raise ValueError('approved evidence required')
        if self.file_asset_id is not None and self.sha256 is None: raise ValueError('asset hash required')
        if self.effective_period and datetime.fromisoformat(self.effective_period[0])>=datetime.fromisoformat(self.effective_period[1]): raise ValueError('invalid effective period')
        return self

class CoordinateSystem(Contract):
    coordinate_system_id: Text
    version: Text
    coordinate_system_name: Text
    crs_type: Literal['projected','local_cartesian','geographic']
    epsg_code: Annotated[StrictInt,Field(gt=0)] | None = None
    length_unit: Literal['m']
    origin_description: Text
    origin_longitude_deg: Annotated[Real,Field(ge=-180,le=180)] | None = None
    origin_latitude_deg: Annotated[Real,Field(ge=-90,le=90)] | None = None
    origin_elevation_m: Real | None = None
    x_axis_direction: Text
    y_axis_direction: Text
    north_azimuth_deg: Annotated[Real,Field(ge=0,lt=360)] | None = None
    vertical_datum: Text | None = None
    transform_method: Text | None = None
    transform_version: Text | None = None
    definition_sha256: Hash | None = None
    @model_validator(mode='after')
    def consistency(self):
        if (self.transform_method is None)!=(self.transform_version is None): raise ValueError('transform method/version must pair')
        if (self.origin_longitude_deg is None)!=(self.origin_latitude_deg is None): raise ValueError('origin lon/lat must pair')
        if self.origin_elevation_m is not None and self.vertical_datum is None: raise ValueError('elevation requires datum')
        if self.x_axis_direction==self.y_axis_direction: raise ValueError('distinct axes required')
        h=digest(self.model_dump(exclude={'definition_sha256'}))
        if self.definition_sha256 is not None and self.definition_sha256!=h: raise ValueError('definition hash mismatch')
        return self

class ProjectRecord(Contract):
    project_id: Text
    project_version: Version
    project_name: Text
    project_description: StrictStr | None = None
    primary_coordinate_system_id: Text
    lifecycle_status: Lifecycle
    source_record_ids: tuple[Text,...]
    created_at: Timestamp
    updated_at: Timestamp
    created_by: Text
    updated_by: Text
    change_reason: Text
    content_sha256: Hash | None = None

class WellRecord(Contract):
    well_id: Text
    version: Text
    project_id: Text
    well_name: Text
    well_type: Text | None = None
    coordinate_system_id: Text
    coordinate_system_version: Text
    x_m: Real
    y_m: Real
    ground_elevation_m: Real | None = None
    longitude_deg: Annotated[Real,Field(ge=-180,le=180)] | None = None
    latitude_deg: Annotated[Real,Field(ge=-90,le=90)] | None = None
    surface_category_default: Literal['open_country','urban'] | None = None
    location_accuracy_m: Nonnegative | None = None
    source_record_ids: tuple[Text,...]
    @model_validator(mode='after')
    def coordinates(self):
        if (self.longitude_deg is None)!=(self.latitude_deg is None): raise ValueError('well lon/lat must pair')
        return self

class GasComponent(Contract):
    component_id: Text
    component_name: Text
    mole_fraction: Fraction
    molar_mass_kg_mol: Positive
    property_source_id: Text

class GasMixture(Contract):
    gas_mixture_id: Text
    version: Text
    mixture_name: Text
    composition_basis: Literal['mole_fraction']
    sample_time: Timestamp | None = None
    sample_location: Text | None = None
    components: tuple[GasComponent,...]=Field(min_length=1)
    composition_sha256: Hash | None = None
    @field_validator('components')
    @classmethod
    def components_valid(cls,v):
        ids=[c.component_id for c in v]
        if len(set(ids))!=len(ids) or 'H2S' not in ids: raise ValueError('unique components including explicit H2S required')
        if abs(math.fsum(c.mole_fraction for c in v)-1)>1e-6: raise ValueError('sum tolerance 1e-6 exceeded; no normalization')
        return tuple(sorted(v,key=lambda c:c.component_id))
    @model_validator(mode='after')
    def check_hash(self):
        if self.composition_sha256 is not None and self.composition_sha256!=digest([c.model_dump() for c in self.components]): raise ValueError('composition hash mismatch')
        return self

MODELS={'project_record':ProjectRecord,'coordinate_system':CoordinateSystem,'well_record':WellRecord,'gas_mixture':GasMixture,'source_record':SourceRecord}
IDS={'project_record':'project_id','coordinate_system':'coordinate_system_id','well_record':'well_id','gas_mixture':'gas_mixture_id','source_record':'source_record_id'}

class RecordVersion(Contract):
    ref: RecordRef
    lifecycle_status: Lifecycle
    payload_json: Text
    content_sha256: Hash
    etag: Version
    quality_status: Quality
    selected_record_versions: tuple[RecordRef,...]
    created_at: Timestamp
    updated_at: Timestamp
    created_by: Text
    updated_by: Text
    change_reason: Text
    supersedes_version: Version | None
    approved_by: Text | None
    approved_at: Timestamp | None
    published_by: Text | None
    published_at: Timestamp | None
    withdrawn_by: Text | None
    withdrawn_at: Timestamp | None
    withdrawal_reason: Text | None
    def payload(self): return parse_json(self.payload_json)

class M1ToM2Context(Contract):
    schema_version: Literal['m1_to_m2_context_v1.0']
    project_id: Text
    project_version: Version
    coordinate_system: CoordinateSystem
    well_default: WellRecord
    gas_mixture: GasMixture
    h2s_mole_fraction: Fraction
    composition_unit: Literal['mol/mol']
    molar_mass_unit: Literal['kg/mol']
    coordinate_unit: Literal['m']
    ground_elevation_status: Literal['available','unknown']
    surface_category_status: Literal['available','unknown']
    base_source_record_id: Text
    source_records: tuple[SourceRecord,...]=Field(min_length=1)
    selected_record_versions: tuple[RecordRef,...]=Field(min_length=1)
    quality_status: Literal['formal','screening_only']
    bundle_id: Text
    published_at: Timestamp
    published_by: Text
    content_sha256: Hash
    @model_validator(mode='after')
    def consistent(self):
        if self.content_sha256!=digest(self.model_dump(exclude={'content_sha256'})): raise ValueError('context fingerprint mismatch')
        w=self.well_default;c=self.coordinate_system
        if w.project_id!=self.project_id or w.coordinate_system_id!=c.coordinate_system_id or w.coordinate_system_version!=c.version: raise ValueError('coordinate/project mismatch')
        if c.crs_type!='local_cartesian': raise ValueError('M2 export requires explicit local metre coordinates; no implicit transformation')
        if self.h2s_mole_fraction!=next(x.mole_fraction for x in self.gas_mixture.components if x.component_id=='H2S'): raise ValueError('H2S mismatch')
        if (self.ground_elevation_status=='available')!=(w.ground_elevation_m is not None): raise ValueError('elevation status mismatch')
        if (self.surface_category_status=='available')!=(w.surface_category_default is not None): raise ValueError('surface status mismatch')
        if self.base_source_record_id not in {x.source_record_id for x in self.source_records}: raise ValueError('base source missing')
        if self.quality_status=='formal' and any(x.quality_origin in ('development_synthetic','test_fixture') or x.source_type=='synthetic' or x.approval_status!='approved' for x in self.source_records): raise ValueError('source quality cannot be upgraded')
        return self

class PublicationBundle(Contract):
    bundle_id: Text
    schema_version: Literal['m1_to_m2_context_v1.0']
    target_module: Literal['module2']
    project_id: Text
    project_version: Version
    selected_record_versions: tuple[RecordRef,...]
    payload: M1ToM2Context
    payload_sha256: Hash
    record_hashes: tuple['PublishedBinding',...]
    source_asset_hashes: tuple[Hash,...]
    validation_summary: ValidationReport
    published_at: Timestamp
    published_by: Text
    @model_validator(mode='after')
    def bound(self):
        if self.payload_sha256!=digest(self.payload): raise ValueError('payload fingerprint mismatch')
        for f in ('bundle_id','project_id','project_version','selected_record_versions','published_at','published_by'):
            if getattr(self,f)!=getattr(self.payload,f): raise ValueError('publication binding mismatch: '+f)
        if self.validation_summary.errors or self.validation_summary.quality_status!=self.payload.quality_status: raise ValueError('invalid publication quality')
        if tuple(x.ref for x in self.record_hashes)!=self.selected_record_versions: raise ValueError('record hash bindings mismatch')
        return self

class PublishedBinding(Contract):
    ref: RecordRef
    content_sha256: Hash

PublicationBundle.model_rebuild()
