"""Independent contract checks against 03C V0.2 and its fixed JSON example.

Reference density values for varied cases use Decimal equations in this test,
never the production derivation or validation functions.
"""
from __future__ import annotations

import copy
import json
import math
from decimal import Decimal, localcontext
from pathlib import Path

import numpy as np
import pytest
from pydantic import TypeAdapter, ValidationError

from contracts.gaussian_puff_input import (
    CoordinateSystem, FixedReceptor, GasComponent, GaussianPuffInputSnapshot,
    RegimeAssessment, SourceDataVersion, derive_regime_assessment,
    load_snapshot_json, validate_input, write_snapshot_json,
)
from contracts.gaussian_puff_validation import (
    DerivedPreview, StrictBoolean, StrictInputModel, ValidationIssue, ValidationReport,
)

FIXTURE = Path(__file__).parent / "data/gaussian_puff_doc_v02.json"
LIGHT = "light_gas_buoyancy_not_modeled"
INVALID_NUMBERS = [True, False, "0", "1.2", None, [], {}, (), float("nan"), float("inf"), -float("inf"), np.bool_(True)]
NUMERIC_FIELDS = [
    "release_start_time_s", "release_stop_time_s", "calculation_end_time_s",
    "puff_release_interval_s", "output_interval_s", "release_rate_kg_s",
    "source_x_m", "source_y_m", "source_height_m", "wind_x_m_s", "wind_y_m_s",
    "wind_reference_height_m", "ambient_temperature_k", "ambient_pressure_pa",
    "domain_x_min_m", "domain_x_max_m", "domain_y_min_m", "domain_y_max_m",
    "grid_dx_m", "grid_dy_m",
]


@pytest.fixture
def data():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def independent_regime(data):
    with localcontext() as context:
        context.prec = 60
        molar_mass = sum(Decimal(str(c["mole_fraction"])) * Decimal(str(c["molar_mass_kg_mol"])) for c in data["components"])
        air = Decimal("0.02896546")
        gas_constant = Decimal("8.31446261815324")
        temperature = Decimal(str(data["ambient_temperature_k"]))
        pressure = Decimal(str(data["ambient_pressure_pa"]))
        ratio = molar_mass / air
        classification = "light_gas" if ratio < 1 else "heavy_gas_not_applicable" if ratio > 1 else "neutral_gas"
        return {
            "property_model_version": "ideal_gas_same_reference_state_v1.0",
            "mixture_molar_mass_kg_mol": float(molar_mass), "dry_air_molar_mass_kg_mol": float(air),
            "gas_constant_j_mol_k": float(gas_constant), "reference_temperature_K": float(temperature),
            "reference_pressure_pa": float(pressure), "source_density_kg_m3": float(pressure * molar_mass / (gas_constant * temperature)),
            "air_density_kg_m3": float(pressure * air / (gas_constant * temperature)), "density_ratio": float(ratio),
            "regime_classification": classification, "assessment_warning_codes": [LIGHT] if ratio < 1 else [],
        }


def set_molar_mass(data, mass):
    data["components"] = [{"component_id": "reference", "component_name": "独立密度边界向量",
                           "mole_fraction": 1.0, "molar_mass_kg_mol": mass}]
    data["regime_assessment"] = independent_regime(data)
    data["confirmed_warning_codes"] = data["regime_assessment"]["assessment_warning_codes"][:]


def codes(data):
    return {i.code for i in validate_input(data).errors}


def test_complete_normative_example_and_counts(data):
    obj = GaussianPuffInputSnapshot(**data)
    assert len(GaussianPuffInputSnapshot.model_fields) == 40
    assert sum(len(cls.model_fields) for cls in (CoordinateSystem, GasComponent, SourceDataVersion, FixedReceptor, RegimeAssessment)) == 30
    assert sum(len(cls.model_fields) for cls in (ValidationIssue, ValidationReport, DerivedPreview)) == 21
    assert set(obj.model_dump()) == set(data)
    assert obj.input_schema_version == "gaussian_puff_input_v0.1"
    assert obj.model_version == "gaussian_puff_v0.1"
    assert not validate_input(obj).errors
    assert obj.regime_assessment.source_density_kg_m3 == 0.6801852610351419


