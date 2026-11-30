import csv
import json
from pathlib import Path

import numpy as np
import pytest

from modules.module2_scenario import Module2Scenario, Module2ApplicationService, Module2ValidationError
from modules.module2_scenario.scenario import STEADY, TRANSIENT, DEGADIS, GENERATED
from modules.module3_dispersion.router import route_module3, Module3RoutingError
from modules.module3_dispersion.gaussian_transient_plume.dynamic_runner import collect_transient_plume_run

ROOT = Path(__file__).resolve().parents[4]
V34 = ROOT/'04_计算与测试结果/34_高斯有限持续烟羽资源导出与内部验收_V0.1'
V07 = ROOT/'04_计算与测试结果/07_DEGADIS项目输入生成与单气相联调_V0.1'
APP = Module2ApplicationService()


def transient():
    raw = json.loads((V34/'验收输入快照.json').read_text(encoding='utf-8'))
    return Module2Scenario(calculation_mode=TRANSIENT, scenario_name='冻结动态算例',
        scenario_id=raw['scenario_id'], scenario_version=raw['scenario_version'],
        model_parameters={'values':{k:v for k,v in raw.items() if k not in GENERATED}})


def test_steady_original_861_node_case_via_application(standard_data):
    scene = Module2Scenario(**standard_data, scenario_name='原标准算例')
    result = APP.run(scene)
    assert result.run_status == 'succeeded'
    assert result.payload.nx == 41 and result.payload.ny == 21
    expected = np.loadtxt(ROOT/'03_基础与测试数据/05_系统联调算例/standard_run_output_after_blocker_fix/mixture_concentration_kg_m3.csv', delimiter=',')
    np.testing.assert_allclose(result.payload.mixture_concentration_kg_m3, expected, rtol=1e-14, atol=0)


def test_dynamic_projection_routed_frames_match_frozen_direct_entry():
    scene = transient()
    config = dict(resource_budget=json.loads((V34/'外部资源预算.json').read_text(encoding='utf-8')),
        max_frames=100, max_concentration_values=1_000_000)
    model_input, _ = APP.create_snapshot(scene)
    options = APP.create_execution_options(scene, config)
    direct = collect_transient_plume_run(model_input, max_frames=options.max_frames,
        max_concentration_values=options.max_concentration_values, resource_budget=options.resource_budget)
    routed = APP.run(scene, execution_configuration=options)
    assert routed.run_status == 'succeeded' and len(routed.payload.frames) == len(direct.frames)
    for actual, expected in zip(routed.payload.frames, direct.frames):
        assert actual.output_time_s == expected.output_time_s
        assert actual.evaluation_height_m == expected.evaluation_height_m
        np.testing.assert_array_equal(actual.concentrations.mixture.kg_m3, expected.concentrations.mixture.kg_m3)
        np.testing.assert_array_equal(actual.field.propagation_state, expected.field.propagation_state)


def test_degadis_application_runs_registered_fixture_and_matches_v07(tmp_path):
    raw = json.loads((V07/'诊断算例项目输入.json').read_text(encoding='utf-8'))
    scene = Module2Scenario(calculation_mode=DEGADIS, scenario_name='仅诊断', model_parameters={'values':raw})
    official = ROOT/'01_项目技术文档/09_DEGADIS官方参考资料_12260/extracted'
    result = APP.run(scene, execution_configuration=dict(
        native_input_path=tmp_path/'generated/dgdiag1.inp', executable_directory=official/'Degexe',
        er1_path=official/'DegTestcases/EXAMPLE.ER1', er2_path=official/'DegTestcases/EXAMPLE.ER2',
        workspace_base=tmp_path/'ascii_work', artifact_root=tmp_path/'runs', timeout_seconds=30.0))
    assert result.run_status == 'succeeded'
    execution = result.payload.execution
    assert [p.exit_code for p in execution.process_executions] == [0, 0]
    assert all(not p.trap_found for p in execution.process_executions)
    with (V07/'一维沿程解析结果.csv').open(encoding='utf-8-sig', newline='') as stream:
        reference = list(csv.DictReader(stream))
    # V07 retains two independent runs in the same CSV. Compare each complete
    # run, preserving its row order, rather than treating both as one profile.
    groups = {}
    for row in reference:
        groups.setdefault(row['run_id'], []).append(row)
    assert len(groups) == 2
    names = ('distance_m','centerline_mole_fraction','mass_concentration_kg_m3','mixture_density_kg_m3',
             'gamma','temperature_k','core_half_width_m','sz_m','sy_m',
             'lower_threshold_half_width_m','upper_threshold_half_width_m')
    for baseline in groups.values():
        assert len(baseline) == len(execution.parsed_profile.rows)
        for row, ref in zip(execution.parsed_profile.rows, baseline):
            for name in names:
                assert getattr(row, name) == (float(ref[name]) if ref[name] else None)


def test_wrong_route_contract_combinations_remain_closed(standard_data):
    steady, _ = APP.create_snapshot(Module2Scenario(**standard_data, scenario_name='稳态'))
    dynamic, _ = APP.create_snapshot(transient())
    for mode, model_input in ((TRANSIENT, steady), (DEGADIS, steady), (STEADY, dynamic)):
        with pytest.raises(Module3RoutingError):
            route_module3(mode, model_input)


@pytest.mark.parametrize('change,expected_code', [
    ({'diagnostic_only': False}, 'display_grid_required'),
    ({'contains_condensate': True}, 'single_gas_phase_required'),
])
def test_invalid_scene_never_reaches_route(monkeypatch, change, expected_code):
    import modules.module3_dispersion.router as router
    calls = []
    monkeypatch.setattr(router, 'route_module3', lambda *args, **kwargs: calls.append(args))
    raw = json.loads((V07/'诊断算例项目输入.json').read_text(encoding='utf-8'))
    raw.update(change)
    scene = Module2Scenario(calculation_mode=DEGADIS, scenario_name='不可运行', model_parameters={'values':raw})
    with pytest.raises(Module2ValidationError) as exc:
        APP.run(scene)
    assert expected_code in {item.code for item in exc.value.report.errors}
    assert calls == []


def test_resource_budget_is_enforced_by_frozen_dynamic_entry():
    raw = json.loads((V34/'外部资源预算.json').read_text(encoding='utf-8'))
    raw['max_grid_points'] = 1
    with pytest.raises(ValueError, match='resource_limit'):
        APP.run(transient(), execution_configuration=dict(resource_budget=raw,
            max_frames=100, max_concentration_values=1_000_000))
