from copy import deepcopy
from dataclasses import FrozenInstanceError
from datetime import datetime
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from modules.module2_scenario import Module2ApplicationService, Module2Scenario, Module2ValidationError
from modules.module2_scenario.scenario import (
    STEADY, TRANSIENT, DEGADIS, GENERATED, SteadyParameters, TransientParameters, DegadisParameters,
)
from modules.module2_scenario.model_adapters import build_execution_options
from contracts.m3_input import M3InputSnapshot
from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput
from modules.module3_dispersion.router import TransientPlumeRunOptions, DegadisDiagnosticRunOptions

ROOT = Path(__file__).resolve().parents[4]
V34 = ROOT / '04_计算与测试结果/34_高斯有限持续烟羽资源导出与内部验收_V0.1'
V07 = ROOT / '04_计算与测试结果/07_DEGADIS项目输入生成与单气相联调_V0.1'
APP = Module2ApplicationService()
NOW = datetime.fromisoformat('2026-09-18T09:00:00+08:00')


def dynamic_raw():
    return json.loads((V34 / '验收输入快照.json').read_text(encoding='utf-8'))


def diagnostic_raw():
    return json.loads((V07 / '诊断算例项目输入.json').read_text(encoding='utf-8'))


def dynamic(**changes):
    raw = dynamic_raw()
    params = {key: value for key, value in raw.items() if key not in GENERATED}
    params.update(changes)
    return Module2Scenario(scenario_name='动态场景', scenario_id=raw['scenario_id'],
        scenario_version=raw['scenario_version'], calculation_mode=TRANSIENT,
        model_parameters=TransientParameters(values=params))


def diagnostic(**changes):
    raw = diagnostic_raw()
    raw.update(changes)
    return Module2Scenario(scenario_name='登记诊断', calculation_mode=DEGADIS,
        model_parameters=DegadisParameters(values=raw))


def rose(**changes):
    values = dict(wind_rose_dataset_id='WR1', wind_rose_dataset_version='1',
        direction_sector_id='N', direction_label='北风', wind_from_deg=0.0,
        speed_bin_id='5', speed_min_m_s=4.0, speed_max_m_s=6.0,
        representative_speed_m_s=5.0, representative_speed_method='bin_midpoint',
        occurrence_probability=0.2, stability_class='D')
    values.update(changes)
    return values


def steady(standard_data, **changes):
    return Module2Scenario(**{**standard_data, 'scenario_name':'稳态场景', **changes})


@pytest.mark.parametrize('mode', [STEADY, TRANSIENT, DEGADIS])
def test_partial_drafts_survive_utf8_save_but_cannot_run(mode, tmp_path):
    data = Module2Scenario(calculation_mode=mode)
    assert APP.status(data) == 'draft'
    APP.save(data, tmp_path / 'draft.json')
    assert APP.load(tmp_path / 'draft.json') == data
    with pytest.raises(Module2ValidationError):
        APP.create_snapshot(data)


def test_legacy_steady_flat_input_is_canonical_once(standard_data):
    data = steady(standard_data)
    encoded = json.loads(data.to_json())
    assert 'release_rate_kg_s' not in encoded
    assert 'scenario_id' not in encoded['model_parameters']['values']
    assert encoded['model_parameters']['values']['release_rate_kg_s'] == standard_data['release_rate_kg_s']
    result, _ = APP.create_snapshot(data)
    assert type(result) is M3InputSnapshot
    assert result.grid_shape == (41, 21)
    assert result.grid_shape[0] * result.grid_shape[1] == 861


def test_dynamic_projection_matches_frozen_fixture_and_generates_missing_regime():
    raw = dynamic_raw()
    data = dynamic()
    values = data.model_parameters.model_dump()['values']
    del values['regime_assessment']
    data = data.revise(model_parameters=TransientParameters(values=values))
    result, report = APP.create_snapshot(data, snapshot_id=raw['snapshot_id'],
        validated_at=datetime.fromisoformat(raw['validated_at']))
    expected = deepcopy(raw)
    expected['scenario_version'] = data.scenario_version
    assert type(result) is GaussianTransientPlumeInputSnapshot
    assert result == GaussianTransientPlumeInputSnapshot.model_validate(expected)
    assert report.can_snapshot
    assert 'calculation_mode' not in result.model_dump()


def test_dynamic_supplied_regime_is_defensively_checked():
    regime = dynamic_raw()['regime_assessment']
    regime['density_ratio'] *= 0.9
    report = APP.validate(dynamic(regime_assessment=regime))
    assert not report.can_snapshot
    assert any(e.code == 'regime_assessment_error' for e in report.errors)


def test_dynamic_requires_all_triggered_confirmations():
    data = dynamic(confirmed_warning_codes=[])
    report = APP.validate(data)
    assert not report.can_snapshot
    assert any('longitudinal_dispersion_not_modeled' in e.message for e in report.errors)
    assert APP.validate(dynamic()).can_snapshot