def test_minimal_optional_omission(data):
    for field in ("output_times_s", "fixed_receptors"):
        del data[field]
    data["eval_heights_m"] = [0]
    obj = GaussianPuffInputSnapshot(**data)
    assert obj.output_times_s is None
    assert obj.fixed_receptors == ()
    assert "output_times_s" not in json.loads(obj.to_json())
    assert GaussianPuffInputSnapshot.model_validate_json(obj.model_dump_json()) == obj
    assert obj.model_copy() == obj


@pytest.mark.parametrize("entry", ["direct", "dict", "from_dict", "json", "bytes", "construct", "strings", "adapter"])
def test_entry_consistency(data, entry):
    loaders = {
        "direct": lambda: GaussianPuffInputSnapshot(**data),
        "dict": lambda: GaussianPuffInputSnapshot.model_validate(data),
        "from_dict": lambda: GaussianPuffInputSnapshot.from_dict(data),
        "json": lambda: GaussianPuffInputSnapshot.model_validate_json(json.dumps(data)),
        "bytes": lambda: GaussianPuffInputSnapshot.model_validate_json(json.dumps(data).encode("utf-8")),
        "construct": lambda: GaussianPuffInputSnapshot.model_construct(**data),
        "strings": lambda: GaussianPuffInputSnapshot.model_validate_strings(data),
        "adapter": lambda: TypeAdapter(GaussianPuffInputSnapshot).validate_python(data),
    }
    assert loaders[entry]().snapshot_id == data["snapshot_id"]
    data["release_rate_kg_s"] = "1.0"
    with pytest.raises(ValidationError):
        loaders[entry]()


@pytest.mark.parametrize("field", NUMERIC_FIELDS)
@pytest.mark.parametrize("bad", INVALID_NUMBERS)
def test_all_numeric_fields_fail_closed(data, field, bad):
    data[field] = bad
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot(**data)
    assert validate_input(data).errors


@pytest.mark.parametrize("bad", [True, False, 1.0, "1", None, np.int64(1)])
def test_integer_strictness(data, bad):
    data["scenario_version"] = bad
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot(**data)


@pytest.mark.parametrize("extra", ["calculation_mode", "schema_version", "release_start_s", "release_stop_s", "calculation_end_s", "puff_interval_s", "validation_issues", "warnings", "errors", "derived_preview", "diagnostic_only", "resource_limit"])
def test_no_extra_or_old_alias_fields(data, extra):
    data[extra] = "invalid"
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot.model_validate_json(json.dumps(data))


@pytest.mark.parametrize("field", ["coordinate_system", "regime_assessment"])
def test_nested_extras(data, field):
    data[field]["extra"] = 1
    assert "input_error" in codes(data)


@pytest.mark.parametrize("field", ["components", "source_data_versions", "fixed_receptors"])
def test_array_object_extras(data, field):
    data[field][0]["extra"] = 1
    assert "input_error" in codes(data)


@pytest.mark.parametrize("field,value", [("stability_class", "G"), ("surface_category", "rural"), ("source_geometry", "area"), ("sigma_x_method", "other"), ("input_schema_version", "gaussian_puff_input_v0.2"), ("model_version", "gaussian_puff_v0.2")])
def test_enum_and_version_values(data, field, value):
    data[field] = value
    assert validate_input(data).errors


@pytest.mark.parametrize("field", ["wind_x_m_s", "wind_y_m_s", "stability_class", "surface_category"])
def test_fixed_meteorology_only(data, field):
    data[field] = [data[field]]
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot(**data)
    assert "unsupported_meteorology" in codes(data)


@pytest.mark.parametrize("times", [(0, 0, 1), (2, 1, 3), (0, 2, 1), (-1, 1, 2)])
def test_time_order(data, times):
    for key, value in zip(("release_start_time_s", "release_stop_time_s", "calculation_end_time_s"), times):
        data[key] = value
    assert validate_input(data).errors


def test_nondivisible_time_intervals_allowed(data):
    data.update(release_start_time_s=1, release_stop_time_s=10.3, calculation_end_time_s=20.7,
                puff_release_interval_s=3, output_interval_s=4)
    data.pop("output_times_s")
    obj = GaussianPuffInputSnapshot(**data)
    preview = obj.validation_report().derived_preview
    assert preview.estimated_puff_count is None
    assert preview.estimated_output_frames is None
    assert preview.estimated_contribution_count is None


