from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from common.grid import deterministic_grid_axis
from common.issues import SnapshotContractError, issues_from_pydantic


INPUT_SCHEMA_VERSION = "m3_input_v1.0"
MAX_GRID_POINTS = 2_000_000
MOLE_FRACTION_TOLERANCE = 1.0e-6
LOW_WIND_THRESHOLD_M_S = 0.5

NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
StabilityClass = Literal["A", "B", "C", "D", "E", "F"]
SurfaceCategory = Literal["open_country", "urban"]


def _error(code: str, message: str, field: str) -> PydanticCustomError:
    return PydanticCustomError(code, "{message}", {"message": message, "field": field})


def _require_json_number(value: Any, field: str) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _error("input_error", "Value must be a JSON number.", field)
    return value


class ContractModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


class CoordinateSystem(ContractModel):
    coordinate_system_id: NonEmptyString
    coordinate_system_name: NonEmptyString
    origin_description: NonEmptyString
    x_axis_direction: NonEmptyString
    y_axis_direction: NonEmptyString
    length_unit: Literal["m"]
    epsg_code: NonEmptyString | None


class GasComponent(ContractModel):
    component_id: NonEmptyString
    component_name: NonEmptyString
    mole_fraction: float
    molar_mass_kg_mol: float

    @field_validator("mole_fraction", "molar_mass_kg_mol", mode="before")
    @classmethod
    def require_number(cls, value: Any, info: Any) -> Any:
        return _require_json_number(value, f"components[].{info.field_name}")

    @model_validator(mode="after")
    def validate_component(self) -> "GasComponent":
        if not math.isfinite(self.mole_fraction) or not math.isfinite(self.molar_mass_kg_mol):
            raise _error("input_error", "Component numeric values must be finite.", "components")
        if not 0.0 <= self.mole_fraction <= 1.0:
            raise _error("composition_error", "Mole fraction must be between zero and one.", "components[].mole_fraction")
        if self.molar_mass_kg_mol <= 0.0:
            raise _error("composition_error", "Molar mass must be greater than zero kg/mol.", "components[].molar_mass_kg_mol")
        return self


class SourceDataVersion(ContractModel):
    source_type: NonEmptyString
    record_id: NonEmptyString
    version: NonEmptyString


