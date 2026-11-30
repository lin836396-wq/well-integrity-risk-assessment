"""Parser for the native B9 DEGADIS one-dimensional listing."""

from __future__ import annotations

import math
import re
from pathlib import Path

from .results import DegadisProfileRow, ParsedProfile


NUMBER = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[EeDd][-+]?\d+)?")
# SSOUT.FOR format 1125 (DEGADIS 2.1 dated 12260).  B9 uses the
# non-isothermal form that includes Gamma.  Only the two final contour-width
# fields may be blank; parsing by token count would allow an invalid interior
# field to shift all following values.
PROFILE_SPANS = (
    (2, 11),
    (13, 22),
    (24, 33),
    (36, 43),
    (46, 56),
    (58, 67),
    (69, 78),
    (80, 89),
    (91, 100),
    (102, 111),
    (113, 122),
)
ISOTHERMAL_SPANS = tuple((2 + 11 * i, 11 + 11 * i) for i in range(10))
# SSOUT's full-precision variant changes only the first data descriptor,
# from G9.3 to ES24.16E3. Keep fixed columns (including blank widths) in both.
PRECISE_DISTANCE_TOKEN = re.compile(r"[+-]?\d\.\d{16}E[+-]\d{3}")


def _profile_spans(line: str, *, with_gamma: bool) -> tuple[tuple[int, int], ...]:
    spans = PROFILE_SPANS if with_gamma else ISOTHERMAL_SPANS
    start, legacy_end = spans[0]
    wide_end = start + 24
    if PRECISE_DISTANCE_TOKEN.fullmatch(line[start:wide_end].strip()):
        shift = wide_end - legacy_end
        return ((start, wide_end), *((a + shift, b + shift) for a, b in spans[1:]))
    return spans


PROFILE_FIELDS = (
    "distance_m",
    "centerline_mole_fraction",
    "mass_concentration_kg_m3",
    "mixture_density_kg_m3",
    "gamma",
    "temperature_k",
    "core_half_width_m",
    "sz_m",
    "sy_m",
    "lower_threshold_half_width_m",
    "upper_threshold_half_width_m",
)
PROFILE_UNITS = {
    "distance_m": "m",
    "centerline_mole_fraction": "mol/mol",
    "mass_concentration_kg_m3": "kg/m^3",
    "mixture_density_kg_m3": "kg/m^3",
    "gamma": "-",
    "temperature_k": "K",
    "core_half_width_m": "m",
    "sz_m": "m",
    "sy_m": "m",
    "lower_threshold_half_width_m": "m",
    "upper_threshold_half_width_m": "m",
}


class DegadisParseError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def printed_half_quantum(token: str) -> float:
    mantissa, *exponent = re.split(r"[EeDd]", token)
    decimals = len(mantissa.split(".", 1)[1]) if "." in mantissa else 0
    exp = int(exponent[0]) if exponent else 0
    return 0.5 * 10.0 ** (exp - decimals)


def _native_number(token: str, *, line_number: int) -> tuple[float, float]:
    if not NUMBER.fullmatch(token):
        raise DegadisParseError("degadis_profile_number_invalid", f"第 {line_number} 行数值无效：{token!r}")
    try:
        value = float(token.upper().replace("D", "E"))
    except ValueError as exc:
        raise DegadisParseError(
            "degadis_profile_number_invalid",
            f"Invalid number on native line {line_number}: {token!r}",
        ) from exc
    if not math.isfinite(value):
        raise DegadisParseError(
            "degadis_profile_number_nonfinite",
            f"Non-finite number on native line {line_number}: {token!r}",
        )
    return value, printed_half_quantum(token)