@pytest.mark.parametrize("field", ["release_rate_kg_s", "puff_release_interval_s", "output_interval_s", "grid_dx_m", "grid_dy_m", "ambient_temperature_k", "ambient_pressure_pa", "wind_reference_height_m"])
@pytest.mark.parametrize("value", [0, -1])
def test_positive_ranges(data, field, value):
    data[field] = value
    assert validate_input(data).errors


@pytest.mark.parametrize("times", [[], None, [0, 0], [2, 1], [-1, 1], [1201], [True], ["1"]])
def test_explicit_output_times(data, times):
    data["output_times_s"] = times
    assert validate_input(data).errors


@pytest.mark.parametrize("speed,confirmed,allowed", [(0, False, False), (0.3, False, False), (0.3, True, True), (0.5, False, True), (2, False, True)])
def test_low_wind_confirmation(data, speed, confirmed, allowed):
    data["wind_x_m_s"] = speed
    if confirmed:
        data["confirmed_warning_codes"].append("low_wind_warning")
    report = validate_input(data)
    assert (not report.errors) is allowed
    assert ("low_wind_warning" in {w.code for w in report.warnings}) is (0 < speed < 0.5)
    if not allowed:
        with pytest.raises(ValidationError):
            GaussianPuffInputSnapshot.model_validate_json(json.dumps(data))


def test_wind_hypot_not_individual_components(data):
    data.update(wind_x_m_s=0.3, wind_y_m_s=0.4)
    assert not validate_input(data).errors
    assert "low_wind_warning" not in {w.code for w in validate_input(data).warnings}


@pytest.mark.parametrize("bounds", [(0, 0.3, 0.1, 4), (0, 1, 0.25, 5), (0, 1, 0.3, 4), (-0.3, 0.3, 0.1, 7)])
def test_decimal_grid_count(data, bounds):
    lo, hi, step, count = bounds
    data.update(domain_x_min_m=lo, domain_x_max_m=hi, grid_dx_m=step)
    report = validate_input(data)
    assert not report.errors
    assert report.derived_preview.estimated_grid_nx == count


def test_no_unapproved_grid_limit_or_allocation(data, monkeypatch):
    from common.grid import DeterministicGridAxis
    monkeypatch.setattr(DeterministicGridAxis, "to_float64", lambda self: pytest.fail("must not allocate axis"))
    data.update(domain_x_min_m=0, domain_x_max_m=2_000_001, grid_dx_m=1,
                domain_y_min_m=0, domain_y_max_m=1, grid_dy_m=1)
    report = validate_input(data)
    assert not report.errors
    assert report.derived_preview.estimated_grid_points == 4_000_004
    assert report.derived_preview.resource_budget_status == "not_configured"
    assert report.derived_preview.estimated_minimum_memory_bytes is None


@pytest.mark.parametrize("update", [{"domain_x_max_m": -201}, {"domain_y_max_m": -500}, {"source_x_m": 3000}, {"source_y_m": 1000}, {"source_height_m": -1}, {"domain_x_min_m": 1e16, "domain_x_max_m": 1e16 + 4, "grid_dx_m": 0.1, "source_x_m": 1e16}])
def test_grid_and_source_invalid(data, update):
    data.update(update)
    assert validate_input(data).errors


@pytest.mark.parametrize("heights", [[], [0, 0], [-1], [True], ["0"], None, {0, 1}])
def test_heights(data, heights):
    data["eval_heights_m"] = heights
    assert validate_input(data).errors


def test_height_order_and_external_receptor(data):
    data["eval_heights_m"] = [5, 0, 2]
    data["fixed_receptors"][0].update(global_x_m=1e6, global_y_m=-1e6)
    obj = GaussianPuffInputSnapshot(**data)
    assert obj.eval_heights_m == (5, 0, 2)


def test_duplicate_receptors_and_invalid_height(data):
    data["fixed_receptors"].append(dict(data["fixed_receptors"][0]))
    assert "receptor_definition_error" in codes(data)
    data["fixed_receptors"].pop()
    data["fixed_receptors"][0]["evaluation_height_m"] = -1
    assert "receptor_definition_error" in codes(data)


