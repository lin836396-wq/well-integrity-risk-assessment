"""Independent checks for the 03C V0.3 finite-duration plume input prototype."""
from __future__ import annotations

import copy
import dataclasses
import json
import math
from decimal import Decimal, localcontext
from pathlib import Path

import numpy as np
import pytest
from pydantic import TypeAdapter, ValidationError

from contracts.gaussian_transient_plume_input import (
    CoordinateSystem,
    FixedReceptor,
    GasComponent,
    GaussianTransientPlumeInputSnapshot,
    RegimeAssessment,
    SourceDataVersion,
    derive_output_times,
    derive_regime_assessment,
    load_snapshot_json,
    near_source_warning_for_point,
    validate_input,
    write_snapshot_json,
)
from contracts.gaussian_transient_plume_validation import (
    DerivedPreview,
    StrictBoolean,
    StrictInputModel,
    ValidationIssue,
    ValidationReport,
)

DATA_DIR = Path(__file__).parent / "data"
FIXTURE = DATA_DIR / "gaussian_transient_plume_doc_v03.json"
OLD_PUFF = DATA_DIR / "gaussian_transient_plume_invalid_old_puff.json"
LONGITUDINAL = "longitudinal_dispersion_not_modeled"
LIGHT = "light_gas_buoyancy_not_modeled"

TOP_LEVEL_FIELDS = {
    "snapshot_id", "input_schema_version", "model_version", "scenario_id",
    "scenario_version", "validated_at", "source_data_versions",
    "release_start_time_s", "release_end_time_s", "calculation_end_time_s",
    "output_interval_s", "explicit_output_times_s", "release_rate_kg_s",
    "source_x_m", "source_y_m", "source_height_m", "source_geometry",
    "wind_x_m_s", "wind_y_m_s", "wind_reference_height_m", "stability_class",
    "surface_category", "ambient_temperature_k", "ambient_pressure_pa",
    "regime_assessment", "gas_mixture_id", "gas_mixture_version", "components",
    "coordinate_system", "domain_x_min_m", "domain_x_max_m", "domain_y_min_m",
    "domain_y_max_m", "grid_dx_m", "grid_dy_m", "eval_heights_m",
    "fixed_receptors", "confirmed_warning_codes",
}
PREVIEW_FIELDS = {
    "estimated_grid_nx", "estimated_grid_ny", "estimated_grid_points",
    "evaluation_height_count", "fixed_receptor_count",
    "estimated_output_time_count", "estimated_streaming_working_set_bytes",
    "estimated_output_bytes", "resource_policy_version", "resource_budget_status",
    "component_count", "unit_count", "selected_matrix_variable_count",
    "estimated_output_frames", "estimated_matrix_count",
    "estimated_long_table_records", "estimated_full_storage_memory_bytes",
    "estimated_receptor_records", "estimated_coordinate_matrix_count",
}
NUMERIC_FIELDS = [
    "release_start_time_s", "release_end_time_s", "calculation_end_time_s",
    "output_interval_s", "release_rate_kg_s", "source_x_m", "source_y_m",
    "source_height_m", "wind_x_m_s", "wind_y_m_s", "wind_reference_height_m",
    "ambient_temperature_k", "ambient_pressure_pa", "domain_x_min_m",
    "domain_x_max_m", "domain_y_min_m", "domain_y_max_m", "grid_dx_m", "grid_dy_m",
]


