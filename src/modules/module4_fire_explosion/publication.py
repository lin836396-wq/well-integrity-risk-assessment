"""D09 M4-side precomputed effect publication v0.1; never radius inversion.

Thermal kernels were extracted verbatim with explicit owner authorization.
No arbitrary horizontal-jet or elevated-source spatial mapping is introduced.
"""
from __future__ import annotations

import hashlib
import math

from contracts.m4_effect_field import GroundGridSpec, M4EffectPublication, PublicationContext, field_digest
from modules.module5_risk.contracts import ConsequenceDataset, ConsequenceValue, GridDefinition, M4PublicationTrace, RiskError
from .contracts import FireballInputSnapshot, JetFireInputSnapshot, VceInputSnapshot
from .errors import Module4CalculationError
from .fireball import fireball_heat_flux_kw_m2
from .jet_fire import vertical_heat_flux_kw_m2, vertical_radiation_parameters
from .router import route_module4
from .tno import FORMAL_TNO_DATASET_PATH, dpbar_from_rbar, load_formal_tno_dataset

PUBLISHER_VERSION = "m4_effect_publication_v0.1"
DOMAINS = {
    "vce": "VCE R=hypot(X-source_x,Y-source_y), source_z=0, receiver_z=0; finite TNO Rbar interval; no extrapolation",
    "jet_fire": "Vertical point-source jet only; leak-referenced ground radial distance 0<R<=max_calculation_distance_m; source_z=0, receiver_z=0; horizontal jet spatial mapping not approved",
    "fireball": "TNO static fireball ground horizontal radial distance x>=0; Hf=Dmax above flat ground; source_z=0, receiver_z=0; original transmission branches",
}
CONTRACTS = {"jet_fire":JetFireInputSnapshot,"fireball":FireballInputSnapshot,"vce":VceInputSnapshot}