@pytest.mark.parametrize("mutation", ["duplicate", "sum", "negative", "mass_zero", "mass_nan", "empty"])
def test_invalid_composition(data, mutation):
    if mutation == "duplicate":
        data["components"][1]["component_id"] = "CH4"
    elif mutation == "sum":
        data["components"][0]["mole_fraction"] = 0.9
    elif mutation == "negative":
        data["components"][0]["mole_fraction"] = -0.1
    elif mutation == "mass_zero":
        data["components"][0]["molar_mass_kg_mol"] = 0
    elif mutation == "mass_nan":
        data["components"][0]["molar_mass_kg_mol"] = float("nan")
    else:
        data["components"] = []
    assert validate_input(data).errors


def test_fraction_tolerance_without_renormalization(data):
    data["components"][0]["mole_fraction"] += 0.5e-6
    original_fraction = data["components"][0]["mole_fraction"]
    data["regime_assessment"] = independent_regime(data)
    obj = GaussianPuffInputSnapshot(**data)
    assert obj.components[0].mole_fraction == original_fraction
    data["components"][0]["mole_fraction"] += 1e-6
    assert "composition_error" in codes(data)


@pytest.mark.parametrize("mutation", ["coord_id", "gas_id", "gas_version", "missing", "duplicate", "two_coord", "duplicate_other"])
def test_traceability(data, mutation):
    records = data["source_data_versions"]
    if mutation == "coord_id":
        records[0]["record_id"] = "wrong"
    elif mutation == "gas_id":
        records[1]["record_id"] = "wrong"
    elif mutation == "gas_version":
        records[1]["version"] = "wrong"
    elif mutation == "missing":
        records[1]["source_type"] = "other"
    elif mutation == "duplicate":
        records.append(dict(records[1]))
    elif mutation == "two_coord":
        records.append({"source_type": "coordinate_system", "record_id": "other", "version": "1"})
    else:
        records.extend([{"source_type": "weather", "record_id": "w", "version": "1"}] * 2)
    assert "traceability_error" in codes(data)


@pytest.mark.parametrize("stamp", ["2026-01-01", "invalid", "2099-01-01T00:00:00+00:00", ""])
def test_audit_timestamp(data, stamp):
    data["validated_at"] = stamp
    assert validate_input(data).errors


def test_independent_density_reference_and_doc_example(data):
    result = derive_regime_assessment(data["components"], data["ambient_temperature_k"], data["ambient_pressure_pa"])
    reference = independent_regime(data)
    for field in ("mixture_molar_mass_kg_mol", "source_density_kg_m3", "air_density_kg_m3", "density_ratio"):
        assert getattr(result, field) == pytest.approx(reference[field], rel=1e-12, abs=1e-12)
        assert getattr(result, field) == pytest.approx(data["regime_assessment"][field], rel=1e-12, abs=1e-12)
    assert result.dry_air_molar_mass_kg_mol == 0.02896546
    assert result.gas_constant_j_mol_k == 8.31446261815324


@pytest.mark.parametrize("mass,classification,allowed", [(0.02, "light_gas", True), (0.02896546, "neutral_gas", True), (0.04, "heavy_gas_not_applicable", False), (math.nextafter(0.02896546, math.inf), "heavy_gas_not_applicable", False), (math.nextafter(0.02896546, 0), "light_gas", True)])
def test_density_boundaries(data, mass, classification, allowed):
    set_molar_mass(data, mass)
    report = validate_input(data)
    assert (not report.errors) is allowed
    result = derive_regime_assessment(data["components"], 298.15, 101325)
    assert result.regime_classification == classification
    if classification == "neutral_gas":
        assert result.density_ratio == 1
        assert LIGHT not in {w.code for w in report.warnings}
    if not allowed:
        assert any("DEGADIS" in e.suggested_action for e in report.errors)


def test_light_warning_must_be_confirmed_and_persists(data):
    data["confirmed_warning_codes"] = []
    report = validate_input(data)
    assert "warning_confirmation_required" in {e.code for e in report.errors}
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot(**data)
    data["confirmed_warning_codes"] = [LIGHT]
    obj = GaussianPuffInputSnapshot(**data)
    report = obj.validation_report()
    warning = next(w for w in report.warnings if w.code == LIGHT)
    assert warning.requires_confirmation is True
    assert warning.field == "regime_assessment.density_ratio"
    assert report.confirmed_warning_codes == (LIGHT,)
    assert obj.regime_assessment.assessment_warning_codes == (LIGHT,)