@pytest.fixture
def data():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def independent_regime(payload):
    with localcontext() as context:
        context.prec = 60
        molar_mass = sum(
            Decimal(str(item["mole_fraction"])) * Decimal(str(item["molar_mass_kg_mol"]))
            for item in payload["components"]
        )
        air = Decimal("0.02896546")
        gas_constant = Decimal("8.31446261815324")
        temperature = Decimal(str(payload["ambient_temperature_k"]))
        pressure = Decimal(str(payload["ambient_pressure_pa"]))
        ratio = molar_mass / air
        classification = (
            "light_gas" if ratio < 1 else
            "heavy_gas_not_applicable" if ratio > 1 else "neutral_gas"
        )
        return {
            "property_model_version": "ideal_gas_same_reference_state_v1.0",
            "mixture_molar_mass_kg_mol": float(molar_mass),
            "dry_air_molar_mass_kg_mol": float(air),
            "gas_constant_j_mol_k": float(gas_constant),
            "reference_temperature_K": float(temperature),
            "reference_pressure_pa": float(pressure),
            "source_density_kg_m3": float(pressure * molar_mass / (gas_constant * temperature)),
            "air_density_kg_m3": float(pressure * air / (gas_constant * temperature)),
            "density_ratio": float(ratio),
            "regime_classification": classification,
            "assessment_warning_codes": [LIGHT] if ratio < 1 else [],
        }


def set_molar_mass(payload, mass):
    payload["components"] = [{
        "component_id": "reference", "component_name": "独立边界向量",
        "mole_fraction": 1.0, "molar_mass_kg_mol": mass,
    }]
    payload["regime_assessment"] = independent_regime(payload)
    payload["confirmed_warning_codes"] = [LONGITUDINAL]
    if payload["regime_assessment"]["regime_classification"] == "light_gas":
        payload["confirmed_warning_codes"].append(LIGHT)


def error_codes(payload):
    return {item.code for item in validate_input(payload).errors}


def test_exact_68_snapshot_and_28_non_snapshot_fields(data):
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    assert set(GaussianTransientPlumeInputSnapshot.model_fields) == TOP_LEVEL_FIELDS
    assert len(TOP_LEVEL_FIELDS) == 38
    nested = sum(len(model.model_fields) for model in (
        CoordinateSystem, GasComponent, SourceDataVersion, FixedReceptor, RegimeAssessment
    ))
    assert nested == 30
    assert len(TOP_LEVEL_FIELDS) + nested == 68
    assert set(DerivedPreview.model_fields) == PREVIEW_FIELDS
    assert len(PREVIEW_FIELDS) == 19
    assert len(ValidationIssue.model_fields) + len(ValidationReport.model_fields) + len(PREVIEW_FIELDS) == 28
    assert set(snapshot.model_dump()) == set(data)
    assert snapshot.input_schema_version == "gaussian_transient_plume_input_v0.1"
    assert snapshot.model_version == "gaussian_transient_plume_v0.1"


def test_removed_and_outer_fields_are_not_in_contract():
    forbidden = {
        "puff_release_interval_s", "puff_count", "active_puff_count", "sigma_x",
        "sigma_x_method", "longitudinal_dispersion_parameter",
        "estimated_puff_count", "estimated_contribution_count", "calculation_mode",
    }
    assert not forbidden & set(GaussianTransientPlumeInputSnapshot.model_fields)
    assert not forbidden & set(DerivedPreview.model_fields)


@pytest.mark.parametrize("entry", [
    "direct", "dict", "from_dict", "json", "bytes", "construct", "strings", "adapter",
])
def test_public_entry_paths_have_same_strict_semantics(data, entry):
    loaders = {
        "direct": lambda value: GaussianTransientPlumeInputSnapshot(**value),
        "dict": lambda value: GaussianTransientPlumeInputSnapshot.model_validate(value),
        "from_dict": lambda value: GaussianTransientPlumeInputSnapshot.from_dict(value),
        "json": lambda value: GaussianTransientPlumeInputSnapshot.model_validate_json(json.dumps(value)),
        "bytes": lambda value: GaussianTransientPlumeInputSnapshot.model_validate_json(json.dumps(value).encode()),
        "construct": lambda value: GaussianTransientPlumeInputSnapshot.model_construct(**value),
        "strings": lambda value: GaussianTransientPlumeInputSnapshot.model_validate_strings(value),
        "adapter": lambda value: TypeAdapter(GaussianTransientPlumeInputSnapshot).validate_python(value),
    }
    assert loaders[entry](data).snapshot_id == data["snapshot_id"]
    data["release_rate_kg_s"] = "1.0"
    with pytest.raises(ValidationError):
        loaders[entry](data)