class CalculationFields(ContractModel):
    coordinate_system: CoordinateSystem
    gas_mixture_id: NonEmptyString
    gas_mixture_version: NonEmptyString
    source_x_m: float
    source_y_m: float
    release_rate_kg_s: float
    source_height_m: float
    wind_x_m_s: float
    wind_y_m_s: float
    wind_reference_height_m: float
    stability_class: StabilityClass
    surface_category: SurfaceCategory
    domain_x_min_m: float
    domain_x_max_m: float
    domain_y_min_m: float
    domain_y_max_m: float
    grid_dx_m: float
    grid_dy_m: float
    eval_height_m: float
    components: tuple[GasComponent, ...] = Field(min_length=1)
    ambient_temperature_k: float
    ambient_pressure_pa: float
    confirmed_warning_codes: tuple[str, ...]
    source_data_versions: tuple[SourceDataVersion, ...] = Field(min_length=2)
    # Optional source facts shared with the DEGADIS scene adapter.  Existing
    # Gaussian projects remain valid when these facts predate the project.
    release_area_m2: float | None = None
    release_diameter_m: float | None = None
    gas_temperature_k: float | None = None
    release_duration_s: float | None = None
    surface_roughness_length_m: float | None = None

    @field_validator(
        "source_x_m",
        "source_y_m",
        "release_rate_kg_s",
        "source_height_m",
        "wind_x_m_s",
        "wind_y_m_s",
        "wind_reference_height_m",
        "domain_x_min_m",
        "domain_x_max_m",
        "domain_y_min_m",
        "domain_y_max_m",
        "grid_dx_m",
        "grid_dy_m",
        "eval_height_m",
        "ambient_temperature_k",
        "ambient_pressure_pa",
        mode="before",
    )
    @classmethod
    def require_numbers(cls, value: Any, info: Any) -> Any:
        return _require_json_number(value, info.field_name)

    @field_validator(
        "release_area_m2",
        "release_diameter_m",
        "gas_temperature_k",
        "release_duration_s",
        "surface_roughness_length_m",
        mode="before",
    )
    @classmethod
    def require_optional_numbers(cls, value: Any, info: Any) -> Any:
        return None if value is None else _require_json_number(value, info.field_name)

    @field_validator(
        "source_x_m",
        "source_y_m",
        "release_rate_kg_s",
        "source_height_m",
        "wind_x_m_s",
        "wind_y_m_s",
        "wind_reference_height_m",
        "domain_x_min_m",
        "domain_x_max_m",
        "domain_y_min_m",
        "domain_y_max_m",
        "grid_dx_m",
        "grid_dy_m",
        "eval_height_m",
        "ambient_temperature_k",
        "ambient_pressure_pa",
    )
    @classmethod
    def require_finite(cls, value: float, info: Any) -> float:
        if not math.isfinite(value):
            raise _error("input_error", "Numeric value must be finite.", info.field_name)
        return value

    @field_validator("components")
    @classmethod
    def normalize_components(cls, value: tuple[GasComponent, ...]) -> tuple[GasComponent, ...]:
        return tuple(sorted(value, key=lambda item: item.component_id))

    @field_validator("confirmed_warning_codes")
    @classmethod
    def normalize_warning_codes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not isinstance(code, str) or not code.strip() for code in value):
            raise _error("input_error", "Warning codes must be non-empty strings.", "confirmed_warning_codes")
        return tuple(sorted({code.strip() for code in value}))

    @field_validator("source_data_versions")
    @classmethod
    def normalize_source_versions(
        cls, value: tuple[SourceDataVersion, ...]
    ) -> tuple[SourceDataVersion, ...]:
        return tuple(sorted(value, key=lambda item: (item.source_type, item.record_id)))

    @model_validator(mode="after")
    def validate_calculation_contract(self) -> "CalculationFields":
        if self.release_rate_kg_s <= 0.0:
            raise _error("release_rate_error", "Mass leak rate must be greater than zero kg/s.", "release_rate_kg_s")
        optional_positive = {
            "release_area_m2": self.release_area_m2,
            "release_diameter_m": self.release_diameter_m,
            "gas_temperature_k": self.gas_temperature_k,
            "release_duration_s": self.release_duration_s,
            "surface_roughness_length_m": self.surface_roughness_length_m,
        }
        for name, value in optional_positive.items():
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value <= 0.0):
                raise _error("range_error", f"{name} must be a finite positive value when supplied.", name)
        if self.release_area_m2 is not None and self.release_diameter_m is not None:
            area_from_diameter = math.pi * self.release_diameter_m**2 / 4.0
            if not math.isclose(self.release_area_m2, area_from_diameter, rel_tol=1e-8, abs_tol=1e-12):
                raise _error("input_error", "Leak area and circular leak diameter are inconsistent.", "release_area_m2/release_diameter_m")
        if (
            self.source_height_m < 0.0
            or self.eval_height_m < 0.0
            or self.wind_reference_height_m <= 0.0
            or self.ambient_temperature_k <= 0.0
            or self.ambient_pressure_pa <= 0.0
        ):
            raise _error("range_error", "Height, reference height, temperature, or pressure is outside the allowed range.", "calculation_range")
        if (
            self.domain_x_min_m >= self.domain_x_max_m
            or self.domain_y_min_m >= self.domain_y_max_m
            or self.grid_dx_m <= 0.0
            or self.grid_dy_m <= 0.0
        ):
            raise _error("grid_definition_error", "Domain bounds must increase and sampling intervals must be positive.", "calculation_grid")
        if not (
            self.domain_x_min_m <= self.source_x_m <= self.domain_x_max_m
            and self.domain_y_min_m <= self.source_y_m <= self.domain_y_max_m
        ):
            raise _error("source_outside_domain", "The source point must lie inside the V1.1 calculation domain.", "source_coordinates")
        component_ids = [item.component_id for item in self.components]
        if len(component_ids) != len(set(component_ids)):
            raise _error("composition_error", "component_id values must be unique.", "components")
        mole_fraction_sum = math.fsum(item.mole_fraction for item in self.components)
        if abs(mole_fraction_sum - 1.0) > MOLE_FRACTION_TOLERANCE:
            raise _error("composition_error", "Component mole fractions must sum to one within 1e-6.", "components[].mole_fraction")
        source_keys = [(item.source_type, item.record_id) for item in self.source_data_versions]
        if len(source_keys) != len(set(source_keys)):
            raise _error("input_error", "Source version records must have unique source_type and record_id pairs.", "source_data_versions")
        source_types = {item.source_type for item in self.source_data_versions}
        if not {"coordinate_system", "gas_mixture"}.issubset(source_types):
            raise _error("input_error", "Source versions must include coordinate_system and gas_mixture records.", "source_data_versions")
        wind_speed = math.hypot(self.wind_x_m_s, self.wind_y_m_s)
        if wind_speed == 0.0:
            raise _error("model_not_applicable", "Steady plume calculation requires a non-zero horizontal wind vector.", "wind_x_m_s/wind_y_m_s")
        nx, ny = self.grid_shape
        if nx * ny > MAX_GRID_POINTS:
            raise _error("grid_size_limit", "Trial grid exceeds the 2,000,000-point resource limit.", "calculation_grid")
        return self

    @property
    def grid_shape(self) -> tuple[int, int]:
        x_axis = deterministic_grid_axis(
            self.domain_x_min_m, self.domain_x_max_m, self.grid_dx_m
        )
        y_axis = deterministic_grid_axis(
            self.domain_y_min_m, self.domain_y_max_m, self.grid_dy_m
        )
        return x_axis.count, y_axis.count

    @property
    def wind_speed_m_s(self) -> float:
        return math.hypot(self.wind_x_m_s, self.wind_y_m_s)