def publish_m4_effect_field(
    consequence_type: str,
    snapshot: JetFireInputSnapshot | FireballInputSnapshot | VceInputSnapshot,
    *, input_bytes: bytes, context: PublicationContext, target_grid: GridDefinition,
    grid_spec: GroundGridSpec | None = None,
    progress_callback=None, cancel_check=None, source_publication=None,
) -> M4EffectPublication:
    """M4 evaluates before M5 reads; original UTF-8 input and caller IDs required.

    Unsupported geometry/singular/out-of-domain points remain null. Completeness
    covers only requested samples, not infinite space. No frequency is invented.
    """
    if type(consequence_type) is not str or consequence_type not in CONTRACTS:
        raise RiskError("unsupported_consequence_type","consequence_type","Only jet_fire, fireball and vce are in D09 scope")
    cls=CONTRACTS[consequence_type]
    if type(snapshot) is not cls or type(input_bytes) is not bytes:
        raise RiskError("input_contract_error","snapshot","Matching M4 snapshot and original UTF-8 bytes required")
    snap=cls.model_validate(snapshot.model_dump(mode="python"))
    try:
        text=input_bytes.decode("utf-8")
        original=cls.model_validate_json(text)
    except (UnicodeError,ValueError) as exc:
        raise RiskError("input_contract_error","input_bytes","Invalid original UTF-8 M4 input") from exc
    if original.model_dump() != snap.model_dump():
        raise RiskError("traceability_mismatch","input_bytes","Snapshot differs from original input artifact")
    ctx=PublicationContext.model_validate(context)
    grid=GridDefinition.model_validate(target_grid)
    spec=GroundGridSpec.model_validate(grid_spec) if grid_spec is not None else None
    if ctx.scenario_id != snap.scenario_id:
        raise RiskError("traceability_mismatch","scenario_id","Caller scenario must match M4 input")
    if spec is None and grid.support_type != "point_set":
        raise RiskError("input_contract_error","grid_spec","Node grid requires explicit range/spacing and ordering")
    if spec is not None and (grid.support_type != "node" or tuple((p.point_id,p.coordinate) for p in grid.points)
                            != tuple((p.point_id,p.coordinate) for p in spec.points())):
        raise RiskError("coordinate_mismatch","grid_spec","Requested grid does not equal the explicit deterministic grid")
    tno_bytes=FORMAL_TNO_DATASET_PATH.read_bytes() if consequence_type=="vce" else None
    tno=load_formal_tno_dataset() if tno_bytes is not None else None
    if source_publication is None:
        result=route_module4(consequence_type,snap).payload
    else:
        from modules.module5_risk.publication_boundary import read_verified_publication
        from .contracts import JetFireResult, FireballResult, VceResult
        source=read_verified_publication(source_publication)
        trace=source.dataset.m4_publication_trace
        if (source.input_snapshot_json!=text or source.dataset.consequence_type!=consequence_type
                or trace.physical_event_id!=ctx.physical_event_id or trace.model_variant_id!=ctx.model_variant_id
                or source.dataset.source_run_id!=ctx.calculation_batch_id):
            raise RiskError("traceability_mismatch","source_publication","原后果结果与请求来源不一致")
        result_type={"jet_fire":JetFireResult,"fireball":FireballResult,"vce":VceResult}[consequence_type]
        result=result_type.model_validate_json(source.upstream_result_json)
    curve=None
    if tno is not None:
        if FORMAL_TNO_DATASET_PATH.read_bytes()!=tno_bytes or result.tno_dataset_version!=tno.version:
            raise RiskError("artifact_integrity_error","tno_dataset","TNO asset changed during publication")
        if not math.isfinite(result.sachs_length_scale_m) or result.sachs_length_scale_m <= 0:
            raise RiskError("numerical_error","sachs_length_scale_m","Invalid upstream scale")
        curve=tno.curves[snap.r0-1]
    parameters=vertical_radiation_parameters(snap) if consequence_type=="jet_fire" and snap.jet_direction=="vertical" else None
    records=[]
    total_points=len(grid.points)
    progress_stride=max(1,total_points//100)
    for point_index,point in enumerate(grid.points,1):
        if cancel_check is not None and cancel_check():
            raise InterruptedError("用户取消了空间场生成。")
        value=None;status="unknown"
        if snap.source_z_m != 0:
            reason="unsupported_source_elevation"
        elif point.evaluation_height_m != 0:
            reason="unsupported_receptor_height"
        elif consequence_type=="jet_fire" and snap.jet_direction=="horizontal":
            reason="horizontal_jet_spatial_mapping_unapproved"
        else:
            radius=math.hypot(point.global_x_m-snap.source_x_m,point.global_y_m-snap.source_y_m)
            if not math.isfinite(radius):
                reason="non_finite_derived_distance";status="failed"
            elif radius==0 and consequence_type!="fireball":
                reason="source_singularity"
            elif consequence_type=="jet_fire" and radius>snap.max_calculation_distance_m:
                reason="outside_configured_distance"
            else:
                try:
                    if consequence_type=="vce":
                        rbar=radius/result.sachs_length_scale_m
                        if not math.isfinite(rbar) or rbar<=0:
                            raise ArithmeticError("Invalid normalized distance")
                        value=dpbar_from_rbar(tno,snap.r0,rbar)*snap.ambient_pressure_pa_a
                    elif consequence_type=="jet_fire":
                        value=vertical_heat_flux_kw_m2(radius,*parameters)*1000.0
                    else:
                        value=fireball_heat_flux_kw_m2(radius,result.fireball_center_height_m,
                            result.maximum_diameter_m,result.surface_emissive_power_kw_m2,
                            result.water_vapor_partial_pressure_pa)*1000.0
                except Module4CalculationError as exc:
                    reason=exc.code
                    status="unknown" if exc.code in ("tno_query_out_of_range","model_domain_error") else "failed"
                except (ArithmeticError,ValueError):
                    reason="non_finite_or_singular_calculation";status="failed"
                else:
                    if not math.isfinite(value) or value<0:
                        value=None;reason="invalid_derived_intensity";status="failed"
                    elif value==0:
                        value=None;reason="unresolved_numerical_underflow";status="failed"
                    else:
                        reason="within_model_domain";status="valid"
                if status!="valid":value=None
        records.append(ConsequenceValue(point_id=point.point_id,value=value,value_status=status,source_state=reason))
        # Optional desktop telemetry only.  It never enters the calculation,
        # result contract or digest and is throttled to at most about 100
        # callbacks per requested grid.
        if progress_callback is not None and (point_index==total_points or point_index%progress_stride==0):
            progress_callback(point_index,total_points)
    count=sum(row.value is not None for row in records)
    completeness=("no_valid_requested_points" if not count else
                  "complete_at_requested_points" if count==len(records) else "partial_at_requested_points")
    trace=M4PublicationTrace(publication_schema_version="m4_effect_field_v1.0",
        publication_id=ctx.publication_id,calculation_batch_id=ctx.calculation_batch_id,
        scenario_id=ctx.scenario_id,physical_event_id=ctx.physical_event_id,model_variant_id=ctx.model_variant_id,
        input_data_origin=ctx.input_data_origin,result_origin="real_model_evaluation",
        input_source_description=ctx.input_source_description,source_xyz_m=(snap.source_x_m,snap.source_y_m,snap.source_z_m),
        coordinate_origin_xyz_m=ctx.coordinate_origin_xyz_m,x_axis_definition=ctx.x_axis_definition,
        y_axis_definition=ctx.y_axis_definition,ground_reference=ctx.ground_reference,
        spatial_semantics="ground_radial_source_z_zero",model_domain=DOMAINS[consequence_type],completeness=completeness)
    blast=consequence_type=="vce"
    d=ConsequenceDataset(consequence_type=consequence_type,result_dataset_id=ctx.publication_id,
        producer_module="module4",source_scenario_id=snap.scenario_id,source_run_id=ctx.calculation_batch_id,
        source_schema_version=snap.input_schema_version,model_version=snap.model_version,
        implementation_revision=PUBLISHER_VERSION,input_sha256=hashlib.sha256(input_bytes).hexdigest(),artifact_sha256="0"*64,
        source_record_id=ctx.source_record_id,result_basis="intensity",result_layer="raw_numeric",
        time_mode="event_peak" if blast or consequence_type=="fireball" else "steady",species_id="not_applicable",
        quantity="overpressure" if blast else "heat_flux",unit="Pa" if blast else "W/m²",
        physical_definition="positive_phase_peak_side_on_overpressure" if blast else "incident_heat_flux_at_receptor",
        pressure_basis="gauge" if blast else None,pressure_phase="positive" if blast else None,
        pressure_statistic="peak" if blast else None,pressure_orientation="side_on" if blast else None,
        grid=grid,values=tuple(records),execution_status="succeeded",quality_status="SCREENING_ONLY",synthetic=False,
        source_warning_codes=(("multicomponent_fuel_screening_only",) if getattr(snap,'fuel_composition',None) is not None else ())+
                             (() if count==len(records) else ("coverage_incomplete",)),
        effect_config_id=None,exposure_config_id=None,m4_publication_trace=trace)
    d=d.model_copy(update={"artifact_sha256":field_digest(d)})
    raw_result=result.model_dump_json(indent=2)
    return M4EffectPublication(schema_version="m4_effect_field_v1.0",publisher_version=PUBLISHER_VERSION,
        input_snapshot_json=text,upstream_result_json=raw_result,
        upstream_result_sha256=hashlib.sha256(raw_result.encode("utf-8")).hexdigest(),
        tno_dataset_sha256=hashlib.sha256(tno_bytes).hexdigest() if tno_bytes is not None else None,
        tno_dataset_version=tno.version if tno else None,
        normalized_distance_min=curve.points[0].rbar if curve else None,
        normalized_distance_max=curve.points[-1].rbar if curve else None,
        grid_spec=spec,point_order="supplied_point_order" if spec is None else spec.ordering,dataset=d)
