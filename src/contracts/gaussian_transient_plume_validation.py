"""Strict immutable validation structures for the 03C V0.3 input prototype."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator
from pydantic_core import PydanticCustomError


REQUIRES_CONFIRMATION_CODES = frozenset({
    "longitudinal_dispersion_not_modeled",
    "low_wind_warning",
    "light_gas_buoyancy_not_modeled",
})
KNOWN_WARNING_CODES = REQUIRES_CONFIRMATION_CODES | frozenset({
    "near_source_warning", "physical_limit_warning",
})


def contract_error(code: str, field: str, message: str,
                   action: str = "按03C V0.3核对该字段的类型、单位和允许范围。") -> dict:
    return {"type": PydanticCustomError(code, "{message}", {
        "message": message, "field": field, "suggested_action": action,
    }), "loc": tuple(field.split(".")), "input": None}


def fail(code: str, field: str, message: str,
         action: str = "按03C V0.3核对该字段的类型、单位和允许范围。") -> None:
    raise ValidationError.from_exception_data(
        "GaussianTransientPlumeContract", [contract_error(code, field, message, action)]
    )


def native_number(value: Any) -> float:
    if type(value) not in (int, float):
        raise ValueError("必须是Python原生有限实数；拒绝布尔、字符串和数值容器")
    try:
        result = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError("数值不能表示为有限双精度数") from exc
    if not math.isfinite(result):
        raise ValueError("数值必须有限")
    return result


def native_integer(value: Any) -> int:
    if type(value) is not int:
        raise ValueError("必须是Python原生整数；拒绝布尔、浮点数和字符串")
    return value


def native_boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise ValueError("必须是Python原生布尔值")
    return value


def native_string(value: Any) -> str:
    if type(value) is not str or not value.strip():
        raise ValueError("必须是非空字符串")
    return value


def immutable_array(value: Any) -> tuple:
    if type(value) not in (list, tuple):
        raise ValueError("必须是数组；拒绝字符串、集合、生成器和null")
    return tuple(value)


Number = Annotated[float, BeforeValidator(native_number)]
PositiveNumber = Annotated[Number, Field(gt=0)]
NonNegativeNumber = Annotated[Number, Field(ge=0)]
Integer = Annotated[int, BeforeValidator(native_integer)]
PositiveInteger = Annotated[Integer, Field(gt=0)]
NonNegativeInteger = Annotated[Integer, Field(ge=0)]
StrictBoolean = Annotated[bool, BeforeValidator(native_boolean)]
Text = Annotated[str, BeforeValidator(native_string)]
Codes = Annotated[tuple[Text, ...], BeforeValidator(immutable_array)]


def plain(value: Any) -> Any:
    if isinstance(value, StrictInputModel):
        return {key: plain(item) for key, item in value.__dict__.items()
                if not (key in value.OMIT_WHEN_NONE and item is None)}
    if type(value) in (list, tuple):
        return [plain(item) for item in value]
    if type(value) is dict:
        return {key: plain(item) for key, item in value.items()}
    return value


def _json_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON重复键：{key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"JSON非有限常量：{value}")


class StrictInputModel(BaseModel):
    """Frozen contract base that closes ordinary construction and copy bypasses."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, allow_inf_nan=False,
        revalidate_instances="always",
    )
    OMIT_WHEN_NONE: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def strict_object(cls, value: Any) -> Any:
        if isinstance(value, cls):
            value = plain(value)
        if type(value) is not dict:
            raise ValueError("对象必须为dict/JSON object或对应合同实例")
        return value

    @classmethod
    def model_validate(cls, obj: Any, **kwargs: Any):
        if kwargs.get("strict") is False or kwargs.get("extra", "forbid") not in (None, "forbid"):
            fail("input_error", cls.__name__, "不允许关闭严格类型或extra校验")
        if kwargs.get("from_attributes"):
            fail("input_error", cls.__name__, "不接受任意属性对象作为合同")
        kwargs.update(strict=True, extra="forbid", from_attributes=False)
        return super().model_validate(plain(obj), **kwargs)

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any):
        try:
            if type(json_data) in (bytes, bytearray):
                json_data = bytes(json_data).decode("utf-8", errors="strict")
            if type(json_data) is not str:
                raise ValueError("JSON必须为UTF-8字符串或字节")
            obj = json.loads(json_data, object_pairs_hook=_json_object, parse_constant=_reject_constant)
        except (ValueError, UnicodeError) as exc:
            fail("input_error", "json", str(exc))
        return cls.model_validate(obj, **kwargs)

    @classmethod
    def model_validate_strings(cls, obj: Any, **kwargs: Any):
        return cls.model_validate(obj, **kwargs)

    @classmethod
    def model_construct(cls, _fields_set=None, **values: Any):
        return cls.model_validate(values)

    @classmethod
    def construct(cls, _fields_set=None, **values: Any):
        return cls.model_validate(values)

    @classmethod
    def from_dict(cls, obj: dict):
        return cls.model_validate(obj)

    def model_copy(self, *, update: dict | None = None, deep: bool = False):
        data = plain(self)
        if update is not None:
            if type(update) is not dict:
                fail("input_error", "update", "复制更新必须是dict")
            data.update(update)
        return type(self).model_validate(data)

    def copy(self, *, include=None, exclude=None, update=None, deep=False):
        if include is not None or exclude is not None:
            fail("input_error", "copy", "合同复制不得过滤必填字段；请使用model_copy")
        return self.model_copy(update=update, deep=deep)

    def __copy__(self):
        return self.model_copy()

    def __deepcopy__(self, memo=None):
        return self.model_copy(deep=True)

    def to_json(self, *, indent: int = 2) -> str:
        checked = type(self).model_validate(self)
        return json.dumps(plain(checked), ensure_ascii=False, allow_nan=False,
                          indent=indent, sort_keys=True) + "\n"

    @classmethod
    def from_json_file(cls, path: str | Path):
        try:
            return cls.model_validate_json(Path(path).read_bytes())
        except OSError as exc:
            fail("input_error", "json_file", str(exc))

    def write_json(self, path: str | Path) -> Path:
        text = self.to_json()
        target = Path(path)
        with target.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return target