@pytest.mark.parametrize("confirm", [[LIGHT, LIGHT], [LIGHT, "unknown"], [LIGHT, "low_wind_warning"], [True], "light_gas_buoyancy_not_modeled"])
def test_bad_confirmations(data, confirm):
    data["confirmed_warning_codes"] = confirm
    assert validate_input(data).errors


@pytest.mark.parametrize("field", ["mixture_molar_mass_kg_mol", "source_density_kg_m3", "air_density_kg_m3", "density_ratio"])
def test_every_derived_float_recomputed(data, field):
    data["regime_assessment"][field] *= 1.01
    assert "regime_assessment_error" in codes(data)


@pytest.mark.parametrize("field,value", [("gas_constant_j_mol_k", 8.314), ("dry_air_molar_mass_kg_mol", 0.029), ("reference_temperature_K", 300), ("reference_pressure_pa", 101000), ("property_model_version", "other"), ("regime_classification", "neutral_gas"), ("assessment_warning_codes", [])])
def test_regime_constants_states_and_codes(data, field, value):
    data["regime_assessment"][field] = value
    assert validate_input(data).errors


@pytest.mark.parametrize("multiplier,allowed", [(0.25, True), (4, False)])
def test_regime_tolerance(data, multiplier, allowed):
    ref = independent_regime(data)["source_density_kg_m3"]
    data["regime_assessment"]["source_density_kg_m3"] = ref + multiplier * (1e-12 + 1e-12 * abs(ref))
    assert (not validate_input(data).errors) is allowed


def test_density_ratio_screen_uses_actual_components_not_claim(data):
    # Keep forged light-gas assessment while supplying a genuinely heavier vector.
    data["components"] = [{"component_id": "heavy", "component_name": "诊断", "mole_fraction": 1, "molar_mass_kg_mol": 0.04}]
    assert {"model_not_applicable", "regime_assessment_error"} <= codes(data)


@pytest.mark.parametrize("temperature,pressure", [(1e-320, 1e308), (1e308, 1e-300)])
def test_nonfinite_or_underflow_derived_properties(data, temperature, pressure):
    data.update(ambient_temperature_k=temperature, ambient_pressure_pa=pressure)
    assert "regime_assessment_error" in codes(data)


def test_multiple_errors_and_partial_previews(data):
    data.update(release_rate_kg_s=-1, ambient_temperature_k=-10, grid_dx_m=-1,
                release_start_time_s=700, scenario_version=True)
    report = validate_input(data)
    fields = {e.field for e in report.errors}
    assert {"release_rate_kg_s", "ambient_temperature_k", "grid_dx_m", "scenario_version"} <= fields
    assert any(e.code == "time_order_error" for e in report.errors)
    assert report.derived_preview.estimated_grid_nx is None
    assert report.derived_preview.estimated_grid_ny == 21
    assert report.derived_preview.estimated_grid_points is None
    assert report.derived_preview.evaluation_height_count == 2
    assert report.derived_preview.fixed_receptor_count == 1


def test_normalization_does_not_mutate_caller(data):
    data["components"].reverse()
    data["source_data_versions"].reverse()
    data["fixed_receptors"].append({"receptor_id": "A", "global_x_m": 1, "global_y_m": 2, "evaluation_height_m": 0})
    original = copy.deepcopy(data)
    obj = GaussianPuffInputSnapshot(**data)
    assert obj.components[0].component_id == "CH4"
    assert obj.source_data_versions[0].source_type == "coordinate_system"
    assert obj.fixed_receptors[0].receptor_id == "A"
    assert data == original
    assert obj.to_json() == GaussianPuffInputSnapshot(**original).to_json()


def test_deep_immutability(data):
    obj = GaussianPuffInputSnapshot(**data)
    with pytest.raises(ValidationError):
        obj.release_rate_kg_s = 3
    with pytest.raises(ValidationError):
        obj.components[0].mole_fraction = 0.1
    with pytest.raises(TypeError):
        obj.eval_heights_m[0] = 3
    with pytest.raises(AttributeError):
        obj.source_data_versions.append(None)
    assert copy.copy(obj) == copy.deepcopy(obj) == obj