@pytest.mark.parametrize("field", NUMERIC_FIELDS)
@pytest.mark.parametrize("bad", [True, "1.0", float("nan"), float("inf"), -float("inf")])
def test_every_top_level_number_rejects_dangerous_types(data, field, bad):
    data[field] = bad
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot(**data)
    assert validate_input(data).errors


@pytest.mark.parametrize("bad", [True, False, "1", 1.0, None, np.int64(1)])
def test_integer_is_strict(data, bad):
    data["scenario_version"] = bad
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot(**data)


@pytest.mark.parametrize("bad", [
    "true", "false", 0, 1, 0.0, 1.0, None, [], (), {}, set(), np.bool_(True),
])
def test_boolean_primitive_is_native_bool_only(bad):
    class BooleanProbe(StrictInputModel):
        value: StrictBoolean
    with pytest.raises(ValidationError):
        BooleanProbe(value=bad)
    assert BooleanProbe(value=True).value is True
    assert BooleanProbe(value=False).value is False


@pytest.mark.parametrize("extra", [
    "puff_release_interval_s", "sigma_x_method", "puff_count", "active_puff_count",
    "calculation_mode", "release_stop_time_s", "output_times_s", "errors", "derived_preview",
])
def test_unknown_old_and_outer_fields_fail_closed(data, extra):
    data[extra] = 1
    assert "input_error" in error_codes(data)
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot.model_validate_json(json.dumps(data))


def test_old_puff_json_cannot_be_silently_reinterpreted():
    with pytest.raises(ValidationError) as caught:
        GaussianTransientPlumeInputSnapshot.model_validate_json(OLD_PUFF.read_bytes())
    locations = {".".join(map(str, item["loc"])) for item in caught.value.errors()}
    assert "puff_release_interval_s" in locations
    assert "sigma_x_method" in locations
    assert "calculation_mode" in locations


@pytest.mark.parametrize("field", ["coordinate_system", "regime_assessment"])
def test_nested_object_extra_fails(data, field):
    data[field]["extra"] = 1
    assert validate_input(data).errors


@pytest.mark.parametrize("field", ["components", "source_data_versions", "fixed_receptors"])
def test_nested_array_object_extra_fails(data, field):
    data[field][0]["extra"] = 1
    assert validate_input(data).errors


def test_nested_direct_construction_is_strict(data):
    with pytest.raises(ValidationError):
        GasComponent(**{**data["components"][0], "mole_fraction": "0.95"})
    with pytest.raises(ValidationError):
        FixedReceptor(**{**data["fixed_receptors"][0], "global_x_m": True})
    with pytest.raises(ValidationError):
        CoordinateSystem(**{**data["coordinate_system"], "extra": 1})


def test_deep_immutability_and_copy_revalidation(data):
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    with pytest.raises(ValidationError):
        snapshot.release_rate_kg_s = 2
    with pytest.raises(ValidationError):
        snapshot.components[0].mole_fraction = 0.5
    with pytest.raises(TypeError):
        snapshot.eval_heights_m[0] = 2
    with pytest.raises(ValidationError):
        snapshot.model_copy(update={"release_rate_kg_s": True})
    with pytest.raises(ValidationError):
        snapshot.model_copy(update={"extra": 1})
    with pytest.raises(TypeError):
        dataclasses.replace(snapshot, release_rate_kg_s=2)
    assert copy.copy(snapshot) == copy.deepcopy(snapshot) == snapshot


def test_tampered_nested_instance_is_revalidated(data):
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    object.__setattr__(snapshot.components[0], "mole_fraction", "0.95")
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot.model_validate(snapshot)
    with pytest.raises(ValidationError):
        snapshot.to_json()


@pytest.mark.parametrize("times", [
    (0, 0, 1), (2, 1, 3), (0, 2, 1), (-1, 1, 2),
])
def test_release_time_order(data, times):
    for key, value in zip((
        "release_start_time_s", "release_end_time_s", "calculation_end_time_s"
    ), times):
        data[key] = value
    assert error_codes(data) & {"time_order_error", "range_error"}


