"""Gaussian puff input prototype based only on 03C technical specification V0.2.

No time-axis generation, puff discretization, concentration solver or resource
estimator is implemented here. Contract/model identifiers remain those in 03C.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, TypeAdapter, ValidationError, model_validator

from common.grid import deterministic_grid_axis
from contracts.gaussian_puff_validation import (
    Codes, DerivedPreview, NonNegativeNumber, Number, PositiveInteger,
    PositiveNumber, StrictInputModel, Text, ValidationIssue, ValidationReport,
    _plain, contract_error, fail, immutable_array, issues_from_validation,
)

INPUT_SCHEMA_VERSION = "gaussian_puff_input_v0.1"
MODEL_VERSION = "gaussian_puff_v0.1"
PROPERTY_MODEL_VERSION = "ideal_gas_same_reference_state_v1.0"
DRY_AIR_MOLAR_MASS_KG_MOL = 0.02896546
GAS_CONSTANT_J_MOL_K = 8.31446261815324
REGIME_RTOL = 1e-12
REGIME_ATOL = 1e-12
MOLE_FRACTION_TOLERANCE = 1e-6
LOW_WIND_THRESHOLD_M_S = 0.5
LIGHT_WARNING = "light_gas_buoyancy_not_modeled"


class CoordinateSystem(StrictInputModel):
    coordinate_system_id: Text
    coordinate_system_name: Text
    origin_description: Text
    x_axis_direction: Text
    y_axis_direction: Text
    length_unit: Literal["m"]
    epsg_code: Text | None


class GasComponent(StrictInputModel):
    component_id: Text
    component_name: Text
    mole_fraction: Annotated[Number, Field(ge=0, le=1)]
    molar_mass_kg_mol: PositiveNumber


class SourceDataVersion(StrictInputModel):
    source_type: Text
    record_id: Text
    version: Text


class FixedReceptor(StrictInputModel):
    receptor_id: Text
    receptor_name: Text | None = None
    global_x_m: Number
    global_y_m: Number
    evaluation_height_m: NonNegativeNumber


def _classification(ratio: float) -> str:
    if ratio > 1:
        return "heavy_gas_not_applicable"
    if ratio < 1:
        return "light_gas"
    return "neutral_gas"


class RegimeAssessment(StrictInputModel):
    property_model_version: Literal[PROPERTY_MODEL_VERSION]
    mixture_molar_mass_kg_mol: PositiveNumber
    dry_air_molar_mass_kg_mol: PositiveNumber
    gas_constant_j_mol_k: PositiveNumber
    reference_temperature_K: PositiveNumber
    reference_pressure_pa: PositiveNumber
    source_density_kg_m3: PositiveNumber
    air_density_kg_m3: PositiveNumber
    density_ratio: PositiveNumber
    regime_classification: Literal["neutral_gas", "light_gas", "heavy_gas_not_applicable"]
    assessment_warning_codes: Codes

    @model_validator(mode="after")
    def check_fixed_semantics(self):
        errors = []
        for field, expected in (("dry_air_molar_mass_kg_mol", DRY_AIR_MOLAR_MASS_KG_MOL),
                                ("gas_constant_j_mol_k", GAS_CONSTANT_J_MOL_K)):
            if getattr(self, field) != expected:
                errors.append(contract_error("regime_assessment_error", field, "物性常数必须与03C精确一致"))
        expected_class = _classification(self.density_ratio)
        if self.regime_classification != expected_class:
            errors.append(contract_error("regime_assessment_error", "regime_classification", "分类与未舍入密度比不一致"))
        expected_codes = (LIGHT_WARNING,) if expected_class == "light_gas" else ()
        if self.assessment_warning_codes != expected_codes:
            errors.append(contract_error("regime_assessment_error", "assessment_warning_codes", "密度分类和警告码不一致"))
        if errors:
            raise ValidationError.from_exception_data(type(self).__name__, errors)
        return self


Components = Annotated[tuple[GasComponent, ...], Field(min_length=1), BeforeValidator(immutable_array)]
Versions = Annotated[tuple[SourceDataVersion, ...], Field(min_length=2), BeforeValidator(immutable_array)]
Heights = Annotated[tuple[NonNegativeNumber, ...], Field(min_length=1), BeforeValidator(immutable_array)]
Receptors = Annotated[tuple[FixedReceptor, ...], BeforeValidator(immutable_array)]
OutputTimes = Annotated[tuple[NonNegativeNumber, ...], Field(min_length=1), BeforeValidator(immutable_array)]


class GaussianPuffInputSnapshot(StrictInputModel):
    OMIT_WHEN_NONE = frozenset({"output_times_s"})

    snapshot_id: Text
    input_schema_version: Literal[INPUT_SCHEMA_VERSION]
    model_version: Literal[MODEL_VERSION]
    scenario_id: Text
    scenario_version: PositiveInteger
    validated_at: Text
    source_data_versions: Versions
    release_start_time_s: NonNegativeNumber
    release_stop_time_s: Number
    calculation_end_time_s: Number
    puff_release_interval_s: PositiveNumber
    output_interval_s: PositiveNumber
    # Omitted only; explicit null or [] is invalid. None is an internal absent marker.
    output_times_s: OutputTimes = None
    release_rate_kg_s: PositiveNumber
    source_x_m: Number
    source_y_m: Number
    source_height_m: NonNegativeNumber
    source_geometry: Literal["point"]
    wind_x_m_s: Number
    wind_y_m_s: Number
    wind_reference_height_m: PositiveNumber
    stability_class: Literal["A", "B", "C", "D", "E", "F"]
    surface_category: Literal["open_country", "urban"]
    sigma_x_method: Literal["horizontal_isotropy_sigma_x_equals_sigma_y"]
    ambient_temperature_k: PositiveNumber
    ambient_pressure_pa: PositiveNumber
    regime_assessment: RegimeAssessment
    gas_mixture_id: Text
    gas_mixture_version: Text
    components: Components
    coordinate_system: CoordinateSystem
    domain_x_min_m: Number
    domain_x_max_m: Number
    domain_y_min_m: Number
    domain_y_max_m: Number
    grid_dx_m: PositiveNumber
    grid_dy_m: PositiveNumber
    eval_heights_m: Heights
    fixed_receptors: Receptors = ()
    confirmed_warning_codes: Codes

    @model_validator(mode="before")
    @classmethod
    def validate_complete_input(cls, data: Any):
        data = _plain(data)
        values, errors, _, _ = _analyse_input(data)
        if errors:
            raise ValidationError.from_exception_data(cls.__name__, errors)
        if values.get("output_times_s") is None:
            values.pop("output_times_s", None)
        return values

    def model_dump(self, **kwargs: Any):
        # Omitted optional output times serialize as absent, never invalid null.
        data = super().model_dump(**kwargs)
        if self.output_times_s is None:
            data.pop("output_times_s", None)
        return data

    def model_dump_json(self, **kwargs: Any):
        # Explicit UTF-8 JSON contract; canonical full snapshot only.
        unsupported = set(kwargs) - {"indent", "ensure_ascii"}
        if unsupported:
            fail("input_error", "serialization", "快照JSON不得通过过滤参数变成不完整合同")
        return self.to_json(indent=kwargs.get("indent", 2))

    def validation_report(self) -> ValidationReport:
        return validate_input(self)


@lru_cache(maxsize=None)
def _field_adapter(name: str) -> TypeAdapter:
    return TypeAdapter(GaussianPuffInputSnapshot.model_fields[name].rebuild_annotation())


def _field_code(name: str, value: Any, kind: str) -> str:
    # Type errors stay input_error. Domain-specific ranges retain 03C codes.
    if name in {"wind_x_m_s", "wind_y_m_s", "stability_class", "surface_category"} and type(value) in (list, tuple):
        return "unsupported_meteorology"
    if kind in {"value_error", "float_type", "int_type", "string_type", "tuple_type", "extra_forbidden", "missing"}:
        return "input_error"
    if name in {"stability_class", "surface_category"}:
        return "enum_error"
    if name == "components":
        return "composition_error"
    if name == "fixed_receptors":
        return "receptor_definition_error"
    if name == "regime_assessment":
        return "regime_assessment_error"
    if name == "source_geometry":
        return "unsupported_source"
    if name == "sigma_x_method":
        return "model_configuration_error"
    if name in {"puff_release_interval_s", "output_interval_s"}:
        return "time_step_error"
    if name == "release_rate_kg_s":
        return "release_rate_error"
    if name.startswith("grid_"):
        return "grid_definition_error"
    if name == "output_times_s":
        return "time_axis_error"
    return "input_error" if kind == "literal_error" else "range_error"


def _warning(code: str, field: str, message: str, action: str) -> ValidationIssue:
    return ValidationIssue(code=code, field=field, message=message,
                           severity="warning", suggested_action=action)


def _compute_regime(components: tuple[GasComponent, ...], temperature: float, pressure: float) -> RegimeAssessment:
    try:
        molar_mass = math.fsum(c.mole_fraction * c.molar_mass_kg_mol for c in components)
        source_density = pressure * molar_mass / (GAS_CONSTANT_J_MOL_K * temperature)
        air_density = pressure * DRY_AIR_MOLAR_MASS_KG_MOL / (GAS_CONSTANT_J_MOL_K * temperature)
        # Algebraically identical same-reference-state form; no decimal rounding.
        ratio = molar_mass / DRY_AIR_MOLAR_MASS_KG_MOL
        if not all(math.isfinite(v) and v > 0 for v in (molar_mass, source_density, air_density, ratio)):
            raise ArithmeticError("派生密度或密度比非有限/非正")
    except (ArithmeticError, ValueError) as exc:
        fail("regime_assessment_error", "regime_assessment", str(exc))
    classification = _classification(ratio)
    return RegimeAssessment(
        property_model_version=PROPERTY_MODEL_VERSION,
        mixture_molar_mass_kg_mol=molar_mass,
        dry_air_molar_mass_kg_mol=DRY_AIR_MOLAR_MASS_KG_MOL,
        gas_constant_j_mol_k=GAS_CONSTANT_J_MOL_K,
        reference_temperature_K=temperature, reference_pressure_pa=pressure,
        source_density_kg_m3=source_density, air_density_kg_m3=air_density,
        density_ratio=ratio, regime_classification=classification,
        assessment_warning_codes=(LIGHT_WARNING,) if ratio < 1 else (),
    )


def _component_errors(components: tuple[GasComponent, ...]) -> list[dict]:
    errors = []
    if len({c.component_id for c in components}) != len(components):
        errors.append(contract_error("composition_error", "components", "组分ID不得重复"))
    if abs(math.fsum(c.mole_fraction for c in components) - 1) > MOLE_FRACTION_TOLERANCE:
        errors.append(contract_error("composition_error", "components.mole_fraction", "摩尔分数合计超出1e-6容差；不得自动归一化"))
    return errors


def derive_regime_assessment(components: Any, ambient_temperature_k: Any,
                             ambient_pressure_pa: Any) -> RegimeAssessment:
    """Generate the 11 derived fields, without creating a snapshot or a scenario.

    Heavy/light classification is returned here for diagnosis; snapshot validation
    independently recomputes this object and enforces its applicability gate.
    """
    parsed = TypeAdapter(Components).validate_python(_plain(components), strict=True)
    temperature = TypeAdapter(PositiveNumber).validate_python(ambient_temperature_k, strict=True)
    pressure = TypeAdapter(PositiveNumber).validate_python(ambient_pressure_pa, strict=True)
    errors = _component_errors(parsed)
    if errors:
        raise ValidationError.from_exception_data("RegimeAssessment", errors)
    return _compute_regime(tuple(sorted(parsed, key=lambda c: c.component_id)), temperature, pressure)


def _grid_axis_count(minimum: float, maximum: float, step: float) -> int:
    axis = deterministic_grid_axis(minimum, maximum, step)
    if axis.count > 1:
        # Conservative float64 representability guard without allocating an axis.
        # A step smaller than endpoint ULP cannot certify strict monotonicity.
        largest_ulp = max(math.ulp(minimum), math.ulp(float(axis.last)))
        if step < largest_ulp:
            raise ValueError("步长小于坐标范围的float64可分辨间距，不能证明严格递增")
    return axis.count


def _analyse_input(data: Any):
    """Validate independent fields once, then all safe cross-field relationships."""
    errors: list[dict] = []
    values: dict[str, Any] = {}
    warnings = [_warning("resource_policy_not_configured", "derived_preview.resource_budget_status",
                         "资源预检策略尚未批准；本原型不代表资源验收通过。", "后续原型性能实测后批准资源策略。")]
    preview: dict = {}
    if type(data) is not dict:
        errors.append(contract_error("input_error", "input", "输入必须为完整对象"))
        return values, errors, warnings, DerivedPreview()
    fields = GaussianPuffInputSnapshot.model_fields
    for name in sorted(data.keys() - fields.keys(), key=str):
        errors.append(contract_error("input_error", str(name), "03C未定义的额外字段"))
    for name, definition in fields.items():
        if name not in data:
            if definition.is_required():
                errors.append(contract_error("input_error", name, "缺少必填字段"))
            else:
                values[name] = definition.default
            continue
        try:
            values[name] = _field_adapter(name).validate_python(data[name], strict=True)
        except ValidationError as exc:
            for item in exc.errors(include_url=False):
                location = ".".join((name, *(str(p) for p in item["loc"])))
                errors.append(contract_error(_field_code(name, data[name], item["type"]), location,
                                             item["msg"]))

    def has(*names):
        return all(name in values for name in names)

    def add(code, field, message, action="按03C V0.2核对原始输入；不得篡改真实物理状态。"):
        errors.append(contract_error(code, field, message, action))

    if has("validated_at"):
        try:
            stamp = datetime.fromisoformat(values["validated_at"])
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("时间必须包含UTC偏移")
            if stamp > datetime.now(timezone.utc):
                raise ValueError("校验时间不得晚于本次快照构造时间")
        except ValueError as exc:
            add("input_error", "validated_at", str(exc))
    if has("release_start_time_s", "release_stop_time_s"):
        if values["release_start_time_s"] >= values["release_stop_time_s"]:
            add("time_order_error", "release_start_time_s/release_stop_time_s", "必须满足start<stop")
    if has("release_stop_time_s", "calculation_end_time_s"):
        if values["release_stop_time_s"] > values["calculation_end_time_s"]:
            add("time_order_error", "release_stop_time_s/calculation_end_time_s", "必须满足stop≤end")
    if values.get("output_times_s") is not None:
        times = values["output_times_s"]
        if any(b <= a for a, b in zip(times, times[1:])):
            add("time_axis_error", "output_times_s", "显式输出时刻必须严格递增且唯一")
        if has("calculation_end_time_s") and any(t > values["calculation_end_time_s"] for t in times):
            add("time_axis_error", "output_times_s", "显式输出时刻必须在[0,end]内")
    if has("wind_x_m_s", "wind_y_m_s"):
        speed = math.hypot(values["wind_x_m_s"], values["wind_y_m_s"])
        if not math.isfinite(speed) or speed == 0:
            add("model_not_applicable", "wind_x_m_s/wind_y_m_s", "合成风速必须为有限正数")
        elif speed < LOW_WIND_THRESHOLD_M_S:
            warnings.append(_warning("low_wind_warning", "wind_x_m_s/wind_y_m_s",
                                     "合成风速低于0.5 m/s试算提示阈值。", "确认低风速适用性提示后继续；该阈值不是通用物理标准。"))
    for axis in ("x", "y"):
        lower, upper, step = f"domain_{axis}_min_m", f"domain_{axis}_max_m", f"grid_d{axis}_m"
        if has(lower, upper, step):
            try:
                preview[f"estimated_grid_n{axis}"] = _grid_axis_count(values[lower], values[upper], values[step])
            except (ArithmeticError, ValueError) as exc:
                add("grid_definition_error", f"{lower}/{upper}/{step}", str(exc))
        if has(lower, upper, f"source_{axis}_m") and values[lower] < values[upper]:
            if not values[lower] <= values[f"source_{axis}_m"] <= values[upper]:
                add("source_outside_domain", f"source_{axis}_m", "源点必须位于输出域内")
    if all(k in preview for k in ("estimated_grid_nx", "estimated_grid_ny")):
        preview["estimated_grid_points"] = preview["estimated_grid_nx"] * preview["estimated_grid_ny"]
    if has("eval_heights_m"):
        heights = values["eval_heights_m"]
        if len(set(heights)) != len(heights):
            add("range_error", "eval_heights_m", "评价高度不得重复")
        else:
            preview["evaluation_height_count"] = len(heights)
    if has("fixed_receptors"):
        receptors = values["fixed_receptors"]
        if len({r.receptor_id for r in receptors}) != len(receptors):
            add("receptor_definition_error", "fixed_receptors", "受体ID不得重复")
        else:
            values["fixed_receptors"] = tuple(sorted(receptors, key=lambda r: r.receptor_id))
            preview["fixed_receptor_count"] = len(receptors)

    components_ok = False
    if has("components"):
        component_errors = _component_errors(values["components"])
        errors.extend(component_errors)
        components_ok = not component_errors
        values["components"] = tuple(sorted(values["components"], key=lambda c: c.component_id))
    recomputed = None
    if components_ok and has("ambient_temperature_k", "ambient_pressure_pa"):
        try:
            recomputed = _compute_regime(values["components"], values["ambient_temperature_k"], values["ambient_pressure_pa"])
        except ValidationError as exc:
            errors.extend(contract_error(i.code, i.field, i.message, i.suggested_action)
                          for i in issues_from_validation(exc))
    if recomputed is not None:
        if recomputed.density_ratio > 1:
            add("model_not_applicable", "regime_assessment.density_ratio", "统一参考状态密度比大于1，动态高斯不适用。",
                "核对真实组分和参考状态；建议转入DEGADIS重气分支。")
        elif recomputed.density_ratio < 1:
            warnings.append(_warning(LIGHT_WARNING, "regime_assessment.density_ratio",
                                     "源气在统一参考状态下轻于干空气，但gaussian_puff_v0.1不计算轻气或热浮升。",
                                     "核对组分与参考状态；仅在接受忽略浮升的项目简化后确认，或改用具备相应物理过程的模型。"))
        if has("regime_assessment"):
            supplied = values["regime_assessment"]
            for field in RegimeAssessment.model_fields:
                actual, expected = getattr(supplied, field), getattr(recomputed, field)
                if field in {"reference_temperature_K", "reference_pressure_pa"}:
                    matches = actual == expected
                elif type(expected) is float:
                    matches = abs(actual - expected) <= REGIME_ATOL + REGIME_RTOL * abs(expected)
                else:
                    matches = actual == expected
                if not matches:
                    add("regime_assessment_error", f"regime_assessment.{field}", "快照派生值与当前组分/参考状态重算值不一致")
    if has("source_data_versions"):
        versions = values["source_data_versions"]
        keys = [(v.source_type, v.record_id) for v in versions]
        if len(keys) != len(set(keys)):
            add("traceability_error", "source_data_versions", "来源类型/记录组合必须唯一")
        for source_type in ("coordinate_system", "gas_mixture"):
            matching = [v for v in versions if v.source_type == source_type]
            if len(matching) != 1:
                add("traceability_error", "source_data_versions", f"{source_type}必须且只能有一条记录")
            elif source_type == "coordinate_system" and has("coordinate_system"):
                if matching[0].record_id != values["coordinate_system"].coordinate_system_id:
                    add("traceability_error", "source_data_versions.coordinate_system", "坐标系来源ID不一致")
            elif source_type == "gas_mixture" and has("gas_mixture_id", "gas_mixture_version"):
                if matching[0].record_id != values["gas_mixture_id"] or matching[0].version != values["gas_mixture_version"]:
                    add("traceability_error", "source_data_versions.gas_mixture", "气质来源ID或版本不一致")
        values["source_data_versions"] = tuple(sorted(versions, key=lambda v: (v.source_type, v.record_id, v.version)))
    triggered = {w.code for w in warnings if w.requires_confirmation}
    if has("confirmed_warning_codes"):
        codes = values["confirmed_warning_codes"]
        if len(codes) != len(set(codes)) or not set(codes) <= triggered:
            add("warning_confirmation_error", "confirmed_warning_codes", "确认码重复、未知、未触发或无需确认")
        values["confirmed_warning_codes"] = tuple(sorted(codes))
    else:
        codes = ()
    for code in sorted(triggered - set(codes)):
        add("warning_confirmation_required", "confirmed_warning_codes", f"必须先确认警告：{code}", "核对并明确接受警告后，将相应代码加入确认记录。")
    return values, errors, warnings, DerivedPreview(**preview)


def validate_input(data: Any) -> ValidationReport:
    """Collect independent input errors and safe previews without constructing a snapshot."""
    values, errors, warnings, preview = _analyse_input(_plain(data))
    issues = issues_from_validation(ValidationError.from_exception_data("GaussianPuffInputSnapshot", errors)) if errors else ()
    triggered = {w.code for w in warnings if w.requires_confirmation}
    # Invalid supplied records remain errors. Report echoes only admissible confirmations.
    codes = tuple(sorted(set(values.get("confirmed_warning_codes", ())) & triggered))
    return ValidationReport(errors=issues, warnings=tuple(warnings),
                            confirmed_warning_codes=codes, derived_preview=preview)


def load_snapshot_json(path: str | Path) -> GaussianPuffInputSnapshot:
    return GaussianPuffInputSnapshot.from_json_file(path)


def write_snapshot_json(snapshot: GaussianPuffInputSnapshot, path: str | Path) -> Path:
    return GaussianPuffInputSnapshot.model_validate(snapshot).write_json(path)
