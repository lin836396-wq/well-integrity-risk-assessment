"""Project-form input for the official DEGADIS adapter.

The historical ``diagnostic_only`` flag is retained for old projects and the
official regression cases.  Ordinary project scenes set it to ``False`` and
carry their own immutable source, weather, grid and coordinate values.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


DIAGNOSTIC_IMPLEMENTATION_VERSION = "degadis_diagnostic_v0.1.2"


class ProjectInputValidationError(ValueError):
    """Contract error raised before a diagnostic input object is constructed."""

    def __init__(self, code: str, field: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.field = field

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "field": self.field,
            "message": str(self),
            "category": "input_error",
        }


RESERVED_NATIVE_FIELDS = frozenset(
    {
        "PFRACV",
        "pfracv",
        "native_pfracv_placeholder",
        "PWC",
        "pwc",
        "RELHUM",
        "relhum",
        "ISOFL",
        "IHTFL",
        "IWTFL",
    }
)


@dataclass(frozen=True)
class GasComponentInput:
    component_id: str
    mole_fraction: float


@dataclass(frozen=True)
class DiagnosticProjectInput:
    case_id: str
    trace_id: str
    diagnostic_only: bool
    coordinate_system: Any
    source_x_m: float
    source_y_m: float
    components: tuple[GasComponentInput, ...]
    mass_release_rate_kg_s: float
    equivalent_source_radius_m: float
    source_temperature_k: float
    ambient_temperature_k: float
    surface_temperature_k: float
    ambient_pressure_pa_a: float
    relative_humidity_percent: float
    wind_speed_at_reference_height_m_s: float
    wind_reference_height_m: float
    surface_roughness_length_m: float
    stability_class: str
    averaging_time_s: float
    phase_state: str = "single_gas"
    contains_liquid: bool = False
    contains_droplets: bool = False
    contains_aerosol: bool = False
    contains_condensate: bool = False
    phase_change_allowed: bool = False
    premixed_air_mass_fraction: float = 0.0
    ground_water_transfer_enabled: bool = False
    source_parameter_provenance: str = "EPA_B9_transport_vector"
    property_validation_version: str = "single_phase_property_validation_v0.1.1"
    release_duration_s: float = 60230.0
    wind_x_m_s: float | None = None
    wind_y_m_s: float | None = None
    evaluation_height_m: float = 0.0
    domain_x_min_m: float | None = None
    domain_x_max_m: float | None = None
    domain_y_min_m: float | None = None
    domain_y_max_m: float | None = None
    grid_dx_m: float | None = None
    grid_dy_m: float | None = None
    source_scenario_id: str | None = None
    source_scenario_version: int | None = None

    def __post_init__(self) -> None:
        if type(self.diagnostic_only) is not bool:
            raise TypeError("diagnostic_only must be a strict boolean")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DiagnosticProjectInput":
        reserved = sorted(set(data).intersection(RESERVED_NATIVE_FIELDS))
        if reserved:
            raise ValueError(
                "Reserved native fields cannot be supplied by project input: "
                + ", ".join(reserved)
            )
        if "diagnostic_only" in data and type(data["diagnostic_only"]) is not bool:
            raise ProjectInputValidationError(
                "diagnostic_only_type_invalid",
                "diagnostic_only",
                "diagnostic_only must be a JSON/Python boolean; coercion from strings, numbers, null or containers is prohibited.",
            )
        values = dict(data)
        components = values.get("components", ())
        values["components"] = tuple(
            item
            if isinstance(item, GasComponentInput)
            else GasComponentInput(
                component_id=str(item["component_id"]),
                mole_fraction=float(item["mole_fraction"]),
            )
            for item in components
        )
        return cls(**values)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def fixed_v01_heavy_diagnostic_input() -> DiagnosticProjectInput:
    """Return the fixed, source-backed V01 diagnostic vector.

    Transport/source values are copied from the official B9 case solely to
    avoid inventing operational values.  They are not project defaults and do
    not make this case representative of a real wellsite release.
    """

    return DiagnosticProjectInput(
        case_id="V01_H2S_RICH_HEAVY_DIAGNOSTIC",
        trace_id="diagnostic_v0.1_epa_b9_transport",
        diagnostic_only=True,
        coordinate_system="local_downwind_crosswind",
        source_x_m=0.0,
        source_y_m=0.0,
        components=(
            GasComponentInput("CH4", 0.2),
            GasComponentInput("H2S", 0.8),
        ),
        mass_release_rate_kg_s=130.0,
        equivalent_source_radius_m=22.1,
        source_temperature_k=300.0,
        ambient_temperature_k=310.0,
        surface_temperature_k=310.0,
        ambient_pressure_pa_a=101325.0,
        relative_humidity_percent=30.0,
        wind_speed_at_reference_height_m_s=6.5,
        wind_reference_height_m=8.0,
        surface_roughness_length_m=2.05e-4,
        stability_class="C",
        averaging_time_s=10.0,
        release_duration_s=60230.0,
        wind_x_m_s=6.5,
        wind_y_m_s=0.0,
        evaluation_height_m=0.0,
    )


__all__ = [
    "DIAGNOSTIC_IMPLEMENTATION_VERSION",
    "DiagnosticProjectInput",
    "GasComponentInput",
    "ProjectInputValidationError",
    "RESERVED_NATIVE_FIELDS",
    "fixed_v01_heavy_diagnostic_input",
]
