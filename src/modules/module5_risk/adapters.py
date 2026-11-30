"""Real upstream adapters. Read existing results, never call M3/M4 solvers."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Protocol

import numpy as np

from .contracts import ConsequenceDataset, ConsequenceValue, GridDefinition, RiskError, RiskPoint

M4_VERSIONS = {"jet_fire": ("m4_jet_fire_v1.0","m4_jet_fire_input_v1.0"), "fireball": ("m4_fireball_v1.0","m4_fireball_input_v1.0"), "vce": ("m4_vce_tno_v1.0","m4_vce_input_v1.0")}


def check_supported_source(dataset: ConsequenceDataset) -> None:
    d=ConsequenceDataset.model_validate(dataset)
    if d.execution_status != "succeeded":
        raise RiskError("upstream_failed","execution_status","Failed/blocked upstream result cannot be consumed",entity_id=d.result_dataset_id,stage="ingest")
    if d.consequence_type == "toxic_dispersion" and (d.time_mode != "steady" or "transient" in d.model_version or "puff" in d.model_version):
        raise RiskError("dynamic_toxicity_not_enabled","model_version","当前版本未启用动态毒性正式计算",entity_id=d.result_dataset_id,stage="ingest")
    if d.synthetic:
        if d.quality_status != "SCREENING_ONLY":
            raise RiskError("applicability_unapproved","quality_status","Synthetic data must remain SCREENING_ONLY",entity_id=d.result_dataset_id,stage="ingest")
        pair=(f"synthetic_{d.consequence_type}_v1","m5_synthetic_publication_v1")
    elif d.consequence_type == "toxic_dispersion":
        pair=("gaussian_briggs_v1.1","m3_input_v1.0")
    else: pair=M4_VERSIONS[d.consequence_type]
    from common.m4_versions import M4_SOURCE_PAIRS
    accepted=(pair,) if d.synthetic or d.consequence_type=='toxic_dispersion' else M4_SOURCE_PAIRS[d.consequence_type]
    if not d.synthetic and d.consequence_type=='toxic_dispersion':
        accepted=accepted+(("degadis_diagnostic_v0.1.2","degadis_ordinary_h2s_publication_v1"),)
    if (d.model_version,d.source_schema_version) not in accepted:
        raise RiskError("upstream_version_incompatible","model_version",f"Only registered source pairs {accepted!r} are supported; diagnostic postprocessing is not a toxicity publication",entity_id=d.result_dataset_id,stage="ingest")
    if d.quality_status in ("INVALID","NOT_JUDGED"):
        raise RiskError("applicability_unapproved","quality_status","Invalid or unreviewed consequence cannot enter risk aggregation",entity_id=d.result_dataset_id,stage="ingest")


def adapt_steady_m3(result, snapshot, *, result_dataset_id: str, source_record_id: str, input_bytes: bytes) -> ConsequenceDataset:
    """Read H2S kg/m³ from the frozen result and bind the original JSON snapshot.
    Bytes must be the actual UTF-8 source input artifact, not a caller's claimed hash.
    """
    from contracts.m3_input import M3InputSnapshot
    from modules.module3_dispersion.results import DispersionResult
    if type(result) is not DispersionResult or type(snapshot) is not M3InputSnapshot:
        raise RiskError("input_contract_error","result","Expected frozen steady DispersionResult and M3InputSnapshot",stage="ingest")
    if type(input_bytes) is not bytes:
        raise RiskError("input_contract_error","input_bytes","Original input bytes required",stage="ingest")
    snap=M3InputSnapshot.model_validate(snapshot.model_dump())
    saved=M3InputSnapshot.model_validate_json(input_bytes)
    if saved.model_dump()!=snap.model_dump() or result.snapshot_id!=snap.snapshot_id or result.scenario_id!=snap.scenario_id:
        raise RiskError("traceability_mismatch","snapshot_id","Result, immutable input and source bytes do not match",stage="ingest")
    if (result.run_status,result.model_version,result.input_schema_version)!=("succeeded","gaussian_briggs_v1.1","m3_input_v1.0"):
        raise RiskError("upstream_version_incompatible","model_version","Unexpected steady result identity",stage="ingest")
    ids=result.component_ids
    if len(set(ids))!=len(ids) or "H2S" not in ids or tuple(ids)!=tuple(c.component_id for c in snap.components):
        raise RiskError("traceability_mismatch","component_ids","H2S and matching component identities are required",stage="ingest")
    from common.grid import deterministic_grid_axis
    xa=deterministic_grid_axis(snap.domain_x_min_m,snap.domain_x_max_m,snap.grid_dx_m)
    ya=deterministic_grid_axis(snap.domain_y_min_m,snap.domain_y_max_m,snap.grid_dy_m)
    # This reads the public deterministic geometry only; no concentration is recomputed.
    x_values=xa.to_float64();y_values=ya.to_float64()
    expected_x,expected_y=np.meshgrid(x_values,y_values)
    x,y=result.x_global_m,result.y_global_m
    concentrations=result.component_concentration_kg_m3
    if x.shape!=expected_x.shape or not np.array_equal(x,expected_x) or not np.array_equal(y,expected_y) or concentrations.shape!=(len(ids),*x.shape) or result.applicability_flag.shape!=x.shape:
        raise RiskError("artifact_integrity_error","grid","Coordinate, shape or [Ny,Nx] ordering mismatch",stage="ingest")
    values=concentrations[ids.index("H2S")]
    raw_hash=hashlib.sha256()
    for a in (x,y,values):raw_hash.update(np.asarray(a,dtype='<f8').tobytes())
    raw_hash.update(json.dumps(result.applicability_flag.tolist(),ensure_ascii=False).encode())
    points=[];records=[]
    known={"valid","no_downwind","near_source_warning","low_wind_warning","physical_limit_warning"}
    for i,j in np.ndindex(x.shape):
        pid=f"y{i}_x{j}"
        points.append(RiskPoint(point_id=pid,global_x_m=float(x[i,j]),global_y_m=float(y[i,j]),evaluation_height_m=snap.eval_height_m))
        value=float(values[i,j]);state=str(result.applicability_flag[i,j])
        if state not in known:
            status,value="unknown",None
        elif not np.isfinite(value) or value<0:
            raise RiskError("numerical_error","component_concentration_kg_m3",f"Invalid value at {pid}",stage="ingest")
        elif value==0:status="exact_zero" if state=="no_downwind" else "natural_underflow"
        else:status="valid"
        records.append(ConsequenceValue(point_id=pid,value=value,value_status=status,source_state=state))
    crs=json.dumps(snap.coordinate_system.model_dump(),ensure_ascii=False,sort_keys=True,separators=(",",":"))
    return ConsequenceDataset(consequence_type="toxic_dispersion",result_dataset_id=result_dataset_id,producer_module="module3",source_scenario_id=result.scenario_id,source_run_id=result.run_id,source_schema_version=result.input_schema_version,model_version=result.model_version,implementation_revision=result.model_version,input_sha256=hashlib.sha256(input_bytes).hexdigest(),artifact_sha256=raw_hash.hexdigest(),source_record_id=source_record_id,result_basis="concentration",result_layer="raw_numeric",time_mode="steady",species_id="H2S",quantity="mass_concentration",unit="kg/m³",physical_definition="H2S_mass_concentration_at_receptor",pressure_basis=None,pressure_phase=None,pressure_statistic=None,pressure_orientation=None,grid=GridDefinition(grid_id=f"{result_dataset_id}-grid",grid_version=result.snapshot_id,crs_definition=crs,length_unit="m",support_type="node",points=tuple(points)),values=tuple(records),execution_status="succeeded",quality_status="SCREENING_ONLY",synthetic=False,source_warning_codes=tuple(w.code for w in result.warnings),effect_config_id=None,exposure_config_id=None)


class M4PublishedFieldProtocol(Protocol):
    """D09 publisher must return an already calculated and versioned scalar field."""
    def read_published_field(self) -> ConsequenceDataset: ...


def ingest_m4_publication(publication) -> ConsequenceDataset:
    """V1.3: full validated envelope/file only; no bare payload admission.

    Returned values do not substitute for the envelope in RiskRequestV13:
    retain it in m4_publications_json so the service rechecks binding at use.
    """
    from .publication_boundary import read_verified_publication
    d = read_verified_publication(publication).dataset
    check_supported_source(d)
    from .effects import validate_effect_inputs
    validate_effect_inputs(d,None,None)
    return d


def _ingest_m4_historical_dataset(publication) -> ConsequenceDataset:
    """Private V1.2 replay only. Never exported or accepted as V1.3 proof.

    Incomplete historical geometry is NOT approved by this compatibility reader;
    null/unknown remains null, quality must be SCREENING_ONLY. V1.2 results carry
    historical_replay trace and cannot be promoted to a V1.3 result.
    """
    from contracts.m4_effect_field import field_digest
    d=ConsequenceDataset.model_validate(publication)
    if d.quality_status != 'SCREENING_ONLY':
        raise RiskError('historical_replay_screening_only','quality_status','V1.2 replay cannot assert FORMAL',stage='ingest')
    if d.m4_publication_trace is not None and d.m4_publication_trace.source_xyz_m[2] != 0 and any(v.value is not None for v in d.values):
        raise RiskError('d09_domain_not_supported','source_xyz_m','Historical high-source values cannot be promoted',stage='ingest')
    if d.m4_publication_trace is not None and field_digest(d)!=d.artifact_sha256:
        raise RiskError("artifact_integrity_error","artifact_sha256","D09 scalar field changed after publication",stage="ingest")
    if d.producer_module!="module4" or d.synthetic:
        raise RiskError("input_contract_error","producer_module","Real M4 publication must be non-synthetic",stage="ingest")
    check_supported_source(d)
    if d.m4_publication_trace is not None:
        from .effects import validate_effect_inputs
        validate_effect_inputs(d,None,None)
    return d


def adapt_current_m4_result(result) -> ConsequenceDataset:
    """Frozen radius-only payloads are deliberately NOT converted into Pd fields."""
    from modules.module4_fire_explosion.contracts import JetFireResult,FireballResult,VceResult
    from modules.module4_fire_explosion.router import Module4RunResult
    payload=result.payload if type(result) is Module4RunResult else result
    if type(payload) not in (JetFireResult,FireballResult,VceResult):
        raise RiskError("input_contract_error","result","Unsupported M4 result object",stage="ingest")
    raise RiskError("continuous_m4_interface_missing","payload","当前M4只提供半径/摘要；必须由M4预先发布受体入射热通量或超压，M5禁止反演半径或重新求解",entity_id=payload.scenario_id,stage="ingest")