def test_dynamic_multiple_errors_and_safe_preview():
    report = APP.validate(dynamic(release_rate_kg_s=0, output_interval_s=-1))
    assert len(report.errors) >= 2
    assert report.derived_preview.as_dict()['estimated_grid_points'] == 289


def test_deep_immutability_and_detached_source_values(standard_data):
    data = steady(standard_data)
    original = data.to_json()
    standard_data['components'][0]['mole_fraction'] = 0.0
    assert data.to_json() == original
    with pytest.raises(TypeError):
        data.model_parameters.values['components'][0]['mole_fraction'] = 0.0
    snap, _ = APP.create_snapshot(data)
    with pytest.raises(ValidationError):
        snap.release_rate_kg_s = 3.0


def test_version_identity_history_and_explicit_source_refresh(standard_data):
    data = steady(standard_data)
    old, _ = APP.create_snapshot(data)
    old_json = old.to_json()
    updated = APP.revise(data, parameter_updates={'release_rate_kg_s': 2.0})
    assert updated.scenario_id == data.scenario_id
    assert updated.scenario_version == data.scenario_version + 1
    assert updated.created_at == data.created_at
    assert old.to_json() == old_json
    display = APP.revise(updated, scenario_name='仅改显示名称')
    assert display.scenario_version == updated.scenario_version
    assert APP.revise(display, parameter_updates={'release_rate_kg_s':2.0}).scenario_version == display.scenario_version
    versions = deepcopy(standard_data['source_data_versions'])
    for item in versions:
        if item['source_type'] == 'gas_mixture':
            item['version'] = 'V2'
    refreshed = APP.revise(data, parameter_updates={'gas_mixture_version':'V2', 'source_data_versions':versions})
    assert APP.validate(refreshed).can_snapshot
    assert old.to_json() == old_json


def test_copy_cannot_override_identity_or_insert_wrong_model(standard_data):
    data = steady(standard_data)
    with pytest.raises(ValueError):
        data.model_copy(update={'scenario_id':'other'})
    with pytest.raises(ValidationError):
        data.model_copy(update={'calculation_mode':'unknown'})
    changed = data.model_copy(update={'release_rate_kg_s':2.0})
    assert changed.scenario_version == data.scenario_version + 1
    with pytest.raises(ValidationError):
        Module2Scenario(calculation_mode=TRANSIENT, model_parameters=SteadyParameters(values={}))


def test_forged_mode_and_unknown_fields_fail_closed(standard_data):
    data = steady(standard_data)
    object.__setattr__(data, 'calculation_mode', 'unknown')
    assert not APP.validate(data).can_snapshot
    with pytest.raises(Module2ValidationError):
        APP.create_snapshot(data)
    with pytest.raises(ValidationError):
        TransientParameters(values={'puff_release_interval_s':1.0})
    with pytest.raises(ValidationError):
        DegadisParameters(values={'PFRACV':1})


def test_wind_rose_north_to_south_and_metadata_stays_outside(standard_data):
    data = steady(standard_data, wind_input_mode='wind_rose', wind_rose=rose())
    result, _ = APP.create_snapshot(data)
    assert result.wind_x_m_s == 0.0 and result.wind_y_m_s == -5.0
    assert 'wind_rose' not in result.model_dump()
    assert data.wind_rose['occurrence_probability'] == 0.2
    assert result.source_data_versions == APP.create_snapshot(steady(standard_data))[0].source_data_versions


def test_ambiguous_north_blocks_only_wind_rose(standard_data):
    standard_data['coordinate_system']['x_axis_direction'] = '项目X'
    standard_data['coordinate_system']['y_axis_direction'] = '项目Y'
    manual = steady(standard_data)
    assert APP.validate(manual).can_snapshot
    report = APP.validate(manual.revise(wind_input_mode='wind_rose', wind_rose=rose()))
    assert not report.can_snapshot
    assert any('wind_rose_coordinate_mapping' in e.field for e in report.errors)


@pytest.mark.parametrize('change', [
    {'representative_speed_method':'guess'},
    {'representative_speed_m_s':None},
    {'representative_speed_m_s':4.5},
    {'occurrence_probability':2.0},
    {'wind_from_deg':True},
    {'stability_class':'F'},
    {'representative_speed_method':'measured_mean'},
    {'representative_speed_method':'user_specified'},
])
def test_invalid_wind_rose_records_block(standard_data, change):
    assert not APP.validate(steady(standard_data, wind_input_mode='wind_rose', wind_rose=rose(**change))).can_snapshot