def parse_b9_listing(path: str | Path) -> ParsedProfile:
    """Parse printed B9 values while preserving row order, text and null widths."""

    listing = Path(path)
    if not listing.is_file() or listing.stat().st_size <= 0:
        raise DegadisParseError(
            "degadis_listing_missing",
            f"Native listing is missing or empty: {listing}",
        )
    lines = listing.read_text(encoding="latin-1").splitlines()
    # Official SSOUT formats 1120 (isothermal) and 1125 (with Gamma).
    # Parse the three-part header including its units before accepting any row.
    index = next((i for i, line in enumerate(lines)
                  if re.match(r"^\s*0?\s*Distance(?:\s+Mole\b|\s*$)", line)), None)
    if index is None:
        raise DegadisParseError("degadis_profile_header_missing", "未找到沿程剖面表头。")
    rows: list[DegadisProfileRow] = []
    layout = None
    while index < len(lines):
        line = lines[index]
        native_line = index + 1
        index += 1
        if not line.strip():
            continue
        if line.lstrip().startswith("0_"):
            break
        if re.match(r"^\s*0?\s*Distance(?:\s+Mole\b|\s*$)", line):
            header = line.strip()
            # Line breaks may split the header or units in text transfers.
            while header.count(")") < 9 and index < len(lines):
                if len(header) > 800:
                    break
                header += " " + lines[index].strip()
                index += 1
            norm = " ".join(header.split())
            pattern = (r"0?\s*Distance Mole Concentration Density( Gamma)? Temperature Half Sz Sy "
                       r"Width at z=\s*(" + NUMBER.pattern + r") m to: Fraction Width "
                       r"(" + NUMBER.pattern + r")\s*mole% (" + NUMBER.pattern + r")\s*mole% "
                       r"\(m\) \(kg/m\*\*3\) \(kg/m\*\*3\) \(K\)(?: \(m\)){5}")
            match = re.fullmatch(pattern, norm)
            if not match:
                raise DegadisParseError("degadis_profile_header_invalid", f"第 {native_line} 行剖面表头、物理量或单位无法识别：{norm}")
            signature = (bool(match[1]), *(_native_number(v,line_number=native_line)[0] for v in match.groups()[1:]))
            if layout and signature != layout:
                raise DegadisParseError("degadis_profile_header_changed", "重复表头的物理量、高度或阈值不一致。")
            layout = signature
            continue
        spans = _profile_spans(line, with_gamma=layout[0])
        padded_line = line.ljust(spans[-1][1])
        field_text = [padded_line[a:b].strip() for a,b in spans]
        if not layout[0]:
            field_text.insert(4, "")
        if any(padded_line[left:right].strip() for left,right in
               zip([0]+[b for _,b in spans], [a for a,_ in spans]+[len(padded_line)])):
            raise DegadisParseError("degadis_profile_number_invalid", f"第 {native_line} 行不符合原始定宽数值格式。")
        values: list[float | None] = []
        token_map: dict[str, str] = {}
        quantum_map: dict[str, float] = {}
        for field_index, (field, token) in enumerate(zip(PROFILE_FIELDS, field_text)):
            if not token:
                if field_index < 9 and (field != "gamma" or layout[0]):
                    raise DegadisParseError(
                        "degadis_profile_required_value_missing",
                        f"Required field {field} is blank at native line {native_line}.",
                    )
                values.append(None)
                continue
            value, half_quantum = _native_number(token, line_number=native_line)
            values.append(value)
            token_map[field] = token
            quantum_map[field] = half_quantum
        rows.append(
            DegadisProfileRow(
                row_index=len(rows) + 1,
                native_line_number=native_line,
                distance_m=float(values[0]),
                centerline_mole_fraction=float(values[1]),
                mass_concentration_kg_m3=float(values[2]),
                mixture_density_kg_m3=float(values[3]),
                gamma=values[4],
                temperature_k=float(values[5]),
                core_half_width_m=float(values[6]),
                sz_m=float(values[7]),
                sy_m=float(values[8]),
                lower_threshold_half_width_m=values[9],
                upper_threshold_half_width_m=values[10],
                native_tokens=token_map,
                native_half_quantum=quantum_map,
                raw_line=line,
            )
        )

    else:
        raise DegadisParseError("degadis_profile_truncated", "沿程剖面缺少结束标志。")
    if not rows:
        raise DegadisParseError(
            "degadis_profile_empty",
            "The native listing contains no parseable one-dimensional profile rows.",
        )
    for previous, current in zip(rows, rows[1:]):
        if current.distance_m <= previous.distance_m:
            raise DegadisParseError(
                "degadis_profile_distance_not_increasing",
                f"原生剖面第 {previous.native_line_number}、{current.native_line_number} 行的"
                f"顺风距离依次为 {previous.native_tokens['distance_m']} m、"
                f"{current.native_tokens['distance_m']} m，站点距离必须严格递增。",
            )

    tail = "\n".join(lines[index:])
    between = re.search(r"^\s*The mass of contaminant between the UFL and LFL is:\s*("
                        + NUMBER.pattern + r")\s+kg\.\s*$", tail, re.I | re.M)
    above = re.search(r"^\s*The mass of contaminant above the LFL is:\s*("
                      + NUMBER.pattern + r")\s+kg\.\s*$", tail, re.I | re.M)
    if not between or not above:
        raise DegadisParseError(
            "degadis_integral_values_missing",
            "Required B9 tail integral values are missing.",
        )
    integral_tokens = {
        "integrated_mass_between_thresholds_kg": between.group(1),
        "integrated_mass_above_lower_threshold_kg": above.group(1),
    }
    integral_values = {
        key: _native_number(token, line_number=len(lines))[0]
        for key, token in integral_tokens.items()
    }
    integral_quanta = {
        key: printed_half_quantum(token) for key, token in integral_tokens.items()
    }
    fields = tuple(field for field in PROFILE_FIELDS if field != "gamma" or layout[0])
    return ParsedProfile(
        fields=fields,
        units={field: PROFILE_UNITS[field] for field in fields},
        rows=tuple(rows),
        integrated_mass_between_thresholds_kg=integral_values[
            "integrated_mass_between_thresholds_kg"
        ],
        integrated_mass_above_lower_threshold_kg=integral_values[
            "integrated_mass_above_lower_threshold_kg"
        ],
        integral_native_tokens=integral_tokens,
        integral_native_half_quantum=integral_quanta,
    )