@pytest.mark.parametrize("times", [
    [], None, [0, 0], [2, 1], [-1, 1], [1201], [True], ["1"],
])
def test_explicit_output_times_strict(data, times):
    data["explicit_output_times_s"] = times
    assert validate_input(data).errors


def test_explicit_output_times_are_authoritative(data):
    data["explicit_output_times_s"] = [7, 11, 77]
    data["output_interval_s"] = 0.1
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    assert derive_output_times(snapshot) == (7.0, 11.0, 77.0)
    assert snapshot.validation_report().derived_preview.estimated_output_time_count == 3


def test_default_output_axis_decimal_and_exact_end(data):
    data.pop("explicit_output_times_s")
    data.update(release_start_time_s=0, release_end_time_s=0.2,
                calculation_end_time_s=0.3, output_interval_s=0.1)
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    assert derive_output_times(snapshot) == (0.0, 0.1, 0.2, 0.3)
    data.update(calculation_end_time_s=1.0, release_end_time_s=0.7, output_interval_s=0.3)
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    assert derive_output_times(snapshot) == (0.0, 0.3, 0.6, 0.9, 1.0)


def test_output_interval_is_not_release_discretization(data):
    first = GaussianTransientPlumeInputSnapshot(**data)
    data["output_interval_s"] = 7.0
    second = GaussianTransientPlumeInputSnapshot(**data)
    assert first.release_rate_kg_s == second.release_rate_kg_s
    assert not hasattr(first, "puff_release_interval_s")
    assert derive_output_times(first) == derive_output_times(second)  # explicit list wins


@pytest.mark.parametrize("bounds", [
    (0, 0.3, 0.1, 4), (0, 1, 0.3, 4), (-0.3, 0.3, 0.1, 7),
])
def test_deterministic_grid_preview(data, bounds):
    lo, hi, step, count = bounds
    data.update(domain_x_min_m=lo, domain_x_max_m=hi, grid_dx_m=step,
                source_x_m=lo)
    report = validate_input(data)
    assert not report.errors
    assert report.derived_preview.estimated_grid_nx == count


@pytest.mark.parametrize("heights", [[], [0, 0], [-1], [True], ["0"], None, {0, 1}])
def test_evaluation_heights(data, heights):
    data["eval_heights_m"] = heights
    assert validate_input(data).errors


def test_safe_preview_fields_and_uncomputed_resource_values(data):
    report = validate_input(data)
    preview = report.derived_preview
    assert preview.estimated_grid_nx == 45
    assert preview.estimated_grid_ny == 21
    assert preview.estimated_grid_points == 945
    assert preview.evaluation_height_count == 2
    assert preview.fixed_receptor_count == 1
    assert preview.estimated_output_time_count == 4
    assert preview.component_count == 2
    assert preview.estimated_output_frames == 8
    assert preview.resource_budget_status == "not_configured"
    for field in (
        "estimated_streaming_working_set_bytes", "estimated_output_bytes",
        "resource_policy_version", "unit_count", "selected_matrix_variable_count",
        "estimated_matrix_count", "estimated_long_table_records",
        "estimated_full_storage_memory_bytes", "estimated_receptor_records",
        "estimated_coordinate_matrix_count",
    ):
        assert getattr(preview, field) is None


def test_partial_preview_survives_independent_errors(data):
    data.update(release_rate_kg_s=-1, ambient_temperature_k=-1, grid_dx_m=-1,
                scenario_version=True)
    report = validate_input(data)
    assert len(report.errors) >= 4
    assert report.derived_preview.estimated_grid_nx is None
    assert report.derived_preview.estimated_grid_ny == 21
    assert report.derived_preview.evaluation_height_count == 2
    assert report.derived_preview.fixed_receptor_count == 1
    assert report.derived_preview.component_count == 2


