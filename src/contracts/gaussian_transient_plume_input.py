"""03C V0.3 input/validation prototype for the finite-duration plume branch.

This module intentionally contains no plume concentration or propagation-field
calculation.  It defines the independent 68-field snapshot, the 28-field
validation/preview structures, defensive property assessment, output-time
preview semantics, warning confirmation, traceability, and UTF-8 JSON I/O.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, TypeAdapter, ValidationError, model_validator

from common.grid import deterministic_grid_axis
from contracts.gaussian_transient_plume_validation import (
    Codes,
    DerivedPreview,
    NonNegativeNumber,
    Number,
    PositiveInteger,
    PositiveNumber,
    StrictInputModel,
    Text,
    ValidationIssue,
    ValidationReport,
    contract_error,
    fail,
    immutable_array,
    issues_from_validation,
    plain,
)

INPUT_SCHEMA_VERSION = "gaussian_transient_plume_input_v0.1"
MODEL_VERSION = "gaussian_transient_plume_v0.1"
PROPERTY_MODEL_VERSION = "ideal_gas_same_reference_state_v1.0"
DRY_AIR_MOLAR_MASS_KG_MOL = 0.02896546
GAS_CONSTANT_J_MOL_K = 8.31446261815324
REGIME_RTOL = 1e-12
REGIME_ATOL = 1e-12
MOLE_FRACTION_TOLERANCE = 1e-6
LOW_WIND_THRESHOLD_M_S = 0.5
NEAR_SOURCE_DISTANCE_M = 100.0
LONGITUDINAL_WARNING = "longitudinal_dispersion_not_modeled"
LIGHT_WARNING = "light_gas_buoyancy_not_modeled"
LOW_WIND_WARNING = "low_wind_warning"
NEAR_SOURCE_WARNING = "near_source_warning"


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
    if ratio > 1.0:
        return "heavy_gas_not_applicable"
    if ratio < 1.0:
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
    regime_classification: Literal[
        "neutral_gas", "light_gas", "heavy_gas_not_applicable"
    ]
    assessment_warning_codes: Codes

    @model_validator(mode="after")
    def fixed_semantics(self):
        errors: list[dict] = []
        for field, expected in (
            ("dry_air_molar_mass_kg_mol", DRY_AIR_MOLAR_MASS_KG_MOL),
            ("gas_constant_j_mol_k", GAS_CONSTANT_J_MOL_K),
        ):
            if getattr(self, field) != expected:
                errors.append(contract_error(
                    "regime_assessment_error", field,
                    "物性常数必须与03C V0.3精确一致。",
                ))
        expected_class = _classification(self.density_ratio)
        if self.regime_classification != expected_class:
            errors.append(contract_error(
                "regime_assessment_error", "regime_classification",
                "分类必须与未舍入密度比严格一致。",
            ))
        expected_codes = (LIGHT_WARNING,) if expected_class == "light_gas" else ()
        if self.assessment_warning_codes != expected_codes:
            errors.append(contract_error(
                "regime_assessment_error", "assessment_warning_codes",
                "密度筛选警告必须与分类一致，且不得包含纵向弥散警告。",
            ))
        if errors:
            raise ValidationError.from_exception_data(type(self).__name__, errors)
        return self


Components = Annotated[tuple[GasComponent, ...], Field(min_length=1), BeforeValidator(immutable_array)]
Versions = Annotated[tuple[SourceDataVersion, ...], Field(min_length=2), BeforeValidator(immutable_array)]
Heights = Annotated[tuple[NonNegativeNumber, ...], Field(min_length=1), BeforeValidator(immutable_array)]
Receptors = Annotated[tuple[FixedReceptor, ...], BeforeValidator(immutable_array)]
ExplicitOutputTimes = Annotated[
    tuple[NonNegativeNumber, ...], Field(min_length=1), BeforeValidator(immutable_array)
]


class GaussianTransientPlumeInputSnapshot(StrictInputModel):
    """Immutable V0.3 candidate snapshot: 38 top-level + 30 nested fields."""

    OMIT_WHEN_NONE = frozenset({"explicit_output_times_s"})

    snapshot_id: Text
    input_schema_version: Literal[INPUT_SCHEMA_VERSION]
    model_version: Literal[MODEL_VERSION]
    scenario_id: Text
    scenario_version: PositiveInteger
    validated_at: Text
    source_data_versions: Versions
    release_start_time_s: NonNegativeNumber
    release_end_time_s: Number
    calculation_end_time_s: Number
    output_interval_s: PositiveNumber
    # Omitted is valid. Explicit null and [] are invalid at every public input path.
    explicit_output_times_s: ExplicitOutputTimes = None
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
        values, errors, _, _ = _analyse_input(plain(data))
        if errors:
            raise ValidationError.from_exception_data(cls.__name__, errors)
        if values.get("explicit_output_times_s") is None:
            values.pop("explicit_output_times_s", None)
        return values

    def model_dump(self, **kwargs: Any):
        data = super().model_dump(**kwargs)
        if self.explicit_output_times_s is None:
            data.pop("explicit_output_times_s", None)
        return data

    def model_dump_json(self, **kwargs: Any):
        unsupported = set(kwargs) - {"indent", "ensure_ascii"}
        if unsupported:
            fail("input_error", "serialization",
                 "快照JSON不得通过过滤参数变成不完整合同。")
        return self.to_json(indent=kwargs.get("indent", 2))

    def validation_report(self) -> ValidationReport:
        return validate_input(self)


@lru_cache(maxsize=None)
def _field_adapter(name: str) -> TypeAdapter:
    return TypeAdapter(
        GaussianTransientPlumeInputSnapshot.model_fields[name].rebuild_annotation()
    )


def _field_code(name: str, raw: Any, kind: str) -> str:
    if name in {"wind_x_m_s", "wind_y_m_s", "stability_class", "surface_category"} \
            and type(raw) in (list, tuple):
        return "unsupported_meteorology"
    if kind in {
        "value_error", "float_type", "int_type", "string_type", "tuple_type",
        "extra_forbidden", "missing",
    }:
        return "input_error"
    if name in {"stability_class", "surface_category"} and kind == "literal_error":
        return "enum_error"
    if name == "components":
        return "composition_error"
    if name == "fixed_receptors":
        return "receptor_definition_error"
    if name == "regime_assessment":
        return "regime_assessment_error"
    if name == "source_geometry":
        return "unsupported_source"
    if name == "output_interval_s":
        return "time_step_error"
    if name == "explicit_output_times_s":
        return "time_axis_error"
    if name == "release_rate_kg_s":
        return "release_rate_error"
    if name.startswith("grid_"):
        return "grid_definition_error"
    return "input_error" if kind == "literal_error" else "range_error"


def _warning(code: str, field: str, message: str, action: str) -> ValidationIssue:
    return ValidationIssue(
        code=code, field=field, message=message,
        severity="warning", suggested_action=action,
    )


def _compute_regime(components: tuple[GasComponent, ...], temperature: float,
                    pressure: float) -> RegimeAssessment:
    try:
        molar_mass = math.fsum(
            item.mole_fraction * item.molar_mass_kg_mol for item in components
        )
        source_density = pressure * molar_mass / (GAS_CONSTANT_J_MOL_K * temperature)
        air_density = (
            pressure * DRY_AIR_MOLAR_MASS_KG_MOL
            / (GAS_CONSTANT_J_MOL_K * temperature)
        )
        ratio = molar_mass / DRY_AIR_MOLAR_MASS_KG_MOL
        if not all(math.isfinite(value) and value > 0 for value in (
            molar_mass, source_density, air_density, ratio,
        )):
            raise ArithmeticError("派生摩尔质量、密度或密度比必须为有限正数。")
    except (ArithmeticError, OverflowError, ValueError) as exc:
        fail("regime_assessment_error", "regime_assessment", str(exc))
    classification = _classification(ratio)
    return RegimeAssessment(
        property_model_version=PROPERTY_MODEL_VERSION,
        mixture_molar_mass_kg_mol=molar_mass,
        dry_air_molar_mass_kg_mol=DRY_AIR_MOLAR_MASS_KG_MOL,
        gas_constant_j_mol_k=GAS_CONSTANT_J_MOL_K,
        reference_temperature_K=temperature,
        reference_pressure_pa=pressure,
        source_density_kg_m3=source_density,
        air_density_kg_m3=air_density,
        density_ratio=ratio,
        regime_classification=classification,
        assessment_warning_codes=(LIGHT_WARNING,) if ratio < 1.0 else (),
    )


def _component_errors(components: tuple[GasComponent, ...]) -> list[dict]:
    errors: list[dict] = []
    if len({item.component_id for item in components}) != len(components):
        errors.append(contract_error(
            "composition_error", "components", "组分ID不得重复。"
        ))
    total = math.fsum(item.mole_fraction for item in components)
    if abs(total - 1.0) > MOLE_FRACTION_TOLERANCE:
        errors.append(contract_error(
            "composition_error", "components.mole_fraction",
            "摩尔分数合计超出1e-6容差；不得自动归一化。",
        ))
    return errors


def derive_regime_assessment(components: Any, ambient_temperature_k: Any,
                             ambient_pressure_pa: Any) -> RegimeAssessment:
    parsed = TypeAdapter(Components).validate_python(plain(components), strict=True)
    temperature = TypeAdapter(PositiveNumber).validate_python(
        ambient_temperature_k, strict=True
    )
    pressure = TypeAdapter(PositiveNumber).validate_python(
        ambient_pressure_pa, strict=True
    )
    errors = _component_errors(parsed)
    if errors:
        raise ValidationError.from_exception_data("RegimeAssessment", errors)
    return _compute_regime(
        tuple(sorted(parsed, key=lambda item: item.component_id)),
        temperature,
        pressure,
    )


def _grid_axis_count(minimum: float, maximum: float, step: float) -> int:
    axis = deterministic_grid_axis(minimum, maximum, step)
    if axis.count > 1:
        largest_ulp = max(math.ulp(minimum), math.ulp(float(axis.last)))
        if step < largest_ulp:
            raise ValueError(
                "步长小于坐标范围的float64可分辨间距，不能证明严格递增。"
            )
    return axis.count


def _default_output_axis(calculation_end_time_s: float,
                         output_interval_s: float) -> tuple[int, Decimal, Decimal, bool]:
    end = Decimal(str(calculation_end_time_s))
    step = Decimal(str(output_interval_s))
    intervals = int(end // step)
    regular_last = Decimal(intervals) * step
    count = intervals + 1
    append_end = regular_last != end
    if append_end:
        count += 1
    if count > 1:
        previous = regular_last if append_end else Decimal(max(intervals - 1, 0)) * step
        if float(previous) >= float(end):
            raise ValueError("输出时刻不能表示为严格递增的float64序列。")
    return count, end, step, append_end


def derive_output_times(snapshot: GaussianTransientPlumeInputSnapshot) -> tuple[float, ...]:
    """Return the V0.3 output-time preview; this is not a solver time step."""
    checked = GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    if checked.explicit_output_times_s is not None:
        return checked.explicit_output_times_s
    count, end, step, append_end = _default_output_axis(
        checked.calculation_end_time_s, checked.output_interval_s
    )
    regular_count = count - 1 if append_end else count
    values = tuple(float(Decimal(index) * step) for index in range(regular_count))
    if append_end:
        values += (float(end),)
    if len(values) != count or any(b <= a for a, b in zip(values, values[1:])):
        fail("time_axis_error", "output_interval_s",
             "输出时间轴无法保持严格递增。")
    return values


def _analyse_input(data: Any):
    errors: list[dict] = []
    values: dict[str, Any] = {}
    warnings = [_warning(
        LONGITUDINAL_WARNING,
        "model_version",
        "本模型不计算纵向湍流弥散；前缘和后缘仅按平均风速平流。",
        "仅在接受该限制时确认，或改用能描述纵向弥散的模型。",
    )]
    preview: dict[str, Any] = {"resource_budget_status": "not_configured"}
    if type(data) is not dict:
        errors.append(contract_error("input_error", "input", "输入必须为完整对象。"))
        errors.append(contract_error(
            "warning_confirmation_required", "confirmed_warning_codes",
            f"必须先确认警告：{LONGITUDINAL_WARNING}",
            "提供完整对象并确认纵向弥散未建模限制。",
        ))
        return values, errors, warnings, DerivedPreview(**preview)

    fields = GaussianTransientPlumeInputSnapshot.model_fields
    for name in sorted(data.keys() - fields.keys(), key=str):
        errors.append(contract_error(
            "input_error", str(name), "03C V0.3未定义的额外或旧字段。"
        ))
    for name, definition in fields.items():
        if name not in data:
            if definition.is_required():
                errors.append(contract_error("input_error", name, "缺少必填字段。"))
            else:
                values[name] = definition.default
            continue
        try:
            values[name] = _field_adapter(name).validate_python(data[name], strict=True)
        except ValidationError as exc:
            for item in exc.errors(include_url=False):
                location = ".".join((name, *(str(part) for part in item["loc"])))
                errors.append(contract_error(
                    _field_code(name, data[name], item["type"]),
                    location,
                    item["msg"],
                ))

    def has(*names: str) -> bool:
        return all(name in values for name in names)

    def add(code: str, field: str, message: str,
            action: str = "按03C V0.3核对原始输入，不得篡改真实物理状态。"): 
        errors.append(contract_error(code, field, message, action))

    if has("validated_at"):
        try:
            stamp = datetime.fromisoformat(values["validated_at"])
            if stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError("时间必须包含UTC偏移。")
            if stamp > datetime.now(timezone.utc):
                raise ValueError("校验时间不得晚于本次快照构造时间。")
        except ValueError as exc:
            add("input_error", "validated_at", str(exc))

    if has("release_start_time_s", "release_end_time_s") \
            and values["release_start_time_s"] >= values["release_end_time_s"]:
        add("time_order_error", "release_start_time_s/release_end_time_s",
            "必须满足release_start_time_s < release_end_time_s。")
    if has("release_end_time_s", "calculation_end_time_s") \
            and values["release_end_time_s"] > values["calculation_end_time_s"]:
        add("time_order_error", "release_end_time_s/calculation_end_time_s",
            "必须满足release_end_time_s ≤ calculation_end_time_s。")

    output_times_valid = False
    if has("explicit_output_times_s"):
        times = values["explicit_output_times_s"]
        if times is None:
            output_times_valid = True
        else:
            if any(b <= a for a, b in zip(times, times[1:])):
                add("time_axis_error", "explicit_output_times_s",
                    "显式输出时刻必须严格递增且唯一。")
            elif has("calculation_end_time_s") and any(
                value > values["calculation_end_time_s"] for value in times
            ):
                add("time_axis_error", "explicit_output_times_s",
                    "显式输出时刻必须在[0, calculation_end_time_s]内。")
            else:
                output_times_valid = True
                preview["estimated_output_time_count"] = len(times)
    if output_times_valid and values.get("explicit_output_times_s") is None \
            and has("calculation_end_time_s", "output_interval_s"):
        try:
            preview["estimated_output_time_count"] = _default_output_axis(
                values["calculation_end_time_s"], values["output_interval_s"]
            )[0]
        except (ArithmeticError, ValueError) as exc:
            add("time_axis_error", "output_interval_s/calculation_end_time_s", str(exc))

    if has("wind_x_m_s", "wind_y_m_s"):
        speed = math.hypot(values["wind_x_m_s"], values["wind_y_m_s"])
        if not math.isfinite(speed) or speed == 0.0:
            add("model_not_applicable", "wind_x_m_s/wind_y_m_s",
                "合成风速必须为有限正数。")
        elif speed < LOW_WIND_THRESHOLD_M_S:
            warnings.append(_warning(
                LOW_WIND_WARNING,
                "wind_x_m_s/wind_y_m_s",
                "合成风速低于0.5 m/s试算管理阈值。",
                "确认低风速提示后继续；0.5 m/s不是通用物理标准。",
            ))

    for axis in ("x", "y"):
        lower = f"domain_{axis}_min_m"
        upper = f"domain_{axis}_max_m"
        step = f"grid_d{axis}_m"
        if has(lower, upper, step):
            try:
                preview[f"estimated_grid_n{axis}"] = _grid_axis_count(
                    values[lower], values[upper], values[step]
                )
            except (ArithmeticError, ValueError) as exc:
                add("grid_definition_error", f"{lower}/{upper}/{step}", str(exc))
        source = f"source_{axis}_m"
        if has(lower, upper, source) and values[lower] < values[upper] \
                and not values[lower] <= values[source] <= values[upper]:
            add("source_outside_domain", source, "源点必须位于输出域内。")
    if all(name in preview for name in ("estimated_grid_nx", "estimated_grid_ny")):
        preview["estimated_grid_points"] = (
            preview["estimated_grid_nx"] * preview["estimated_grid_ny"]
        )

    if has("eval_heights_m"):
        heights = values["eval_heights_m"]
        if len(set(heights)) != len(heights):
            add("range_error", "eval_heights_m", "评价高度不得重复。")
        else:
            preview["evaluation_height_count"] = len(heights)
    if has("fixed_receptors"):
        receptors = values["fixed_receptors"]
        if len({item.receptor_id for item in receptors}) != len(receptors):
            add("receptor_definition_error", "fixed_receptors", "受体ID不得重复。")
        else:
            values["fixed_receptors"] = tuple(
                sorted(receptors, key=lambda item: item.receptor_id)
            )
            preview["fixed_receptor_count"] = len(receptors)

    components_ok = False
    if has("components"):
        preview["component_count"] = len(values["components"])
        component_errors = _component_errors(values["components"])
        errors.extend(component_errors)
        components_ok = not component_errors
        values["components"] = tuple(
            sorted(values["components"], key=lambda item: item.component_id)
        )

    if all(name in preview for name in (
        "estimated_output_time_count", "evaluation_height_count"
    )):
        preview["estimated_output_frames"] = (
            preview["estimated_output_time_count"] * preview["evaluation_height_count"]
        )

    recomputed = None
    if components_ok and has("ambient_temperature_k", "ambient_pressure_pa"):
        try:
            recomputed = _compute_regime(
                values["components"],
                values["ambient_temperature_k"],
                values["ambient_pressure_pa"],
            )
        except ValidationError as exc:
            errors.extend(contract_error(
                issue.code, issue.field, issue.message, issue.suggested_action
            ) for issue in issues_from_validation(exc))
    if recomputed is not None:
        if recomputed.density_ratio > 1.0:
            add(
                "model_not_applicable",
                "regime_assessment.density_ratio",
                "统一参考状态密度比大于1，本模型不适用。",
                "核对真实组分与参考状态；仅在满足其边界时考虑DEGADIS重气分支。",
            )
        elif recomputed.density_ratio < 1.0:
            warnings.append(_warning(
                LIGHT_WARNING,
                "regime_assessment.density_ratio",
                "源气在统一参考状态下轻于干空气，但本模型不计算轻气或热浮升。",
                "仅在接受忽略浮升的项目简化后确认，或改用具备相应物理过程的模型。",
            ))
        if has("regime_assessment"):
            supplied = values["regime_assessment"]
            for field in RegimeAssessment.model_fields:
                actual = getattr(supplied, field)
                expected = getattr(recomputed, field)
                if field in {"reference_temperature_K", "reference_pressure_pa"}:
                    matches = actual == expected
                elif type(expected) is float:
                    matches = abs(actual - expected) <= (
                        REGIME_ATOL + REGIME_RTOL * abs(expected)
                    )
                else:
                    matches = actual == expected
                if not matches:
                    add(
                        "regime_assessment_error",
                        f"regime_assessment.{field}",
                        "快照派生值与当前组分及统一参考状态的防御性重算不一致。",
                    )

    if has("source_data_versions"):
        versions = values["source_data_versions"]
        keys = [(item.source_type, item.record_id) for item in versions]
        if len(keys) != len(set(keys)):
            add("traceability_error", "source_data_versions",
                "来源类型与记录ID组合必须唯一。")
        for source_type in ("coordinate_system", "gas_mixture"):
            matching = [item for item in versions if item.source_type == source_type]
            if len(matching) != 1:
                add("traceability_error", "source_data_versions",
                    f"{source_type}必须且只能有一条来源记录。")
            elif source_type == "coordinate_system" and has("coordinate_system"):
                if matching[0].record_id != values["coordinate_system"].coordinate_system_id:
                    add("traceability_error", "source_data_versions.coordinate_system",
                        "坐标系来源ID与实际坐标系不一致。")
            elif source_type == "gas_mixture" and has(
                "gas_mixture_id", "gas_mixture_version"
            ):
                if matching[0].record_id != values["gas_mixture_id"] \
                        or matching[0].version != values["gas_mixture_version"]:
                    add("traceability_error", "source_data_versions.gas_mixture",
                        "气质来源ID或版本与实际气质不一致。")
        values["source_data_versions"] = tuple(sorted(
            versions, key=lambda item: (item.source_type, item.record_id, item.version)
        ))

    triggered = {warning.code for warning in warnings if warning.requires_confirmation}
    if has("confirmed_warning_codes"):
        codes = values["confirmed_warning_codes"]
        if len(codes) != len(set(codes)) or not set(codes) <= triggered:
            add("warning_confirmation_error", "confirmed_warning_codes",
                "确认码重复、未知、未触发或不需要确认。")
        values["confirmed_warning_codes"] = tuple(sorted(codes))
    else:
        codes = ()
    for code in sorted(triggered - set(codes)):
        add(
            "warning_confirmation_required",
            "confirmed_warning_codes",
            f"必须先确认警告：{code}",
            "核对并明确接受警告后，将该代码加入确认记录。",
        )
    return values, errors, warnings, DerivedPreview(**preview)


def validate_input(data: Any) -> ValidationReport:
    """Aggregate independent errors and every preview that remains safe to compute."""
    values, errors, warnings, preview = _analyse_input(plain(data))
    issues = issues_from_validation(
        ValidationError.from_exception_data("GaussianTransientPlumeInputSnapshot", errors)
    ) if errors else ()
    triggered = {warning.code for warning in warnings if warning.requires_confirmation}
    codes = tuple(sorted(
        set(values.get("confirmed_warning_codes", ())) & triggered
    ))
    return ValidationReport(
        errors=issues,
        warnings=tuple(warnings),
        confirmed_warning_codes=codes,
        derived_preview=preview,
    )


def near_source_warning_for_point(snapshot: GaussianTransientPlumeInputSnapshot,
                                  global_x_m: Any, global_y_m: Any) \
        -> ValidationIssue | None:
    """Return V0.3's additive point warning without computing concentration."""
    checked = GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    x = TypeAdapter(Number).validate_python(global_x_m, strict=True)
    y = TypeAdapter(Number).validate_python(global_y_m, strict=True)
    speed = math.hypot(checked.wind_x_m_s, checked.wind_y_m_s)
    x_downwind = (
        checked.wind_x_m_s * (x - checked.source_x_m)
        + checked.wind_y_m_s * (y - checked.source_y_m)
    ) / speed
    if 0.0 < x_downwind < NEAR_SOURCE_DISTANCE_M:
        return _warning(
            NEAR_SOURCE_WARNING,
            "point.x_downwind_m",
            "该点位于0 < x′ < 100 m近源适用性警告区。",
            "保留点级警告与原值；不得据此修改输入或把警告区扩大。",
        )
    return None


def load_snapshot_json(path: str | Path) -> GaussianTransientPlumeInputSnapshot:
    return GaussianTransientPlumeInputSnapshot.from_json_file(path)


def write_snapshot_json(snapshot: GaussianTransientPlumeInputSnapshot,
                        path: str | Path) -> Path:
    checked = GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    return checked.write_json(path)


__all__ = [
    "CoordinateSystem", "DerivedPreview", "FixedReceptor", "GasComponent",
    "GaussianTransientPlumeInputSnapshot", "RegimeAssessment", "SourceDataVersion",
    "ValidationIssue", "ValidationReport", "derive_output_times",
    "derive_regime_assessment", "load_snapshot_json", "near_source_warning_for_point",
    "validate_input", "write_snapshot_json",
]
