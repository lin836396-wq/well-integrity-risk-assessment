"""Deterministic DEGADIS 12260 native input mapping and serialization."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .project_input import DiagnosticProjectInput
from .properties import PropertyPreprocessResult


GENERATOR_VERSION = "degadis_native_input_generator_v0.1"
NATIVE_FLOAT_WIDTH = 16
NATIVE_FLOAT_DECIMALS = 8
PFRACV_COMPATIBILITY_PLACEHOLDER = 1.0
PWC_NO_PREMIXED_AIR = 1.0
RELHUM_EXTERNAL_HUMIDITY_MODE = 0.0
ISOFL_NATIVE_NONISOTHERMAL = 0
IHTFL_NATIVE_LOCAL_HEAT_TRANSFER = 1
IWTFL_NO_GROUND_WATER_TRANSFER = 0
STABILITY_TO_NATIVE = {letter: index for index, letter in enumerate("ABCDEF", 1)}


class NativeInputError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class NativeSourceRow:
    time_s: float
    release_rate_kg_s: float
    radius_m: float
    pwc: float
    temperature_k: float
    pfracv: float


@dataclass(frozen=True)
class DegadisNativeParameters:
    title_lines: tuple[str, str, str, str]
    wind_speed_m_s: float
    wind_reference_height_m: float
    roughness_length_m: float
    stability_index: int
    ooms_distance_m: float
    averaging_time_s: float
    wind_profile_mode: int
    monin_obukhov_length_m: float
    ambient_temperature_k: float
    ambient_pressure_atm: float
    humid_kg_water_per_kg_dry_air: float
    relhum_percent: float
    isofl: int
    surface_temperature_k: float
    ihtfl: int
    heat_transfer_coefficient: float
    iwtfl: int
    water_transfer_coefficient: float
    gas_name: str
    gas_molecular_weight_kg_kmol: float
    gas_reference_temperature_k: float
    gas_source_density_kg_m3: float
    gas_cpk_j_kg_k: float
    gas_cpp: float
    gas_upper_contour_mole_fraction: float
    gas_lower_contour_mole_fraction: float
    contour_elevation_m: float
    solver_stop_mole_fraction: float
    initial_source_mass_kg: float
    source_rows: tuple[NativeSourceRow, NativeSourceRow, NativeSourceRow, NativeSourceRow]
    steady_state_flag: bool
    trace_text_24: str
    generator_version: str = GENERATOR_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NativeFieldCheck:
    field: str
    passed: bool
    expected: str
    actual: str
    source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _native_float(value: float) -> str:
    if not math.isfinite(value):
        raise NativeInputError("native_nonfinite_value", "Native numeric fields must be finite.")
    if value == 0.0:
        value = 0.0
    token = f"{value:{NATIVE_FLOAT_WIDTH}.{NATIVE_FLOAT_DECIMALS}E}"
    if len(token) > NATIVE_FLOAT_WIDTH:
        raise NativeInputError("native_field_width_exceeded", f"Value does not fit width {NATIVE_FLOAT_WIDTH}: {value!r}")
    return token


def _real_line(*values: float) -> str:
    return " ".join(_native_float(value) for value in values)


def _ascii_title(value: str, fallback: str) -> str:
    cleaned = ''.join(ch if 32 <= ord(ch) < 127 else '_' for ch in str(value))
    return (cleaned.strip() or fallback)[:80]


def map_project_to_native(project: DiagnosticProjectInput, preprocessed: PropertyPreprocessResult) -> DegadisNativeParameters:
    if not preprocessed.eligible_for_degadis or preprocessed.properties is None:
        raise NativeInputError("native_mapping_not_eligible", "Native mapping requires an eligible single-phase property result.")
    if project.premixed_air_mass_fraction != 0.0:
        raise NativeInputError("native_pwc_mode_not_validated", "Only PWC=1 with no premixed ambient air is validated.")
    properties = preprocessed.properties
    source_duration_s = project.release_duration_s
    source_rows = (
        NativeSourceRow(0.0, project.mass_release_rate_kg_s, project.equivalent_source_radius_m, PWC_NO_PREMIXED_AIR, project.source_temperature_k, PFRACV_COMPATIBILITY_PLACEHOLDER),
        NativeSourceRow(source_duration_s, project.mass_release_rate_kg_s, project.equivalent_source_radius_m, PWC_NO_PREMIXED_AIR, project.source_temperature_k, PFRACV_COMPATIBILITY_PLACEHOLDER),
        NativeSourceRow(source_duration_s + 1.0, 0.0, 0.0, PWC_NO_PREMIXED_AIR, project.source_temperature_k, PFRACV_COMPATIBILITY_PLACEHOLDER),
        NativeSourceRow(source_duration_s + 2.0, 0.0, 0.0, PWC_NO_PREMIXED_AIR, project.source_temperature_k, PFRACV_COMPATIBILITY_PLACEHOLDER),
    )
    return DegadisNativeParameters(
        title_lines=(
            "WELLSTATIONRISK DEGADIS PROJECT SCENE",
            _ascii_title(f"CASE {project.case_id}", "PROJECT CASE"),
            _ascii_title(f"TRACE {project.trace_id}", "PROJECT TRACE"),
            "ORDINARY PROJECT INPUT" if not project.diagnostic_only else "OFFICIAL REGRESSION DIAGNOSTIC",
        ),
        wind_speed_m_s=project.wind_speed_at_reference_height_m_s,
        wind_reference_height_m=project.wind_reference_height_m,
        roughness_length_m=project.surface_roughness_length_m,
        stability_index=STABILITY_TO_NATIVE[project.stability_class],
        ooms_distance_m=0.0,
        averaging_time_s=project.averaging_time_s,
        wind_profile_mode=1,
        monin_obukhov_length_m=0.0,
        ambient_temperature_k=project.ambient_temperature_k,
        ambient_pressure_atm=properties.ambient_pressure_atm,
        humid_kg_water_per_kg_dry_air=properties.humidity_ratio_kg_water_per_kg_dry_air,
        relhum_percent=RELHUM_EXTERNAL_HUMIDITY_MODE,
        isofl=ISOFL_NATIVE_NONISOTHERMAL,
        surface_temperature_k=project.surface_temperature_k,
        ihtfl=IHTFL_NATIVE_LOCAL_HEAT_TRANSFER,
        heat_transfer_coefficient=0.0,
        iwtfl=IWTFL_NO_GROUND_WATER_TRANSFER,
        water_transfer_coefficient=0.0,
        gas_name="NGS",
        gas_molecular_weight_kg_kmol=properties.mixture_molecular_weight_kg_mol * 1000.0,
        gas_reference_temperature_k=project.source_temperature_k,
        gas_source_density_kg_m3=properties.native_source_gas_density_kg_m3,
        gas_cpk_j_kg_k=properties.constant_cp_j_kg_k,
        gas_cpp=0.0,
        gas_upper_contour_mole_fraction=0.15,
        gas_lower_contour_mole_fraction=0.05,
        contour_elevation_m=0.5,
        solver_stop_mole_fraction=0.01,
        initial_source_mass_kg=0.0,
        source_rows=source_rows,
        steady_state_flag=True,
        trace_text_24=_ascii_title(project.trace_id, "WELLSTATIONRISK")[:24],
    )


def render_native_input(parameters: DegadisNativeParameters) -> bytes:
    if len(parameters.title_lines) != 4 or any(len(line) > 80 or not line.isascii() for line in parameters.title_lines):
        raise NativeInputError("native_title_invalid", "Exactly four ASCII title lines of at most 80 characters are required.")
    if len(parameters.gas_name) != 3 or not parameters.gas_name.isascii():
        raise NativeInputError("native_gas_name_invalid", "Native gas name must be exactly three ASCII characters.")
    if len(parameters.trace_text_24) > 24 or not parameters.trace_text_24.isascii():
        raise NativeInputError("native_trace_invalid", "Native trace text must be ASCII and at most 24 characters.")
    lines = [line.ljust(80) for line in parameters.title_lines]
    lines.extend(
        [
            _real_line(parameters.wind_speed_m_s, parameters.wind_reference_height_m, parameters.roughness_length_m),
            f"{parameters.stability_index:d}",
            _real_line(parameters.ooms_distance_m, parameters.averaging_time_s),
            f"{parameters.wind_profile_mode:d} {_native_float(parameters.monin_obukhov_length_m)}",
            _real_line(parameters.ambient_temperature_k, parameters.ambient_pressure_atm, parameters.humid_kg_water_per_kg_dry_air, parameters.relhum_percent),
            f"{parameters.isofl:d} {_native_float(parameters.surface_temperature_k)}",
            f"{parameters.ihtfl:d} {_native_float(parameters.heat_transfer_coefficient)}",
            f"{parameters.iwtfl:d} {_native_float(parameters.water_transfer_coefficient)}",
            parameters.gas_name,
            _real_line(parameters.gas_molecular_weight_kg_kmol, parameters.gas_reference_temperature_k, parameters.gas_source_density_kg_m3),
            _real_line(parameters.gas_cpk_j_kg_k, parameters.gas_cpp),
            _real_line(parameters.gas_upper_contour_mole_fraction, parameters.gas_lower_contour_mole_fraction, parameters.contour_elevation_m),
            _real_line(parameters.solver_stop_mole_fraction),
            _real_line(parameters.initial_source_mass_kg),
            f"{len(parameters.source_rows):d}",
        ]
    )
    lines.extend(_real_line(row.time_s, row.release_rate_kg_s, row.radius_m, row.pwc, row.temperature_k, row.pfracv) for row in parameters.source_rows)
    lines.append("T" if parameters.steady_state_flag else "F")
    lines.append(parameters.trace_text_24.ljust(24))
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def _tokens(line: str, expected: int, name: str) -> list[str]:
    tokens = line.split()
    if len(tokens) != expected:
        raise NativeInputError("native_field_count_invalid", f"{name} expected {expected} fields, got {len(tokens)}.")
    return tokens


def parse_native_input(content: bytes) -> dict[str, Any]:
    try:
        text = content.decode("ascii")
    except UnicodeDecodeError as exc:
        raise NativeInputError("native_encoding_invalid", "Native input must be ASCII.") from exc
    lines = text.splitlines()
    if len(lines) != 25:
        raise NativeInputError("native_line_count_invalid", f"Expected 25 native lines, got {len(lines)}.")
    if any(len(lines[index]) != 80 for index in range(4)):
        raise NativeInputError("native_title_width_invalid", "Each native title line must be exactly 80 columns.")
    values: dict[str, Any] = {"title_lines": [line.rstrip() for line in lines[:4]]}
    values["wind"] = [float(v) for v in _tokens(lines[4], 3, "wind")]
    values["stability_index"] = int(lines[5].strip())
    values["ooms"] = [float(v) for v in _tokens(lines[6], 2, "ooms")]
    wind_profile = _tokens(lines[7], 2, "wind_profile")
    values["wind_profile"] = [int(wind_profile[0]), float(wind_profile[1])]
    values["ambient"] = [float(v) for v in _tokens(lines[8], 4, "ambient")]
    for index, key in ((9, "isofl"), (10, "ihtfl"), (11, "iwtfl")):
        pair = _tokens(lines[index], 2, key)
        values[key] = [int(pair[0]), float(pair[1])]
    values["gas_name"] = lines[12]
    values["gas_state"] = [float(v) for v in _tokens(lines[13], 3, "gas_state")]
    values["gas_cp"] = [float(v) for v in _tokens(lines[14], 2, "gas_cp")]
    values["contours"] = [float(v) for v in _tokens(lines[15], 3, "contours")]
    values["solver_stop"] = float(_tokens(lines[16], 1, "solver_stop")[0])
    values["initial_mass"] = float(_tokens(lines[17], 1, "initial_mass")[0])
    values["source_count"] = int(lines[18].strip())
    if values["source_count"] != 4:
        raise NativeInputError("native_source_count_invalid", "The validated steady source schedule requires four rows.")
    values["source_rows"] = [[float(v) for v in _tokens(lines[index], 6, f"source_row_{index - 18}")] for index in range(19, 23)]
    values["steady_state"] = lines[23].strip().upper() == "T"
    if lines[23].strip().upper() not in {"T", "F"}:
        raise NativeInputError("native_steady_flag_invalid", "Steady-state logical flag must be T or F.")
    if len(lines[24]) != 24:
        raise NativeInputError("native_trace_width_invalid", "Native trace record must be exactly 24 columns.")
    values["trace_text_24"] = lines[24].rstrip()
    numeric_values = []
    for key in ("wind", "ooms", "ambient", "gas_state", "gas_cp", "contours", "source_rows"):
        entry = values[key]
        numeric_values.extend(value for row in entry for value in row) if key == "source_rows" else numeric_values.extend(entry)
    numeric_values.extend((values["wind_profile"][1], values["isofl"][1], values["ihtfl"][1], values["iwtfl"][1], values["solver_stop"], values["initial_mass"]))
    if not all(math.isfinite(value) for value in numeric_values):
        raise NativeInputError("native_nonfinite_value", "Parsed native input contains a non-finite number.")
    return values


def validate_native_input(content: bytes, parameters: DegadisNativeParameters) -> tuple[NativeFieldCheck, ...]:
    expected = render_native_input(parameters)
    if content != expected:
        raise NativeInputError("native_content_not_deterministic", "Native bytes differ from deterministic rendering.")
    # Validate line structure and values independently of the renderer.
    parsed = parse_native_input(content)
    lines = content.decode("ascii").splitlines()
    if len(lines) != 25:
        raise NativeInputError("native_line_count_invalid", f"Expected 25 native lines, got {len(lines)}.")
    if any(len(lines[index]) != 80 for index in range(4)):
        raise NativeInputError("native_title_width_invalid", "Each title line must be exactly 80 columns.")
    source_rows = [[float(v) for v in _tokens(lines[index], 6, f"source_row_{index - 18}")] for index in range(19, 23)]
    checks = [
        NativeFieldCheck("encoding", content.isascii(), "ASCII", "ASCII" if content.isascii() else "non-ASCII", "DEGINP/IO native format"),
        NativeFieldCheck("line_count", len(lines) == 25, "25", str(len(lines)), "DEGINP writer layout"),
        NativeFieldCheck("PFRACV", all(row[5] == 1.0 for row in source_rows), "1 for all rows", str([row[5] for row in source_rows]), "DEGINP steady generator compatibility placeholder"),
        NativeFieldCheck("PWC", all(row[3] == 1.0 for row in source_rows), "1 for all rows", str([row[3] for row in source_rows]), "no premixed ambient air candidate boundary"),
        NativeFieldCheck("RELHUM", float(_tokens(lines[8], 4, "ambient")[3]) == 0.0, "0", _tokens(lines[8], 4, "ambient")[3], "external HUMID mapping"),
        NativeFieldCheck("ISOFL_IHTFL_IWTFL", (int(_tokens(lines[9], 2, "isofl")[0]), int(_tokens(lines[10], 2, "ihtfl")[0]), int(_tokens(lines[11], 2, "iwtfl")[0])) == (0, 1, 0), "0,1,0", f"{_tokens(lines[9],2,'isofl')[0]},{_tokens(lines[10],2,'ihtfl')[0]},{_tokens(lines[11],2,'iwtfl')[0]}", "candidate native heat-transfer combination"),
        NativeFieldCheck("steady_source_schedule", lines[18].strip() == "4" and lines[23].strip().upper() == "T", "4 rows and T", f"{lines[18].strip()} rows and {lines[23].strip()}", "DEGINP steady-state schedule"),
        NativeFieldCheck("trace_width", len(lines[24]) == 24, "24", str(len(lines[24])), "IO A24 trace record"),
        NativeFieldCheck("round_trip", render_native_input(parameters) == content and parsed["trace_text_24"] == parameters.trace_text_24, "exact bytes", "exact bytes", "deterministic serializer and independent parser"),
    ]
    if not all(item.passed for item in checks):
        failed = [item.field for item in checks if not item.passed]
        raise NativeInputError("native_field_check_failed", f"Native field checks failed: {failed}.")
    return tuple(checks)


def write_native_input(path: str | Path, parameters: DegadisNativeParameters) -> tuple[str, tuple[NativeFieldCheck, ...]]:
    from common.windows_io import io_path
    destination = io_path(path)
    content = render_native_input(parameters)
    if destination.exists():
        if destination.read_bytes() != content:
            raise NativeInputError("native_output_collision", f"Refusing to overwrite different native input: {destination}")
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    checks = validate_native_input(destination.read_bytes(), parameters)
    from .executable_locator import sha256_file
    return sha256_file(destination), checks


__all__ = [
    "DegadisNativeParameters",
    "GENERATOR_VERSION",
    "NativeFieldCheck",
    "NativeInputError",
    "PFRACV_COMPATIBILITY_PLACEHOLDER",
    "PWC_NO_PREMIXED_AIR",
    "map_project_to_native",
    "parse_native_input",
    "render_native_input",
    "validate_native_input",
    "write_native_input",
]