@pytest.mark.parametrize("mutation", [
    "duplicate", "sum", "negative", "mass_zero", "mass_nan", "empty",
])
def test_composition_validation(data, mutation):
    if mutation == "duplicate":
        data["components"][1]["component_id"] = "CH4"
    elif mutation == "sum":
        data["components"][0]["mole_fraction"] = 0.8
    elif mutation == "negative":
        data["components"][0]["mole_fraction"] = -0.1
    elif mutation == "mass_zero":
        data["components"][0]["molar_mass_kg_mol"] = 0
    elif mutation == "mass_nan":
        data["components"][0]["molar_mass_kg_mol"] = float("nan")
    else:
        data["components"] = []
    expected = "input_error" if mutation == "mass_nan" else "composition_error"
    assert expected in error_codes(data)


def test_defensive_regime_reference_is_independent(data):
    expected = independent_regime(data)
    actual = derive_regime_assessment(
        data["components"], data["ambient_temperature_k"], data["ambient_pressure_pa"]
    )
    for field in (
        "mixture_molar_mass_kg_mol", "source_density_kg_m3", "air_density_kg_m3",
        "density_ratio",
    ):
        assert getattr(actual, field) == pytest.approx(expected[field], rel=1e-12, abs=1e-12)
    assert actual.gas_constant_j_mol_k == 8.31446261815324


@pytest.mark.parametrize("mass,classification,allowed", [
    (0.02, "light_gas", True),
    (0.02896546, "neutral_gas", True),
    (0.04, "heavy_gas_not_applicable", False),
    (math.nextafter(0.02896546, math.inf), "heavy_gas_not_applicable", False),
    (math.nextafter(0.02896546, 0.0), "light_gas", True),
])
def test_density_ratio_boundaries_use_unrounded_value(data, mass, classification, allowed):
    set_molar_mass(data, mass)
    report = validate_input(data)
    assert (not report.errors) is allowed
    assert derive_regime_assessment(data["components"], 298.15, 101325).regime_classification == classification


@pytest.mark.parametrize("field", [
    "mixture_molar_mass_kg_mol", "source_density_kg_m3", "air_density_kg_m3",
    "density_ratio", "reference_temperature_K", "reference_pressure_pa",
])
def test_every_regime_value_is_defensively_recomputed(data, field):
    data["regime_assessment"][field] *= 1.01
    assert "regime_assessment_error" in error_codes(data)


@pytest.mark.parametrize("mutation", [
    "coord_id", "gas_id", "gas_version", "missing", "duplicate", "two_coord",
])
def test_traceability_cross_checks(data, mutation):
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
    else:
        records.append({"source_type": "coordinate_system", "record_id": "other", "version": "1"})
    assert "traceability_error" in error_codes(data)


def test_longitudinal_warning_is_unique_fixed_and_mandatory(data):
    data["confirmed_warning_codes"].remove(LONGITUDINAL)
    report = validate_input(data)
    warnings = [item for item in report.warnings if item.code == LONGITUDINAL]
    assert len(warnings) == 1
    assert warnings[0].severity == "warning"
    assert warnings[0].field == "model_version"
    assert warnings[0].requires_confirmation is True
    assert "warning_confirmation_required" in {item.code for item in report.errors}
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot(**data)


@pytest.mark.parametrize("entry", ["direct", "dict", "json", "copy"])
def test_longitudinal_warning_cannot_be_bypassed(data, entry):
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    data["confirmed_warning_codes"].remove(LONGITUDINAL)
    with pytest.raises(ValidationError):
        if entry == "direct":
            GaussianTransientPlumeInputSnapshot(**data)
        elif entry == "dict":
            GaussianTransientPlumeInputSnapshot.model_validate(data)
        elif entry == "json":
            GaussianTransientPlumeInputSnapshot.model_validate_json(json.dumps(data))
        else:
            snapshot.model_copy(update={"confirmed_warning_codes": [LIGHT]})


@pytest.mark.parametrize("speed,confirmed,allowed", [
    (0.0, False, False), (0.3, False, False), (0.3, True, True),
    (0.5, False, True), (2.0, False, True),
])
def test_low_wind_confirmation(data, speed, confirmed, allowed):
    data["wind_x_m_s"] = speed
    if confirmed:
        data["confirmed_warning_codes"].append("low_wind_warning")
    report = validate_input(data)
    assert (not report.errors) is allowed
    assert ("low_wind_warning" in {item.code for item in report.warnings}) is (0 < speed < 0.5)


