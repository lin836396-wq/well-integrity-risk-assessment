"""Module-2 projection only. All final model validation remains in Module 3."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
import math
from typing import get_type_hints
from uuid import uuid4

from pydantic import ValidationError

from common.issues import ContractIssue
from contracts.gaussian_transient_plume_input import (
    GaussianTransientPlumeInputSnapshot, INPUT_SCHEMA_VERSION, MODEL_VERSION,
    derive_regime_assessment, validate_input,
)
from contracts.gaussian_transient_plume_validation import issues_from_validation
from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput, GasComponentInput
from modules.module3_dispersion.degadis.properties import preprocess_single_phase
from modules.module3_dispersion.router import (
    DegadisDiagnosticRunOptions, TransientPlumeRunOptions,
)
from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import ResourceBudget
from .scenario import Module2Scenario, STEADY, TRANSIENT, DEGADIS, plain


def issue(code, field, message, *, warning=False, confirmation=False):
    return ContractIssue(code, field, message, "核对场景、来源或对应冻结合同；不得回退模型。",
                         "warning" if warning else "error", confirmation)


def _convert(item):
    return ContractIssue(item.code, item.field, item.message, item.suggested_action,
                         item.severity, item.requires_confirmation)


@dataclass(frozen=True)
class ModelPreview:
    values: dict

    def as_dict(self):
        return dict(self.values)


def _report(errors=(), warnings=(), confirmed=(), preview=None):
    from .service import ValidationReport
    pending = any(w.requires_confirmation and w.code not in confirmed for w in warnings)
    return ValidationReport(not errors, not errors and not pending, tuple(errors), tuple(warnings),
                            tuple(confirmed), ModelPreview(preview or {}))


def metadata_errors(scenario):
    errors = []
    for name in ("scenario_id", "scenario_name"):
        value = getattr(scenario, name)
        if type(value) is not str or not value.strip():
            errors.append(issue("input_error", name, "场景标识与名称必须为非空文本。"))
    if scenario.scenario_description is not None and type(scenario.scenario_description) is not str:
        errors.append(issue("input_error", "scenario_description", "说明必须为文本或null。"))
    return errors


def project_wind(scenario, payload):
    """Preserve wind-rose evidence in the scenario; project only native fields."""
    data = dict(payload)
    if scenario.wind_input_mode == "manual":
        return data, ()
    errors = []
    coordinate = data.get("coordinate_system")
    east = {"正东方向", "正东", "东", "east", "East", "E"}
    north = {"正北方向", "正北", "北", "north", "North", "N"}
    if not isinstance(coordinate, Mapping) or coordinate.get("x_axis_direction") not in east \
            or coordinate.get("y_axis_direction") not in north:
        errors.append(issue("input_error", "coordinate_system/wind_rose_coordinate_mapping",
                            "风玫瑰自动换算要求坐标轴明确为X东/Y北；自由文本模糊描述不推断。"))
    rose = plain(scenario.wind_rose)
    if not isinstance(rose, dict):
        return data, (*errors, issue("input_error", "wind_rose", "请选择完整风玫瑰记录。"))
    for key in ("wind_rose_dataset_id", "wind_rose_dataset_version", "direction_sector_id",
                "direction_label", "speed_bin_id"):
        if type(rose.get(key)) is not str or not rose[key].strip():
            errors.append(issue("input_error", f"wind_rose.{key}", "缺少风玫瑰来源字段。"))
    numeric = ("wind_from_deg", "speed_min_m_s", "speed_max_m_s", "representative_speed_m_s",
               "occurrence_probability")
    good = True
    for key in numeric:
        v = rose.get(key)
        if type(v) not in (int, float) or not math.isfinite(v):
            good = False
            errors.append(issue("input_error", f"wind_rose.{key}", "必须提供有限数值。"))
    method = rose.get("representative_speed_method")
    if method not in ("measured_mean", "bin_midpoint", "user_specified"):
        errors.append(issue("input_error", "wind_rose.representative_speed_method", "必须明确代表风速方法。"))
    if method == "user_specified":
        for key in ("operator", "updated_at"):
            if type(rose.get(key)) is not str or not rose[key].strip():
                errors.append(issue("input_error", f"wind_rose.{key}", "用户指定值必须留痕操作者及时间。"))
        if type(rose.get("updated_at")) is str:
            try:
                if datetime.fromisoformat(rose["updated_at"]).utcoffset() is None:
                    raise ValueError("时区缺失")
            except ValueError:
                errors.append(issue("input_error", "wind_rose.updated_at", "需要含时区的ISO时间。"))
    if method == "measured_mean" and not rose.get("measurement_basis"):
        errors.append(issue("input_error", "wind_rose.measurement_basis", "实测均值需保存统计依据。"))
    if good:
        lo, hi, speed = (rose[k] for k in ("speed_min_m_s", "speed_max_m_s", "representative_speed_m_s"))
        if not (0 <= lo < hi and lo <= speed <= hi and 0 <= rose["wind_from_deg"] < 360
                and 0 <= rose["occurrence_probability"] <= 1):
            errors.append(issue("range_error", "wind_rose", "风速区间、方向角或频率超出范围。"))
        if method == "bin_midpoint" and speed != lo/2 + hi/2:
            errors.append(issue("input_error", "wind_rose.representative_speed_m_s", "区间中值必须与明确提供的代表风速一致。"))
    if rose.get("stability_class") not in tuple("ABCDEF"):
        errors.append(issue("enum_error", "wind_rose.stability_class", "必须选择一个稳定度A～F。"))
    elif data.get("stability_class") is not None and data["stability_class"] != rose["stability_class"]:
        errors.append(issue("input_error", "stability_class", "场景与所选风玫瑰记录稳定度不一致。"))
    if not errors:
        angle = math.radians(rose["wind_from_deg"])
        # Exact cardinal directions avoid manufactured residual components.
        cardinal = {0: (0.0, -speed), 90: (-speed, 0.0), 180: (0.0, speed), 270: (speed, 0.0)}
        ux, uy = cardinal.get(rose["wind_from_deg"], (-speed * math.sin(angle), -speed * math.cos(angle)))
        data.update(wind_x_m_s=ux, wind_y_m_s=uy, stability_class=rose["stability_class"])
    return data, tuple(errors)


def _degadis_input(raw):
    """Type gate before the legacy dataclass parser; no property rules duplicated."""
    errors = []
    values = dict(raw)
    hints = get_type_hints(DiagnosticProjectInput)
    for name, value in values.items():
        annotation = hints[name]
        if annotation is bool:
            valid = type(value) is bool
        elif annotation is float:
            valid = type(value) in (int, float) and math.isfinite(value)
        elif annotation is str:
            valid = type(value) is str and bool(value.strip())
        else:
            continue
        if not valid:
            errors.append(issue("input_error", name, "必须匹配诊断对象的原生类型且数值有限。"))
    components = values.get("components")
    if type(components) not in (list, tuple) or not components:
        errors.append(issue("input_error", "components", "需要诊断组分数组。"))
    else:
        parsed = []
        for index, item in enumerate(components):
            if type(item) is not dict or set(item) != {"component_id", "mole_fraction"} \
                    or type(item["component_id"]) is not str or not item["component_id"].strip() \
                    or type(item["mole_fraction"]) not in (int, float) or not math.isfinite(item["mole_fraction"]):
                errors.append(issue("input_error", f"components.{index}", "诊断组分只接收ID与有限摩尔分数。"))
            else:
                parsed.append(GasComponentInput(**item))
        values["components"] = tuple(parsed)
    if errors:
        return None, errors
    try:
        return DiagnosticProjectInput(**values), []
    except (TypeError, ValueError) as exc:
        return None, [issue("input_error", "model_parameters", str(exc))]


def prepare_model_input(scenario, *, snapshot_id=None, validated_at=None):
    """Return a typed model input (or None) together with all safe diagnostics."""
    from .service import build_snapshot, Module2ValidationError
    try:
        if type(scenario) is not Module2Scenario:
            raise ValueError("必须提供Module2Scenario")
        scenario = Module2Scenario.model_validate(scenario.model_dump(mode="python"))
    except (ValueError, TypeError) as exc:
        return None, _report([issue("input_error", "scenario", str(exc))])
    if scenario.calculation_mode == STEADY:
        try:
            return build_snapshot(scenario, snapshot_id=snapshot_id, validated_at=validated_at)
        except Module2ValidationError as exc:
            return None, exc.report
    errors = metadata_errors(scenario)
    raw, wind_errors = project_wind(scenario, plain(scenario.model_parameters.values))
    errors.extend(wind_errors)
    if scenario.calculation_mode == TRANSIENT:
        # Backward-compatible UI adapter: every transient implementation
        # currently supported by this application is a point source.  Older
        # saved scenes predate the explicit literal field, so omission can be
        # completed without inventing engineering data.  An explicit invalid
        # value is never overwritten and remains a validation error.
        raw.setdefault("source_geometry", "point")
        raw.update(snapshot_id=snapshot_id or f"SNAP-{uuid4().hex.upper()}",
                   scenario_id=scenario.scenario_id, scenario_version=scenario.scenario_version,
                   validated_at=(validated_at or datetime.now().astimezone()).isoformat(),
                   input_schema_version=INPUT_SCHEMA_VERSION, model_version=MODEL_VERSION)
        if "regime_assessment" not in raw:
            try:
                raw["regime_assessment"] = derive_regime_assessment(raw.get("components"),
                    raw.get("ambient_temperature_k"), raw.get("ambient_pressure_pa")).model_dump()
            except ValidationError as exc:
                errors.extend(_convert(item) for item in issues_from_validation(exc))
        check = validate_input(raw)
        errors.extend(_convert(item) for item in check.errors)
        report = _report(errors, tuple(_convert(item) for item in check.warnings),
                         check.confirmed_warning_codes, check.derived_preview.model_dump())
        if not report.can_snapshot:
            return None, report
        return GaussianTransientPlumeInputSnapshot.model_validate(raw), report
    wx, wy = raw.get("wind_x_m_s"), raw.get("wind_y_m_s")
    if type(wx) in (int, float) and type(wy) in (int, float) and math.isfinite(wx) and math.isfinite(wy):
        raw["wind_speed_at_reference_height_m_s"] = math.hypot(wx, wy)
    # Historical registered diagnostics are immutable reference fixtures.  The
    # ordinary-scene trace identity is additive only for project calculations,
    # so do not rewrite the byte-exact diagnostic input contract.
    if raw.get("diagnostic_only") is not True:
        raw.setdefault("source_scenario_id", str(scenario.scenario_id))
        raw.setdefault("source_scenario_version", int(scenario.scenario_version))
    project, input_errors = _degadis_input(raw)
    errors.extend(input_errors)
    if project is None:
        return None, _report(errors)
    checked = preprocess_single_phase(project)
    errors.extend(issue(item.code, item.field, item.message) for item in checked.errors)
    warnings = tuple(issue(item.code, item.field, item.message, warning=True) for item in checked.warnings)
    preview = checked.properties.to_dict() if checked.properties else {}
    preview["applicability_status"] = checked.status
    report = _report(errors, warnings, preview=preview)
    return (project if checked.eligible_for_degadis and report.can_snapshot else None), report


def build_model_input(scenario, **kwargs):
    from .service import Module2ValidationError
    model_input, report = prepare_model_input(scenario, **kwargs)
    if model_input is None or not report.can_snapshot:
        raise Module2ValidationError(report)
    return model_input, report


def build_execution_options(calculation_mode, configuration=None):
    """Construct only the existing route option types, never snapshot fields."""
    if calculation_mode == STEADY:
        if configuration is not None:
            raise ValueError("稳态路由不接受execution_options")
        return None
    expected = {TRANSIENT: TransientPlumeRunOptions, DEGADIS: DegadisDiagnosticRunOptions}.get(calculation_mode)
    if expected is None:
        raise ValueError("未知calculation_mode")
    if calculation_mode == DEGADIS and configuration is None:
        configuration = {}
    if type(configuration) is expected:
        raw = {item.name: getattr(configuration, item.name) for item in fields(expected)}
    elif type(configuration) is dict:
        raw = dict(configuration)
    else:
        raise TypeError(f"必须明确提供{expected.__name__}或配置字典")
    if calculation_mode == TRANSIENT:
        raw["resource_budget"] = ResourceBudget.model_validate(raw.get("resource_budget"))
    if calculation_mode == DEGADIS:
        from modules.module3_dispersion.degadis.executable_locator import diagnostic_resource_paths
        for key, value in diagnostic_resource_paths().items():
            if not raw.get(key):
                raw[key] = value
        raw.setdefault("native_input_path", "")
    return expected(**raw)
