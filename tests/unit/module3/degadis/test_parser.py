from __future__ import annotations

from pathlib import Path

import pytest

from modules.module3_dispersion.degadis.parser import (
    DegadisParseError,
    parse_b9_listing,
)


PROJECT_ROOT = Path(__file__).resolve().parents[5]
OFFICIAL_LISTING = (
    PROJECT_ROOT
    / "01_项目技术文档"
    / "09_DEGADIS官方参考资料_12260"
    / "extracted"
    / "DegTestcases"
    / "b9.lis"
)


def test_parser_preserves_b9_non_equidistant_rows_units_and_nulls() -> None:
    parsed = parse_b9_listing(OFFICIAL_LISTING)

    assert len(parsed.rows) == 35
    assert parsed.rows[0].distance_m == 22.3
    assert parsed.rows[-1].distance_m == 1171.0
    assert parsed.rows[0].native_line_number == 138
    assert parsed.units["mass_concentration_kg_m3"] == "kg/m^3"
    assert parsed.rows[-1].lower_threshold_half_width_m is None
    assert parsed.rows[-1].upper_threshold_half_width_m is None
    assert parsed.rows[-1].native_tokens.get("lower_threshold_half_width_m") is None
    spacings = {
        round(right.distance_m - left.distance_m, 9)
        for left, right in zip(parsed.rows, parsed.rows[1:])
    }
    assert len(spacings) > 1


def test_parser_does_not_convert_invalid_or_unknown_profile_data_to_zero(
    tmp_path: Path,
) -> None:
    lines = OFFICIAL_LISTING.read_text(encoding="latin-1").splitlines()
    header = next(
        index
        for index, line in enumerate(lines)
        if "Distance" in line and "Mole" in line and "Temperature" in line
    )
    row_index = next(
        index
        for index, line in enumerate(lines[header + 1 :], header + 1)
        if line.strip().startswith("22.3")
    )
    lines[row_index] = lines[row_index].replace("0.999", "UNKNOWN", 1)
    invalid = tmp_path / "invalid.lis"
    invalid.write_text("\n".join(lines), encoding="latin-1")

    with pytest.raises(DegadisParseError) as caught:
        parse_b9_listing(invalid)

    assert caught.value.code == "degadis_profile_number_invalid"


def test_parser_rejects_non_increasing_downwind_distance(tmp_path: Path) -> None:
    text = OFFICIAL_LISTING.read_text(encoding="latin-1")
    text = text.replace("   22.8      0.996", "   22.3      0.996", 1)
    invalid = tmp_path / "non_increasing.lis"
    invalid.write_text(text, encoding="latin-1")

    with pytest.raises(DegadisParseError) as caught:
        parse_b9_listing(invalid)

    assert caught.value.code == "degadis_profile_distance_not_increasing"


def test_parser_rejects_blank_required_interior_field(tmp_path: Path) -> None:
    lines = OFFICIAL_LISTING.read_text(encoding="latin-1").splitlines()
    target = 137  # native line 138, zero-based
    lines[target] = lines[target][:13] + (" " * 9) + lines[target][22:]
    invalid = tmp_path / "blank_interior.lis"
    invalid.write_text("\n".join(lines), encoding="latin-1")

    with pytest.raises(DegadisParseError) as caught:
        parse_b9_listing(invalid)

    assert caught.value.code == "degadis_profile_required_value_missing"


def test_parser_reads_es24_distance_without_shifting_concentration_or_widths(tmp_path: Path) -> None:
    lines = OFFICIAL_LISTING.read_text(encoding="latin-1").splitlines()
    legacy = parse_b9_listing(OFFICIAL_LISTING)
    for row in legacy.rows:
        mantissa, exponent = f"{row.distance_m:.16E}".split("E")
        token = f"{mantissa}E{int(exponent):+04d}"
        lines[row.native_line_number - 1] = row.raw_line[:2] + token.rjust(24) + row.raw_line[11:]
    listing = tmp_path / "b9_es24.lis"
    listing.write_text("\n".join(lines), encoding="latin-1")

    wide = parse_b9_listing(listing)
    assert len(wide.rows) == len(legacy.rows)
    for actual, original in zip(wide.rows, legacy.rows):
        assert actual.distance_m == original.distance_m
        assert actual.native_half_quantum["distance_m"] < original.native_half_quantum["distance_m"]
        for field in legacy.fields[1:]:
            assert actual.native_tokens.get(field) == original.native_tokens.get(field)