def test_near_source_warning_is_point_level_and_does_not_require_confirmation(data):
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    warning = near_source_warning_for_point(snapshot, 50.0, 0.0)
    assert warning is not None
    assert warning.code == "near_source_warning"
    assert warning.severity == "warning"
    assert warning.requires_confirmation is False
    assert near_source_warning_for_point(snapshot, 0.0, 0.0) is None
    assert near_source_warning_for_point(snapshot, 100.0, 0.0) is None
    assert near_source_warning_for_point(snapshot, -1.0, 0.0) is None


def test_multiple_errors_are_aggregated(data):
    data.update(release_rate_kg_s=-1, output_interval_s=0, source_x_m=5000,
                grid_dx_m=-1, stability_class="G")
    report = validate_input(data)
    assert {
        "release_rate_error", "time_step_error", "source_outside_domain",
        "grid_definition_error", "enum_error",
    } <= {item.code for item in report.errors}


def test_non_object_validation_still_returns_structured_report():
    report = validate_input([])
    assert {item.code for item in report.errors} == {
        "input_error", "warning_confirmation_required"
    }
    assert {item.code for item in report.warnings} == {LONGITUDINAL}


def test_known_warning_severity_is_fixed():
    with pytest.raises(ValidationError):
        ValidationIssue(code=LONGITUDINAL, field="model_version", message="x",
                        severity="error", suggested_action="x")


def test_normalization_sorts_without_mutating_caller(data):
    data["components"].reverse()
    data["source_data_versions"].reverse()
    data["fixed_receptors"].append({
        "receptor_id": "A", "global_x_m": 1, "global_y_m": 2,
        "evaluation_height_m": 0,
    })
    original = copy.deepcopy(data)
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    assert snapshot.components[0].component_id == "CH4"
    assert snapshot.fixed_receptors[0].receptor_id == "A"
    assert data == original


def test_utf8_json_roundtrip_and_no_overwrite(data, tmp_path):
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    path = tmp_path / "有限持续烟羽输入.json"
    write_snapshot_json(snapshot, path)
    assert "甲烷" in path.read_text(encoding="utf-8")
    assert load_snapshot_json(path) == snapshot
    assert GaussianTransientPlumeInputSnapshot.model_validate_json(snapshot.to_json()) == snapshot
    with pytest.raises(FileExistsError):
        write_snapshot_json(snapshot, path)


@pytest.mark.parametrize("raw", [
    '{"x":NaN}', '{"x":Infinity}', '{"x":1,"x":2}', '[]', 'null', '{', b'\xff',
])
def test_malformed_or_nonfinite_json_fails(raw):
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot.model_validate_json(raw)


def test_optional_omission_is_not_explicit_null(data):
    data.pop("explicit_output_times_s")
    data.pop("fixed_receptors")
    snapshot = GaussianTransientPlumeInputSnapshot(**data)
    assert snapshot.explicit_output_times_s is None
    assert snapshot.fixed_receptors == ()
    assert "explicit_output_times_s" not in json.loads(snapshot.to_json())
    data["explicit_output_times_s"] = None
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot(**data)


def test_validation_report_is_frozen_and_cannot_hide_warning(data):
    report = validate_input(data)
    assert set(report.model_dump()) == {
        "errors", "warnings", "confirmed_warning_codes", "derived_preview"
    }
    assert set(report.warnings[0].model_dump()) == {
        "code", "field", "message", "severity", "suggested_action"
    }
    with pytest.raises(ValidationError):
        report.model_copy(update={"confirmed_warning_codes": []})
    with pytest.raises(ValidationError):
        report.derived_preview.model_copy(update={"estimated_grid_points": 1})


@pytest.mark.parametrize("options", [
    {"strict": False}, {"extra": "ignore"}, {"extra": "allow"}, {"from_attributes": True},
])
def test_relaxed_validation_switches_are_closed(data, options):
    with pytest.raises(ValidationError):
        GaussianTransientPlumeInputSnapshot.model_validate(data, **options)
