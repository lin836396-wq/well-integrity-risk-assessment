"""V0.1 VCE ground overpressure display using the frozen D09/TNO evaluator.

The display is radial about the explicit VCE explosion source.  It never uses
the leak point, ignition point, flammable-cloud centroid, or M3 concentration
shape as a substitute for that source.  TNO curve-domain gaps remain unknown.
"""
from __future__ import annotations

import math
from collections import OrderedDict
from typing import Any

from contracts.m3_input import M3InputSnapshot
from contracts.m4_effect_field import PublicationContext
from modules.module4_fire_explosion.contracts import (
    OverpressureDamageThresholds,
    VceInputSnapshot,
    VceResult,
)
from .jet_field import JetFieldStore, verify_binding
from .m6_spatial import require_same_local_frame
from .trial_service import loads, raw, sha


class VceFieldStore(JetFieldStore):
    """Independent VCE display cache; native direct/link artifacts stay immutable."""

    model = "vce"
    version = "desktop_vce_field_v0.1"
    suffix = ".vce_fields"
    input_type = VceInputSnapshot
    result_type = VceResult
    default_max_half_width_m = 5000.0
    quantity = "overpressure"
    unit = "Pa"
    physical_definition = "positive_phase_peak_side_on_overpressure"
    display_divisor = 1000.0
    values_key = "values_kpa"
    thresholds_key = "thresholds_kpa"
    effect_name = "爆炸超压"

    def __init__(self, runs: Any):
        super().__init__(runs)
        self._native_cache = OrderedDict()
        self._projection_cache = OrderedDict()

    def _task_stamp(self, task: str, extra=()):
        folder=self.runs.root/task
        names=('request.json','binding.json','state.json','result.json',*extra)
        return tuple((name,self.runs._file_stamp(folder/name)) for name in names)

    @staticmethod
    def _bounded(cache, key, value, limit=4):
        cache[key]=value;cache.move_to_end(key)
        while len(cache)>limit:cache.popitem(last=False)

    def load_projection(self, task: str, request: dict):
        """Return one fully checked projection/geometry per immutable stamp."""
        key=(task,self._task_stamp(task,('flammable_projection.json',)))
        cached=self._projection_cache.get(key)
        if cached is not None:
            self._projection_cache.move_to_end(key);return cached
        from .flammable_projection import load_projection,cell_geometry
        projection,note=load_projection(self.runs,task,request)
        value=(projection,note,cell_geometry(projection) if projection is not None else None)
        self._bounded(self._projection_cache,key,value)
        return value

    def _linked_source_task(self, request: dict, summary: dict) -> str:
        matches = []
        selected=request.get('metadata',{}).get('linked_task_id')
        hint_key=(request.get('task_id'),summary.get('source_run_id'),self.runs.root.stat().st_mtime_ns)
        if not selected and getattr(self,'_source_hint',None) is not None:
            key,task=self._source_hint
            if key==hint_key:selected=task
        # New tasks carry the exact submitted source identity. Older results
        # retain the validated unique-match route; never guess by file name.
        sources=[(selected,*self.runs.read(selected))] if selected else self.runs.list()
        for source_task, source_request, state in sources:
            if ((source_request.get("kind"), source_request.get("model"))
                    != ("m3", "gaussian_briggs_v1.1") or state.get("status") != "succeeded"):
                continue
            try:
                document = loads((self.runs.root/source_task/"result.json").read_text(encoding="utf-8"))
                native = document.get("payload", document)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if (native.get("run_id") == summary.get("source_run_id")
                    and source_request.get("inputs") == request["inputs"].get("snapshot")
                    and native == request["inputs"].get("result")):
                matches.append((source_task, source_request))
        if len(matches) != 1:
            raise ValueError("稳态可燃云联动缺少唯一、完整的原模块3任务，不能生成新超压图。")
        source_task, source_request = matches[0]
        source_meta=source_request.get('metadata',{});meta=request.get('metadata',{})
        def map_identity(value):
            binding=value.get('map_binding') or {}
            return {key:item for key,item in binding.items() if key!='path'}
        def region_identity(value):
            rid,version=value.get('region_id'),value.get('region_version')
            for record in value.get('source_records',[]):
                if record.get('source_type')=='m1_region_selection':rid,version=record['record_id'],int(record['version'])
            return rid,version
        if (not map_identity(source_meta) or map_identity(source_meta)!=map_identity(meta)
                or region_identity(source_meta)!=region_identity(meta)):
            raise ValueError("稳态可燃云原任务与VCE联动任务的地图资料不一致。")
        # verify() has already checked the actual current map file digest,
        # frame, owner and region. Both immutable task bindings must match
        # that identity; old absolute path strings are not artifact identity.
        # Cache ONLY a source-ID hint, not data or a successful validation.
        # Each reuse above still rereads and verifies all source artifacts.
        self._source_hint=(hint_key,source_task)
        return source_task

    def _native(self, task: str, request: dict) -> tuple[VceInputSnapshot, VceResult, dict]:
        base_key=(task,id(request),self._task_stamp(task),self.runs._file_stamp(self.runs.root))
        cached=self._native_cache.get(base_key)
        if cached is not None:
            source_task=cached[2].get('source_task_id')
            source_stamp=self._task_stamp(source_task) if source_task else None
            if cached[3]==source_stamp:
                self._native_cache.move_to_end(base_key);return cached[:3]
            self._native_cache.pop(base_key,None)
        result_document = loads((self.runs.root / task / "result.json").read_text(encoding="utf-8"))
        partial=result_document.get('partial_vce')
        def read_result(value):
            if partial is None:return VceResult.model_validate(value)
            from services.vce_applicability import validate_partial
            from types import SimpleNamespace
            validate_partial(partial)
            snap=partial['input_snapshot']
            return SimpleNamespace(**{key:snap[key] for key in ('scenario_id','explosion_source_id','model_version','source_x_m','source_y_m','source_z_m','r0')},
                **{key:partial[key] for key in ('flammable_volume_m3','sachs_length_scale_m','tno_dataset_version')},partial_vce=partial)
        identity = (request.get("kind"), request.get("model"))
        if identity == ("m4", "vce"):
            snapshot = VceInputSnapshot.model_validate(request["inputs"])
            result = read_result(result_document.get("payload", result_document))
            source = {
                "route": "independent_vce",
                "route_label": "独立VCE输入",
                "flammable_volume_basis": snapshot.vs_method,
                "upstream_boundary_status": "not_applicable",
                "upstream_boundary_semantics": "独立VCE输入不声明模块3可燃云边界完整性。",
                "upstream_warning_codes": [],
            }
        elif identity == ("link", "steady_vce"):
            upstream = M3InputSnapshot.model_validate(request["inputs"]["snapshot"])
            options = request["options"]
            summary = result_document["summary"]
            downstream = result_document.get("downstream_vce_result") or {}
            result = read_result(downstream.get("payload", downstream))
            thresholds = OverpressureDamageThresholds.model_validate(
                options.get("overpressure_thresholds", {})
            )
            snapshot = VceInputSnapshot(
                scenario_id=result.scenario_id,
                explosion_source_id=options["explosion_source_id"],
                source_x_m=options["explosion_source_x_m"],
                source_y_m=options["explosion_source_y_m"],
                source_z_m=options["explosion_source_z_m"],
                vs_method="direct_input",
                r0=options["r0"],
                ambient_pressure_pa_a=upstream.ambient_pressure_pa,
                direct_vs_m3=summary["total_flammable_volume_m3"],
                overpressure_thresholds=thresholds,
            )
            if summary.get("link_version") != "m3_steady_gaussian_to_m4_vce_v1.0":
                raise ValueError("稳态可燃云联动版本不属于当前冻结链。")
            if summary.get("source_snapshot_id") != upstream.snapshot_id:
                raise ValueError("稳态可燃云来源与原输入不一致。")
            source_task = self._linked_source_task(request, summary)
            source = {
                "route": "m3_steady_gaussian_link",
                "route_label": "稳态可燃云—VCE联动",
                "flammable_volume_basis": "frozen_link_total_volume",
                "flammability_status": summary.get("flammability_status"),
                "flammability_method": summary.get("flammability_method"),
                "upstream_boundary_status": summary.get("boundary_completeness_status"),
                "upstream_boundary_semantics": summary.get("boundary_status_semantics"),
                "upstream_boundary_hit_count": summary.get("boundary_hit_count"),
                "spatial_connectivity_assessment": summary.get("spatial_connectivity_assessment"),
                "upstream_warning_codes": [item.get("code") for item in result_document.get("warnings", [])],
                "source_snapshot_id": upstream.snapshot_id,
                "source_task_id": source_task,
                "source_model_version": summary.get("source_model_version"),
            }
        else:
            raise ValueError("结果类型与当前蒸气云爆炸页面不匹配。")

        if (
            result.scenario_id != snapshot.scenario_id
            or result.explosion_source_id != snapshot.explosion_source_id
            or result.model_version != snapshot.model_version
            or (result.source_x_m, result.source_y_m, result.source_z_m)
            != (snapshot.source_x_m, snapshot.source_y_m, snapshot.source_z_m)
            or result.r0 != snapshot.r0
            or not math.isclose(
                result.flammable_volume_m3,
                float(snapshot.direct_vs_m3) if snapshot.vs_method == "direct_input" else result.flammable_volume_m3,
                rel_tol=1e-12,
                abs_tol=1e-12,
            )
        ):
            raise ValueError("VCE结果与原输入、爆炸中心或可燃体积不一致。")
        if partial is not None and partial['input_snapshot']!=snapshot.model_dump(mode='json'):
            raise ValueError('部分结果与当前任务原始VCE输入不一致。')
        source_task=source.get('source_task_id')
        source_stamp=self._task_stamp(source_task) if source_task else None
        self._bounded(self._native_cache,base_key,(snapshot,result,source,source_stamp))
        return snapshot, result, source

    def verify(self, task: str, context: Any) -> tuple:
        request, image_hash = verify_binding(self.runs, task, context,allow_partial_vce=True)
        from .vce_center_state import validate_request_center
        validate_request_center(self.runs,request)
        snapshot, result, _ = self._native(task, request)
        if request.get("kind") == "link":
            upstream = M3InputSnapshot.model_validate(request["inputs"]["snapshot"])
            require_same_local_frame(upstream.coordinate_system.model_dump_json(), context.crs)
        trace = request["metadata"].get("well_adoption", {})
        if list(trace.get("final_xyz_m", [])) != [
            snapshot.source_x_m,
            snapshot.source_y_m,
            snapshot.source_z_m,
        ]:
            raise ValueError("爆炸中心与计算时采用的位置不一致。")
        if snapshot.source_z_m != 0:
            raise ValueError("当前二维接口仅支持爆炸中心定位高度0 m，不能替换或忽略实际高度。")
        if not math.isfinite(result.sachs_length_scale_m) or result.sachs_length_scale_m <= 0:
            raise ValueError("VCE Sachs尺度无效，不能生成超压场。")
        return request, snapshot, result, image_hash

    def load(self,task,context,settings):
        request,snap,native,_=self.verify(task,context)
        if not hasattr(native,'partial_vce'):return super().load(task,context,settings)
        from .vce_partial_field import load_field
        return load_field(self,task,context,settings)

    def generate(self,task,context,settings,progress=lambda state:None,cancel_check=lambda:False):
        request,snap,native,_=self.verify(task,context)
        if not hasattr(native,'partial_vce'):return super().generate(task,context,settings,progress,cancel_check)
        from .vce_partial_field import generate_field
        return generate_field(self,task,context,settings,progress,cancel_check)

    def initial_radius(self, result: VceResult) -> float:
        return 1.1 * result.minor_injury_radius_m

    def thresholds(self, snapshot: VceInputSnapshot) -> tuple[float, float, float]:
        values = snapshot.overpressure_thresholds
        return values.minor_injury_kpa, values.severe_injury_kpa, values.fatality_kpa

    def publication_input_bytes(self, request: dict, snapshot: VceInputSnapshot) -> bytes:
        # Direct tasks preserve their original snapshot bytes.  The frozen link
        # creates the exact downstream VCE input in memory; reproduce that same
        # validated object for D09 without changing Vs, energy or native files.
        return raw(request["inputs"]) if request["kind"] == "m4" else raw(snapshot.model_dump(mode="json"))

    def publication_context(self, task: str, binding: dict, request: dict,
                            snapshot: VceInputSnapshot, radius: float) -> PublicationContext:
        route = "稳态可燃云联动" if request["kind"] == "link" else "独立VCE输入"
        return PublicationContext(
            publication_id=sha(raw([binding, radius])),
            calculation_batch_id=task,
            scenario_id=snapshot.scenario_id,
            physical_event_id=snapshot.explosion_source_id,
            model_variant_id=snapshot.model_version,
            source_record_id=task,
            input_data_origin="development_synthetic",
            input_source_description=f"用户内测{route}派生地面采样；保留原来源与筛查限制，不授予工程资格",
            coordinate_origin_xyz_m=(0.0, 0.0, 0.0),
            x_axis_definition="局部X向东",
            y_axis_definition="局部Y向北",
            ground_reference="D09批准的平坦地面0 m；非海拔、非地形",
        )

    def source_metadata(self, task: str, request: dict,
                        snapshot: VceInputSnapshot, result: VceResult) -> dict:
        _, _, source = self._native(task, request)
        return source

    def geometry(self, result: VceResult) -> dict:
        return {
            "height_basis": "D09 VCE平坦地面评价平面0 m；爆炸中心定位高度0 m",
            "direction": "ground_radial_no_wind_stretch",
            "quantity": "positive_phase_peak_side_on_gauge_overpressure_kpa",
            "distance_basis": "horizontal_radius_from_explicit_explosion_source",
            "center_basis": "VceInputSnapshot.source_xyz and explosion_source_id; not leak/ignition/cloud centroid",
            "sachs_length_scale_m": result.sachs_length_scale_m,
            "r0": result.r0,
            "tno_dataset_version": result.tno_dataset_version,
        }