@pytest.mark.parametrize("method", ["model_copy", "copy", "model_construct", "construct"])
def test_copy_and_unchecked_construction_closed(data, method):
    obj = GaussianPuffInputSnapshot(**data)
    with pytest.raises(ValidationError):
        if method in {"model_copy", "copy"}:
            getattr(obj, method)(update={"release_rate_kg_s": True})
        else:
            data["release_rate_kg_s"] = True
            getattr(GaussianPuffInputSnapshot, method)(**data)


def test_nested_copy_and_revalidation_of_tampered_instance(data):
    obj = GaussianPuffInputSnapshot(**data)
    with pytest.raises(ValidationError):
        obj.regime_assessment.model_copy(update={"density_ratio": "0.5"})
    object.__setattr__(obj.components[0], "mole_fraction", "0.95")
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot.model_validate(obj)
    with pytest.raises(ValidationError):
        obj.to_json()


@pytest.mark.parametrize("options", [{"strict": False}, {"extra": "ignore"}, {"extra": "allow"}, {"from_attributes": True}])
def test_no_relaxed_validate_switch(data, options):
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot.model_validate(data, **options)


@pytest.mark.parametrize("bad", ["true", "false", "0", "1", 0, 1, 0.0, 1.0, None, [], (), {}, set(), np.bool_(True)])
def test_strict_boolean_primitive_for_all_models(bad):
    class BooleanProbe(StrictInputModel):
        value: StrictBoolean
    with pytest.raises(ValidationError):
        BooleanProbe(value=bad)
    assert BooleanProbe(value=True).value is True
    assert BooleanProbe(value=False).value is False


@pytest.mark.parametrize("name", list(DerivedPreview.model_fields)[:10])
@pytest.mark.parametrize("bad", [True, "1", 1.0, float("nan"), float("inf"), -1])
def test_preview_strict_counts(name, bad):
    with pytest.raises(ValidationError):
        DerivedPreview(**{name: bad})


def test_preview_relationships_and_unconfigured_policy():
    with pytest.raises(ValidationError):
        DerivedPreview(estimated_grid_nx=4, estimated_grid_ny=2, estimated_grid_points=7)
    with pytest.raises(ValidationError):
        DerivedPreview(resource_budget_status="pass")
    assert DerivedPreview().resource_budget_status == "not_configured"


def test_validation_report_structure_roundtrip(data):
    report = validate_input(data)
    assert set(report.model_dump()) == {"errors", "warnings", "confirmed_warning_codes", "derived_preview"}
    assert set(report.warnings[0].model_dump()) == {"code", "field", "message", "severity", "suggested_action"}
    assert ValidationReport.model_validate_json(report.to_json()) == report
    with pytest.raises(ValidationError):
        report.model_copy(update={"confirmed_warning_codes": ["untriggered"]})


def test_json_utf8_file_roundtrip_and_no_overwrite(data, tmp_path):
    obj = GaussianPuffInputSnapshot(**data)
    file = tmp_path / "中文输入.json"
    write_snapshot_json(obj, file)
    assert "甲烷" in file.read_text(encoding="utf-8")
    assert load_snapshot_json(file) == obj
    with pytest.raises(FileExistsError):
        write_snapshot_json(obj, file)


@pytest.mark.parametrize("raw", ['{"x":NaN}', '{"x":Infinity}', '{"x":1,"x":2}', '[]', 'null', '{', b'\xff'])
def test_malformed_json(raw):
    with pytest.raises(ValidationError):
        GaussianPuffInputSnapshot.model_validate_json(raw)


def test_json_missing_path_structured_failure(tmp_path):
    with pytest.raises(ValidationError):
        load_snapshot_json(tmp_path / "missing.json")


def test_missing_fields_are_all_reported(data):
    for key in ("snapshot_id", "release_rate_kg_s", "coordinate_system"):
        del data[key]
    assert {"snapshot_id", "release_rate_kg_s", "coordinate_system"} <= {e.field for e in validate_input(data).errors}