def test_calm_and_low_wind_rose_confirmation(standard_data):
    calm = rose(speed_min_m_s=0.0, speed_max_m_s=0.4, representative_speed_m_s=0.0,
                representative_speed_method='measured_mean', measurement_basis='registered calm record')
    data = steady(standard_data, wind_input_mode='wind_rose', wind_rose=calm)
    assert any(e.code == 'model_not_applicable' for e in APP.validate(data).errors)
    low = rose(speed_min_m_s=0.2, speed_max_m_s=0.4, representative_speed_m_s=0.3,
               representative_speed_method='user_specified', operator='tester', updated_at=NOW.isoformat())
    data = data.revise(wind_rose=low)
    assert not APP.validate(data).can_snapshot
    assert APP.validate(data.model_copy(update={'confirmed_warning_codes':['low_wind_warning']})).can_snapshot


def test_dynamic_wind_rose_uses_same_projection():
    data = dynamic()
    p = data.model_parameters.model_dump()['values']
    p['coordinate_system']['x_axis_direction'] = '正东方向'
    p['coordinate_system']['y_axis_direction'] = '正北方向'
    data = data.revise(model_parameters={'values':p}, wind_input_mode='wind_rose', wind_rose=rose(stability_class=p['stability_class']))
    snap, _ = APP.create_snapshot(data)
    assert (snap.wind_x_m_s, snap.wind_y_m_s) == (0.0, -5.0)


def test_diagnostic_fixed_fixture_and_immutable_input():
    snap, report = APP.create_snapshot(diagnostic())
    assert type(snap) is DiagnosticProjectInput and report.can_snapshot
    assert report.derived_preview.as_dict()['applicability_status'] == 'eligible'
    assert snap.to_dict() == DiagnosticProjectInput.from_dict(diagnostic_raw()).to_dict()
    with pytest.raises(FrozenInstanceError):
        snap.diagnostic_only = False


@pytest.mark.parametrize('change,code', [
    ({'diagnostic_only':False}, 'display_grid_required'),
    ({'diagnostic_only':'true'}, 'input_error'),
    ({'contains_condensate':True}, 'single_gas_phase_required'),
    ({'components':[{'component_id':'C2H6','mole_fraction':1.0}]}, 'component_property_unverified'),
    ({'components':[{'component_id':'CH4','mole_fraction':'0.2'},{'component_id':'H2S','mole_fraction':0.8}]}, 'input_error'),
])
def test_degadis_basic_input_restrictions_cannot_be_bypassed(change, code):
    report = APP.validate(diagnostic(**change))
    assert not report.can_snapshot
    assert code in {e.code for e in report.errors}


def test_source_temperature_is_a_numeric_input_not_an_applicability_gate():
    report = APP.validate(diagnostic(source_temperature_k=301.0))
    assert report.can_snapshot
    assert not {'property_state_unverified', 'degadis_light_gas_not_applicable'} & {
        item.code for item in report.errors
    }


def test_registered_state_vectors_are_not_secondary_applicability_gates():
    from modules.module3_dispersion.degadis.properties import VALIDATED_STATE_VECTORS
    old_gate_codes = {
        'degadis_light_gas_not_applicable',
        'water_condensation_margin_insufficient',
        'water_condensation_detected',
        'property_state_unverified',
    }
    for key in (
        'V02_EXISTING_TEST_GAS_LIGHT',
        'V03_NEAR_WATER_DEW_BOUNDARY',
        'V04_WATER_CONDENSATION_EXCLUDED',
    ):
        vector = dict(VALIDATED_STATE_VECTORS[key])
        vector['components'] = [dict(component_id=k, mole_fraction=v) for k,v in vector.pop('composition').items()]
        report = APP.validate(diagnostic(case_id=key, **vector))
        assert report.can_snapshot
        assert not old_gate_codes & {item.code for item in report.errors}


def test_options_are_separate_and_resource_configuration_is_required(tmp_path):
    config = dict(resource_budget=json.loads((V34/'外部资源预算.json').read_text(encoding='utf-8')),
                  max_frames=100, max_concentration_values=1_000_000)
    options = APP.create_execution_options(dynamic(), config)
    assert type(options) is TransientPlumeRunOptions
    assert 'resource_budget' not in APP.create_snapshot(dynamic())[0].model_dump()
    with pytest.raises(TypeError):
        APP.create_execution_options(dynamic())
    dg_options = APP.create_execution_options(diagnostic(), dict(native_input_path=tmp_path/'case.inp',
        executable_directory=tmp_path, er1_path=tmp_path/'ER1', er2_path=tmp_path/'ER2'))
    assert type(dg_options) is DegadisDiagnosticRunOptions
    with pytest.raises(TypeError):
        APP.create_execution_options(dynamic(), dg_options)


def test_dynamic_trace_mismatch_is_not_repaired_silently():
    versions = dynamic_raw()['source_data_versions']
    for record in versions:
        if record['source_type'] == 'gas_mixture': record['version'] = 'wrong'
    report = APP.validate(dynamic(source_data_versions=versions))
    assert any(e.code == 'traceability_error' for e in report.errors)