class ScenarioInput(CalculationFields):
    ambient_temperature_k: float = 298.15
    ambient_pressure_pa: float = 101325.0
    confirmed_warning_codes: tuple[str, ...] = ()
    scenario_id: NonEmptyString
    scenario_version: int

    @field_validator("scenario_version", mode="before")
    @classmethod
    def require_integer(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            raise _error("input_error", "scenario_version must be a JSON integer.", "scenario_version")
        return value

    @field_validator("scenario_version")
    @classmethod
    def positive_version(cls, value: int) -> int:
        if value < 1:
            raise _error("range_error", "scenario_version must be at least one.", "scenario_version")
        return value


class M3InputSnapshot(CalculationFields):
    input_schema_version: Literal[INPUT_SCHEMA_VERSION]
    snapshot_id: NonEmptyString
    scenario_id: NonEmptyString
    scenario_version: int
    validated_at: str

    @field_validator("scenario_version", mode="before")
    @classmethod
    def require_integer(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            raise _error("input_error", "scenario_version must be a JSON integer.", "scenario_version")
        return value

    @field_validator("scenario_version")
    @classmethod
    def positive_version(cls, value: int) -> int:
        if value < 1:
            raise _error("range_error", "scenario_version must be at least one.", "scenario_version")
        return value

    @field_validator("validated_at")
    @classmethod
    def validate_timestamp(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise _error("input_error", "validated_at must be an ISO 8601 timestamp.", "validated_at") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise _error("input_error", "validated_at must include a UTC offset.", "validated_at")
        return value

    @model_validator(mode="after")
    def require_low_wind_confirmation(self) -> "M3InputSnapshot":
        if (
            0.0 < self.wind_speed_m_s < LOW_WIND_THRESHOLD_M_S
            and "low_wind_warning" not in self.confirmed_warning_codes
        ):
            raise _error(
                "low_wind_warning",
                "Low-wind trial calculation requires explicit warning confirmation.",
                "confirmed_warning_codes",
            )
        return self

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(
            self.model_dump(mode="json"),
            ensure_ascii=False,
            allow_nan=False,
            indent=indent,
        ) + "\n"


def load_snapshot_json(path: str | Path) -> M3InputSnapshot:
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
        return M3InputSnapshot.model_validate(data)
    except ValidationError as exc:
        raise SnapshotContractError(issues_from_pydantic(exc)) from exc


def write_snapshot_json(snapshot: M3InputSnapshot, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(snapshot.to_json(), encoding="utf-8", newline="\n")
    return target