@pytest.mark.parametrize("field", ["mixture_molar_mass_kg_mol", "dry_air_molar_mass_kg_mol", "gas_constant_j_mol_k", "reference_temperature_K", "reference_pressure_pa", "source_density_kg_m3", "air_density_kg_m3", "density_ratio"])
@pytest.mark.parametrize("bad", [True, "1.0", float("nan"), float("inf"), -float("inf"), 0])
def test_all_regime_numbers_strict(data, field, bad):
    data["regime_assessment"][field] = bad
    assert validate_input(data).errors
    with pytest.raises(ValidationError):
        RegimeAssessment(**data["regime_assessment"])


@pytest.mark.parametrize("field", ["output_times_s", "eval_heights_m", "components", "source_data_versions", "fixed_receptors", "confirmed_warning_codes"])
def test_collections_reject_nonarrays(data, field):
    data[field] = {"not": "an array"}
    assert validate_input(data).errors


@pytest.mark.parametrize("method", ["direct", "dict", "json", "copy"])
def test_warning_gate_all_entry_paths(data, method):
    obj = GaussianPuffInputSnapshot(**data)
    data["confirmed_warning_codes"] = []
    with pytest.raises(ValidationError):
        if method == "direct":
            GaussianPuffInputSnapshot(**data)
        elif method == "dict":
            GaussianPuffInputSnapshot.model_validate(data)
        elif method == "json":
            GaussianPuffInputSnapshot.model_validate_json(json.dumps(data))
        else:
            obj.model_copy(update={"confirmed_warning_codes": []})


def test_structured_report_cannot_hide_warning_block(data):
    data["confirmed_warning_codes"] = []
    report = validate_input(data)
    with pytest.raises(ValidationError):
        report.model_copy(update={"errors": []})


def test_gas_density_scales_with_absolute_pressure_at_fixed_temperature(data):
    first = derive_regime_assessment(data["components"], 298.15, 101325)
    second = derive_regime_assessment(data["components"], 298.15, 202650)
    assert second.source_density_kg_m3 == pytest.approx(2 * first.source_density_kg_m3, rel=1e-14)
    assert second.air_density_kg_m3 == pytest.approx(2 * first.air_density_kg_m3, rel=1e-14)
    assert second.density_ratio == first.density_ratio
    expected = independent_regime({**data, "ambient_pressure_pa": 202650})
    assert second.source_density_kg_m3 == pytest.approx(expected["source_density_kg_m3"], rel=1e-14)


def test_derive_rejects_invalid_sources_independently(data):
    with pytest.raises(ValidationError):
        derive_regime_assessment(data["components"], True, 101325)
    with pytest.raises(ValidationError):
        derive_regime_assessment(data["components"], 298.15, "101325")
    data["components"][0]["mole_fraction"] = 0.5
    with pytest.raises(ValidationError):
        derive_regime_assessment(data["components"], 298.15, 101325)


@pytest.mark.parametrize("update", [{"extra": 1}, {"components": [{"component_id": "bad"}]}, {"regime_assessment": {"density_ratio": 0.5}}, {"scenario_version": True}])
def test_copy_cannot_insert_extra_or_incomplete_nested(data, update):
    obj = GaussianPuffInputSnapshot(**data)
    with pytest.raises(ValidationError):
        obj.model_copy(update=update, deep=True)


def test_array_input_is_copied_before_freezing(data):
    obj = GaussianPuffInputSnapshot(**data)
    data["components"][0]["mole_fraction"] = 0
    data["eval_heights_m"].append(20)
    assert obj.components[0].mole_fraction == 0.95
    assert obj.eval_heights_m == (0, 1.5)


def test_json_boolean_numbers_rejected_consistently(data):
    for field in NUMERIC_FIELDS:
        trial = {**data, field: True}
        with pytest.raises(ValidationError):
            GaussianPuffInputSnapshot.model_validate_json(json.dumps(trial))


def test_all_non_snapshot_structures_are_frozen_and_forbid_extra(data):
    report = validate_input(data)
    for obj in (report, report.warnings[0], report.derived_preview):
        with pytest.raises(ValidationError):
            obj.model_copy(update={"extra": 1})
        field = next(iter(type(obj).model_fields))
        with pytest.raises(ValidationError):
            setattr(obj, field, getattr(obj, field))
