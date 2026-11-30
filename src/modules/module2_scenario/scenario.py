from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import fields
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, ClassVar, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from contracts.m3_input import ScenarioInput
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput

STEADY = "gaussian_briggs_v1.1"
TRANSIENT = "gaussian_transient_plume_v0.1"
DEGADIS = "degadis_diagnostic_v0.1.2"
GENERATED = frozenset({"snapshot_id", "input_schema_version", "model_version", "validated_at",
                       "scenario_id", "scenario_version"})
STEADY_FIELDS = frozenset(ScenarioInput.model_fields) - GENERATED


def plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="python")
    if isinstance(value, Mapping):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(item) for item in value]
    return value


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        if any(type(key) is not str for key in value):
            raise ValueError("场景字段名必须为字符串")
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(item) for item in value)
    if value is None or type(value) in (str, bool, int, float):
        return value
    if isinstance(value, BaseModel):
        return _freeze(value.model_dump(mode="python"))
    raise ValueError("场景草稿值必须是JSON类型")


class ModelParameters(BaseModel):
    """Immutable raw drafts; final semantics belong to the frozen contracts."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    allowed_fields: ClassVar[frozenset[str]] = frozenset()
    values: Any = Field(default_factory=dict)

    @field_validator("values")
    @classmethod
    def check_values(cls, value):
        if not isinstance(value, Mapping):
            raise ValueError("模型参数必须是对象")
        unknown = set(value) - cls.allowed_fields
        if unknown:
            raise ValueError(f"模型不接受字段：{sorted(unknown)}")
        return _freeze(value)

    @field_serializer("values")
    def serialize_values(self, value):
        return plain(value)


class SteadyParameters(ModelParameters):
    allowed_fields = STEADY_FIELDS


class TransientParameters(ModelParameters):
    allowed_fields = frozenset(GaussianTransientPlumeInputSnapshot.model_fields) - GENERATED


class DegadisParameters(ModelParameters):
    allowed_fields = frozenset(item.name for item in fields(DiagnosticProjectInput))


PARAMETER_TYPES = {STEADY: SteadyParameters, TRANSIENT: TransientParameters, DEGADIS: DegadisParameters}


def _now() -> datetime:
    return datetime.now().astimezone()


class Module2Scenario(BaseModel):
    """Versioned draft: one metadata set and one model-specific parameter set.

    Legacy flat steady inputs remain readable, but JSON saves the canonical
    nested shape. Invalid/missing values may be retained until final validation.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    scenario_id: Any = Field(default_factory=lambda: f"SCN-{uuid4().hex.upper()}")
    scenario_name: Any = None
    scenario_description: Any = None
    scenario_version: int = Field(default=1, strict=True, gt=0)
    calculation_mode: Literal[STEADY, TRANSIENT, DEGADIS] = STEADY
    model_parameters: Any = Field(default_factory=SteadyParameters)
    wind_input_mode: Literal["manual", "wind_rose"] = "manual"
    wind_rose: Any = None
    upstream_records: Any = ()

    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    @model_validator(mode="before")
    @classmethod
    def canonical_input(cls, value):
        if isinstance(value, cls):
            value = value.model_dump(mode="python")
        if type(value) is not dict:
            raise ValueError("场景必须为完整对象")
        data = dict(value)
        mode = data.get("calculation_mode", STEADY)
        if type(mode) is not str or mode not in PARAMETER_TYPES:
            raise ValueError("未知calculation_mode；禁止回退")
        legacy = set(data) & STEADY_FIELDS
        if legacy:
            if mode != STEADY or "model_parameters" in data:
                raise ValueError("平铺稳态字段不能与模型参数混用")
            data["model_parameters"] = {"values": {key: data.pop(key) for key in legacy}}
        raw = data.get("model_parameters", {"values": {}})
        expected = PARAMETER_TYPES[mode]
        if isinstance(raw, ModelParameters):
            if type(raw) is not expected:
                raise ValueError("场景模式与模型参数类型不匹配")
            raw = raw.model_dump()
        data["model_parameters"] = expected.model_validate(raw)
        return data

    @field_validator("wind_rose", "upstream_records")
    @classmethod
    def immutable_metadata(cls, value):
        return _freeze(value)

    @field_serializer("wind_rose", "upstream_records")
    def serialize_metadata(self, value):
        return plain(value)

    def __getattr__(self, name):
        if name in STEADY_FIELDS and self.calculation_mode == STEADY:
            return self.snapshot_input_payload().get(name)
        return super().__getattr__(name)

    def snapshot_input_payload(self) -> dict[str, Any]:
        """Return only fields owned by the executable ScenarioInput contract."""

        if self.calculation_mode != STEADY:
            raise ValueError("旧稳态投影入口不接受其他模型")
        defaults = {"ambient_temperature_k": 298.15, "ambient_pressure_pa": 101325.0,
                    "confirmed_warning_codes": []}
        raw = {key: defaults.get(key) for key in STEADY_FIELDS}
        raw.update(plain(self.model_parameters.values))
        raw.update(scenario_id=self.scenario_id, scenario_version=self.scenario_version)
        return raw

    def revise(self, *, parameter_updates=None, **updates):
        """No in-place edits or automatic upstream refresh; preserve old versions."""
        locked = {"scenario_id", "scenario_version", "created_at", "updated_at"} & set(updates)
        if locked:
            raise ValueError(f"更新不能覆盖身份/版本审计字段：{sorted(locked)}")
        data = self.model_dump(mode="python")
        if parameter_updates is not None:
            if "model_parameters" in updates:
                raise ValueError("参数整体替换与局部更新不能同时提供")
            merged = plain(self.model_parameters.values)
            merged.update(parameter_updates)
            updates["model_parameters"] = {"values": merged}
        data.update(updates)
        candidate = type(self).model_validate(data)
        influence = ("calculation_mode", "model_parameters", "wind_input_mode", "wind_rose", "upstream_records")
        before, after = self.model_dump(), candidate.model_dump()
        changed = any(before[key] != after[key] for key in influence)
        after["scenario_version"] = self.scenario_version + int(changed)
        after["updated_at"] = _now()
        return type(self).model_validate(after)

    def model_copy(self, *, update=None, deep=False):
        if not update:
            return type(self).model_validate(self.model_dump(mode="python"))
        updates = dict(update)
        legacy = {key: updates.pop(key) for key in list(updates) if key in STEADY_FIELDS}
        return self.revise(parameter_updates=legacy or None, **updates)

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=False,
            allow_nan=False,
            indent=indent,
        ) + "\n"

    @classmethod
    def from_json(cls, text: str) -> "Module2Scenario":
        return cls.model_validate_json(text)


def load_scenario_json(path: str | Path) -> Module2Scenario:
    return Module2Scenario.from_json(Path(path).read_text(encoding="utf-8"))


def write_scenario_json(scenario: Module2Scenario, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(scenario.to_json(), encoding="utf-8", newline="\n")
    return target