class ValidationIssue(StrictInputModel):
    code: Text
    field: Text
    message: Text
    severity: Literal["error", "warning"]
    suggested_action: Text

    @model_validator(mode="after")
    def fixed_warning_severity(self):
        if self.code in KNOWN_WARNING_CODES and self.severity != "warning":
            fail("input_error", "severity", f"{self.code}的固定严重度必须为warning")
        return self

    @property
    def requires_confirmation(self) -> bool:
        return self.severity == "warning" and self.code in REQUIRES_CONFIRMATION_CODES


class DerivedPreview(StrictInputModel):
    estimated_grid_nx: PositiveInteger | None = None
    estimated_grid_ny: PositiveInteger | None = None
    estimated_grid_points: PositiveInteger | None = None
    evaluation_height_count: PositiveInteger | None = None
    fixed_receptor_count: NonNegativeInteger | None = None
    estimated_output_time_count: PositiveInteger | None = None
    estimated_streaming_working_set_bytes: NonNegativeInteger | None = None
    estimated_output_bytes: NonNegativeInteger | None = None
    resource_policy_version: Text | None = None
    resource_budget_status: Literal["not_configured", "pass", "block"] = "not_configured"
    component_count: PositiveInteger | None = None
    unit_count: PositiveInteger | None = None
    selected_matrix_variable_count: PositiveInteger | None = None
    estimated_output_frames: PositiveInteger | None = None
    estimated_matrix_count: NonNegativeInteger | None = None
    estimated_long_table_records: NonNegativeInteger | None = None
    estimated_full_storage_memory_bytes: NonNegativeInteger | None = None
    estimated_receptor_records: NonNegativeInteger | None = None
    estimated_coordinate_matrix_count: PositiveInteger | None = None

    @model_validator(mode="after")
    def consistent_preview(self):
        if self.resource_policy_version is None and self.resource_budget_status != "not_configured":
            fail("resource_precheck_error", "resource_budget_status",
                 "未批准资源策略时必须为not_configured")
        if all(v is not None for v in (
            self.estimated_grid_nx, self.estimated_grid_ny, self.estimated_grid_points
        )) and self.estimated_grid_points != self.estimated_grid_nx * self.estimated_grid_ny:
            fail("resource_precheck_error", "estimated_grid_points", "总点数必须等于Nx×Ny")
        if all(v is not None for v in (
            self.estimated_output_time_count, self.evaluation_height_count,
            self.estimated_output_frames,
        )) and self.estimated_output_frames != (
            self.estimated_output_time_count * self.evaluation_height_count
        ):
            fail("resource_precheck_error", "estimated_output_frames", "输出帧数必须等于Nt×Nz")
        return self


class ValidationReport(StrictInputModel):
    errors: Annotated[tuple[ValidationIssue, ...], BeforeValidator(immutable_array)]
    warnings: Annotated[tuple[ValidationIssue, ...], BeforeValidator(immutable_array)]
    confirmed_warning_codes: Codes
    derived_preview: DerivedPreview

    @model_validator(mode="after")
    def consistent_report(self):
        if any(issue.severity != "error" for issue in self.errors):
            fail("input_error", "errors", "errors中的问题必须为error")
        if any(issue.severity != "warning" for issue in self.warnings):
            fail("input_error", "warnings", "warnings中的问题必须为warning")
        codes = self.confirmed_warning_codes
        if len(codes) != len(set(codes)):
            fail("warning_confirmation_error", "confirmed_warning_codes", "确认码不得重复")
        triggered = {warning.code for warning in self.warnings if warning.requires_confirmation}
        if not set(codes) <= triggered:
            fail("warning_confirmation_error", "confirmed_warning_codes", "只能确认已触发且需要确认的警告")
        if triggered - set(codes) and not any(
            error.code == "warning_confirmation_required" for error in self.errors
        ):
            fail("warning_confirmation_required", "confirmed_warning_codes",
                 "未确认警告必须在errors中形成阻断记录")
        object.__setattr__(self, "confirmed_warning_codes", tuple(sorted(codes)))
        return self


def issues_from_validation(error: ValidationError) -> tuple[ValidationIssue, ...]:
    issues: list[ValidationIssue] = []
    for item in error.errors(include_url=False):
        context = item.get("ctx") or {}
        field = context.get("field") or ".".join(map(str, item["loc"])) or "input"
        issues.append(ValidationIssue(
            code=item["type"] if "suggested_action" in context else "input_error",
            field=field,
            message=context.get("message", item["msg"]),
            severity="error",
            suggested_action=context.get(
                "suggested_action", "按03C V0.3核对字段类型、单位与范围。"
            ),
        ))
    return tuple(issues)
