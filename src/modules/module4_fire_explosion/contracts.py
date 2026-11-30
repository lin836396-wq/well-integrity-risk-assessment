from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from pydantic_core import PydanticCustomError
from common.fuel_composition import FuelComposition


JET_FIRE_INPUT_SCHEMA_VERSION = "m4_jet_fire_input_v1.0"
JET_FIRE_MODEL_VERSION = "m4_jet_fire_v1.0"
FIREBALL_INPUT_SCHEMA_VERSION = "m4_fireball_input_v1.0"
FIREBALL_MODEL_VERSION = "m4_fireball_v1.0"
VCE_INPUT_SCHEMA_VERSION = "m4_vce_input_v1.0"
VCE_MODEL_VERSION = "m4_vce_tno_v1.0"
TNO_DATASET_SCHEMA_VERSION = "m4_tno_curve_dataset_v1.0"

NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
JetDirection = Literal["vertical", "horizontal"]
VsMethod = Literal["direct_input", "grid_mass_concentration"]


def _error(code: str, field: str, message: str) -> PydanticCustomError:
    return PydanticCustomError(code, "{message}", {"field": field, "message": message})


def _number(value: Any, field: str) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _error("input_type_error", field, "A JSON number is required; booleans and strings are prohibited.")
    if not math.isfinite(value):
        raise _error("non_finite_input", field, "The value must be finite.")
    return value


class ContractModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    def to_json_file(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return target

    @classmethod
    def from_json_file(cls, path: str | Path):
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


class Module4ScenarioBase(ContractModel):
    scenario_id: NonEmptyString
    source_x_m: float
    source_y_m: float
    source_z_m: float

    @field_validator("source_x_m", "source_y_m", "source_z_m", mode="before")
    @classmethod
    def strict_coordinates(cls, value: Any, info: Any) -> Any:
        return _number(value, info.field_name)


class ThermalDamageThresholds(ContractModel):
    minor_injury_kw_m2: float = 4.0
    severe_injury_kw_m2: float = 12.5
    fatality_kw_m2: float = 37.5

    @field_validator("minor_injury_kw_m2", "severe_injury_kw_m2", "fatality_kw_m2", mode="before")
    @classmethod
    def strict_numbers(cls, value: Any, info: Any) -> Any:
        return _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_order(self):
        values = (self.minor_injury_kw_m2, self.severe_injury_kw_m2, self.fatality_kw_m2)
        if not (0.0 < values[0] < values[1] < values[2]):
            raise _error("threshold_order_error", "thermal_thresholds", "Thermal thresholds must satisfy 0 < minor < severe < fatality.")
        return self


class OverpressureDamageThresholds(ContractModel):
    minor_injury_kpa: float = 19.6
    severe_injury_kpa: float = 29.4
    fatality_kpa: float = 49.0

    @field_validator("minor_injury_kpa", "severe_injury_kpa", "fatality_kpa", mode="before")
    @classmethod
    def strict_numbers(cls, value: Any, info: Any) -> Any:
        return _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_order(self):
        values = (self.minor_injury_kpa, self.severe_injury_kpa, self.fatality_kpa)
        if not (0.0 < values[0] < values[1] < values[2]):
            raise _error("threshold_order_error", "overpressure_thresholds", "Overpressure thresholds must satisfy 0 < minor < severe < fatality.")
        return self


class DamageDistances(ContractModel):
    minor_injury_m: float
    severe_injury_m: float
    fatality_m: float

    @field_validator("minor_injury_m", "severe_injury_m", "fatality_m", mode="before")
    @classmethod
    def strict_numbers(cls, value: Any, info: Any) -> Any:
        return _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_order(self):
        if not (self.minor_injury_m >= self.severe_injury_m >= self.fatality_m >= 0.0):
            raise _error("damage_distance_nonmonotonic", "damage_distances", "Distances must satisfy minor >= severe >= fatality >= 0.")
        return self


class JetFireInputSnapshot(Module4ScenarioBase):
    input_schema_version: Literal["m4_jet_fire_input_v1.0", "m4_jet_fire_input_v1.1"] = JET_FIRE_INPUT_SCHEMA_VERSION
    model_version: Literal["m4_jet_fire_v1.0", "m4_jet_fire_multicomponent_v1.1"] = JET_FIRE_MODEL_VERSION
    fuel_name: NonEmptyString
    fuel_composition: FuelComposition | None = None
    fuel_property_basis: str = '用户手工输入，未提供外部物性依据'
    ch4_mole_percent: float
    h2s_mole_percent: float
    mass_flow_rate_kg_s: float
    jet_direction: JetDirection
    nozzle_diameter_m: float | None = None
    heat_of_combustion_kj_kg: float
    radiative_fraction: float
    air_molar_mass_g_mol: float = 29.0
    jet_temperature_k: float | None = None
    flame_temperature_k: float | None = None
    fuel_molar_coefficient: float | None = None
    stoichiometric_parameter: float | None = None
    ambient_temperature_k: float | None = None
    relative_humidity_percent: float | None = None
    jet_azimuth_deg_clockwise_from_positive_y: float | None = None
    max_calculation_distance_m: float
    thermal_thresholds: ThermalDamageThresholds = Field(default_factory=ThermalDamageThresholds)

    @field_validator(
        "ch4_mole_percent", "h2s_mole_percent", "mass_flow_rate_kg_s", "nozzle_diameter_m",
        "heat_of_combustion_kj_kg", "radiative_fraction", "air_molar_mass_g_mol",
        "jet_temperature_k", "flame_temperature_k", "fuel_molar_coefficient",
        "stoichiometric_parameter", "ambient_temperature_k", "relative_humidity_percent",
        "jet_azimuth_deg_clockwise_from_positive_y", "max_calculation_distance_m", mode="before",
    )
    @classmethod
    def strict_numeric_fields(cls, value: Any, info: Any) -> Any:
        return value if value is None else _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_jet_fire(self):
        if self.ch4_mole_percent < 0.0 or self.h2s_mole_percent < 0.0:
            raise _error("composition_error", "composition", "CH4 and H2S mole percentages must be non-negative.")
        if self.fuel_composition is not None:
            if self.input_schema_version!='m4_jet_fire_input_v1.1' or self.model_version!='m4_jet_fire_multicomponent_v1.1':
                raise ValueError('完整组分输入必须采用多组分v1.1契约，不能伪装为历史二元模型。')
            composition=self.fuel_composition.adopted_mol_percent
            if abs(self.ch4_mole_percent-composition.get('C1',0))>1e-8 or abs(self.h2s_mole_percent-composition.get('H2S',0))>1e-8:
                raise ValueError('CH₄/H₂S显示分量与完整气质不一致。')
            if self.fuel_molar_coefficient is None or abs(self.fuel_molar_coefficient-self.fuel_composition.properties()['fuel_molar_coefficient'])>1e-12:
                raise ValueError('燃料摩尔系数与完整气质不一致。')
        elif self.input_schema_version!='m4_jet_fire_input_v1.0' or self.model_version!=JET_FIRE_MODEL_VERSION:
            raise ValueError('多组分喷射火缺少完整气质快照。')
        elif abs(self.ch4_mole_percent + self.h2s_mole_percent - 100.0) > 1.0e-6:
            raise _error("composition_error", "composition", "CH4 and H2S mole percentages must sum to 100 within 1e-6 percentage points.")
        if not self.fuel_property_basis.strip():raise ValueError('请填写整股物料燃烧热及热物性的来源与质量基准。')
        positive = {
            "mass_flow_rate_kg_s": self.mass_flow_rate_kg_s,
            "heat_of_combustion_kj_kg": self.heat_of_combustion_kj_kg,
            "air_molar_mass_g_mol": self.air_molar_mass_g_mol,
            "max_calculation_distance_m": self.max_calculation_distance_m,
        }
        if any(value <= 0.0 for value in positive.values()):
            field = next(name for name, value in positive.items() if value <= 0.0)
            raise _error("positive_value_required", field, f"{field} must be greater than zero.")
        if not 0.0 < self.radiative_fraction <= 1.0:
            raise _error("range_error", "radiative_fraction", "Radiative fraction must be in (0, 1].")
        vertical_required = (
            "nozzle_diameter_m", "jet_temperature_k", "flame_temperature_k",
            "fuel_molar_coefficient", "stoichiometric_parameter", "ambient_temperature_k",
            "relative_humidity_percent",
        )
        if self.jet_direction == "vertical":
            missing = [name for name in vertical_required if getattr(self, name) is None]
            if missing:
                raise _error("conditional_field_required", missing[0], f"Vertical jet fire requires: {', '.join(missing)}.")
            if any(getattr(self, name) <= 0.0 for name in vertical_required[:-1]):
                raise _error("positive_value_required", "vertical_parameters", "Vertical jet-fire physical parameters must be greater than zero.")
            if not 0.0 <= self.relative_humidity_percent <= 100.0:
                raise _error("range_error", "relative_humidity_percent", "Relative humidity must be between 0 and 100 percent.")
        else:
            if self.jet_azimuth_deg_clockwise_from_positive_y is None:
                raise _error("conditional_field_required", "jet_azimuth_deg_clockwise_from_positive_y", "Horizontal jet fire requires an azimuth.")
            if not 0.0 <= self.jet_azimuth_deg_clockwise_from_positive_y < 360.0:
                raise _error("range_error", "jet_azimuth_deg_clockwise_from_positive_y", "Azimuth must be in [0, 360) degrees.")
        return self


class FireballInputSnapshot(Module4ScenarioBase):
    input_schema_version: Literal["m4_fireball_input_v1.0", "m4_fireball_input_v1.1"] = FIREBALL_INPUT_SCHEMA_VERSION
    model_version: Literal["m4_fireball_v1.0"] = FIREBALL_MODEL_VERSION
    fuel_name: NonEmptyString
    fuel_source: Literal['independent_material','station_gas','custom_composition'] = 'independent_material'
    fuel_composition: FuelComposition | None = None
    fuel_property_basis: str = '用户手工输入，未提供外部物性依据'
    participating_mass_kg: float
    source_absolute_pressure_pa_a: float
    heat_of_combustion_kj_kg: float
    vaporization_heat_kj_kg: float
    liquid_cp_kj_kg_k: float
    flame_ambient_delta_t_k: float
    ambient_temperature_k: float
    relative_humidity_percent: float
    thermal_thresholds: ThermalDamageThresholds = Field(default_factory=ThermalDamageThresholds)

    @field_validator(
        "participating_mass_kg", "source_absolute_pressure_pa_a", "heat_of_combustion_kj_kg",
        "vaporization_heat_kj_kg", "liquid_cp_kj_kg_k", "flame_ambient_delta_t_k",
        "ambient_temperature_k", "relative_humidity_percent", mode="before",
    )
    @classmethod
    def strict_numeric_fields(cls, value: Any, info: Any) -> Any:
        return _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_fireball(self):
        if self.fuel_source in ('station_gas','custom_composition'):
            if self.fuel_composition is None or self.input_schema_version!='m4_fireball_input_v1.1':
                raise ValueError('采用井站气质的火球必须保存完整气质快照和v1.1输入版本。')
        elif self.fuel_composition is not None:
            raise ValueError('独立物料不能混入井站气质快照。')
        if not self.fuel_property_basis.strip():raise ValueError('请填写火球物性来源及参与质量、燃烧热、汽化热、液相比热的同一物料质量基准。')
        positive = {
            "participating_mass_kg": self.participating_mass_kg,
            "source_absolute_pressure_pa_a": self.source_absolute_pressure_pa_a,
            "heat_of_combustion_kj_kg": self.heat_of_combustion_kj_kg,
            "flame_ambient_delta_t_k": self.flame_ambient_delta_t_k,
            "ambient_temperature_k": self.ambient_temperature_k,
        }
        if any(value <= 0.0 for value in positive.values()):
            field = next(name for name, value in positive.items() if value <= 0.0)
            raise _error("positive_value_required", field, f"{field} must be greater than zero.")
        if self.vaporization_heat_kj_kg < 0.0 or self.liquid_cp_kj_kg_k < 0.0:
            raise _error("range_error", "heat_terms", "Vaporization heat and liquid heat capacity must be non-negative.")
        if not 0.0 <= self.relative_humidity_percent <= 100.0:
            raise _error("range_error", "relative_humidity_percent", "Relative humidity must be between 0 and 100 percent.")
        net = self.heat_of_combustion_kj_kg - self.vaporization_heat_kj_kg - self.liquid_cp_kj_kg_k * self.flame_ambient_delta_t_k
        if net <= 0.0:
            raise _error("net_heat_nonpositive", "heat_terms", "Net combustion heat must be greater than zero.")
        return self


class VceGridCell(ContractModel):
    cell_id: NonEmptyString
    cell_volume_m3: float
    mass_concentration_kg_m3: float

    @field_validator("cell_volume_m3", "mass_concentration_kg_m3", mode="before")
    @classmethod
    def strict_numbers(cls, value: Any, info: Any) -> Any:
        return _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_cell(self):
        if self.cell_volume_m3 <= 0.0 or self.mass_concentration_kg_m3 < 0.0:
            raise _error("range_error", "grid_cells", "Cell volume must be positive and mass concentration non-negative.")
        return self


class VceInputSnapshot(Module4ScenarioBase):
    input_schema_version: Literal["m4_vce_input_v1.0"] = VCE_INPUT_SCHEMA_VERSION
    model_version: Literal["m4_vce_tno_v1.0"] = VCE_MODEL_VERSION
    explosion_source_id: NonEmptyString
    vs_method: VsMethod
    r0: int
    ambient_pressure_pa_a: float
    direct_vs_m3: float | None = None
    grid_cells: tuple[VceGridCell, ...] = ()
    fuel_molar_mass_kg_mol: float | None = None
    ambient_temperature_k: float | None = None
    lfl_vol_percent: float | None = None
    ufl_vol_percent: float | None = None
    overpressure_thresholds: OverpressureDamageThresholds = Field(default_factory=OverpressureDamageThresholds)

    @field_validator("r0", mode="before")
    @classmethod
    def strict_r0(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            raise _error("r0_invalid", "r0", "R0 must be an integer from 1 to 10.")
        return value

    @field_validator(
        "ambient_pressure_pa_a", "direct_vs_m3", "fuel_molar_mass_kg_mol",
        "ambient_temperature_k", "lfl_vol_percent", "ufl_vol_percent", mode="before",
    )
    @classmethod
    def strict_numeric_fields(cls, value: Any, info: Any) -> Any:
        return value if value is None else _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_vce(self):
        if not 1 <= self.r0 <= 10:
            raise _error("r0_invalid", "r0", "R0 must be an integer from 1 to 10.")
        if self.ambient_pressure_pa_a <= 0.0:
            raise _error("positive_value_required", "ambient_pressure_pa_a", "Absolute pressure must be greater than zero.")
        if self.vs_method == "direct_input":
            if self.direct_vs_m3 is None or self.direct_vs_m3 <= 0.0:
                raise _error("conditional_field_required", "direct_vs_m3", "Direct Vs must be greater than zero.")
        else:
            if not self.grid_cells:
                raise _error("conditional_field_required", "grid_cells", "Grid concentration mode requires at least one cell.")
            needed = (self.fuel_molar_mass_kg_mol, self.ambient_temperature_k, self.lfl_vol_percent, self.ufl_vol_percent)
            if any(value is None for value in needed):
                raise _error("conditional_field_required", "grid_conversion", "Grid concentration mode requires molar mass, temperature, LFL and UFL.")
            if self.fuel_molar_mass_kg_mol <= 0.0 or self.ambient_temperature_k <= 0.0:
                raise _error("positive_value_required", "grid_conversion", "Molar mass and absolute temperature must be positive.")
            if not (0.0 <= self.lfl_vol_percent < self.ufl_vol_percent):
                raise _error("flammability_limits_invalid", "flammability_limits", "LFL must be non-negative and strictly less than UFL.")
        return self


class JetFireResult(ContractModel):
    scenario_id: str
    calculation_status: Literal["success"]
    model_version: Literal["m4_jet_fire_v1.0", "m4_jet_fire_multicomponent_v1.1"]
    jet_direction: JetDirection
    source_x_m: float
    source_y_m: float
    source_z_m: float
    mixture_molar_mass_g_mol: float
    flame_length_m: float
    equivalent_source_distance_m: float
    equivalent_source_x_m: float
    equivalent_source_y_m: float
    minor_injury_distance_from_source_m: float
    severe_injury_distance_from_source_m: float
    fatality_distance_from_source_m: float
    minor_injury_distance_from_leak_m: float
    severe_injury_distance_from_leak_m: float
    fatality_distance_from_leak_m: float


class FireballResult(ContractModel):
    scenario_id: str
    calculation_status: Literal["success"]
    model_version: Literal["m4_fireball_v1.0"]
    source_x_m: float
    source_y_m: float
    source_z_m: float
    maximum_diameter_m: float
    duration_s: float
    fireball_center_height_m: float
    radiative_fraction: float
    net_heat_kj_kg: float
    surface_emissive_power_kw_m2: float
    saturation_water_vapor_pressure_pa: float
    water_vapor_partial_pressure_pa: float
    minor_injury_horizontal_radius_m: float
    severe_injury_horizontal_radius_m: float
    fatality_horizontal_radius_m: float


class VceCellResult(ContractModel):
    cell_id: str
    volume_fraction_percent: float
    flammable: bool
    included_volume_m3: float


class VceResult(ContractModel):
    scenario_id: str
    explosion_source_id: str
    calculation_status: Literal["success"]
    model_version: Literal["m4_vce_tno_v1.0"]
    source_x_m: float
    source_y_m: float
    source_z_m: float
    r0: int
    flammable_volume_m3: float
    combustion_energy_j: float
    sachs_length_scale_m: float
    cell_results: tuple[VceCellResult, ...]
    minor_injury_radius_m: float
    severe_injury_radius_m: float
    fatality_radius_m: float
    tno_dataset_version: str


__all__ = [name for name in globals() if name.startswith("M4_") or name.endswith(("Snapshot", "Result", "Thresholds", "Distances"))]
