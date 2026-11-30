from __future__ import annotations

from dataclasses import fields, is_dataclass, replace
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
from contracts.m3_input import load_snapshot_json as load_steady_snapshot
from modules.module3_dispersion.degadis.project_input import (
    DiagnosticProjectInput,
    fixed_v01_heavy_diagnostic_input,
)
from modules.module3_dispersion.degadis.project_service import run_project_diagnostic_case
from modules.module3_dispersion.gaussian_transient_plume.dynamic_runner import (
    collect_transient_plume_run,
)
from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import ResourceBudget
from modules.module3_dispersion.kernel import run_dispersion
from modules.module3_dispersion.router import (
    DEGADIS_DIAGNOSTIC_MODE,
    SUPPORTED_CALCULATION_MODES,
    DegadisDiagnosticRunOptions,
    Module3RoutingError,
    Module3RunResult,
    TransientPlumeRunOptions,
    route_module3,
)


ROOT = Path(__file__).resolve().parents[4]
STEADY_JSON = (
    ROOT
    / "03_基础与测试数据"
    / "05_系统联调算例"
    / "standard_run_output_after_blocker_fix"
    / "m3_input_snapshot.json"
)
V34 = ROOT / "04_计算与测试结果" / "34_高斯有限持续烟羽资源导出与内部验收_V0.1"


def _steady():
    return load_steady_snapshot(STEADY_JSON)


def _transient():
    return GaussianTransientPlumeInputSnapshot.model_validate_json(
        (V34 / "验收输入快照.json").read_text(encoding="utf-8")
    )


def _budget():
    return ResourceBudget.model_validate_json(
        (V34 / "外部资源预算.json").read_text(encoding="utf-8")
    )


def _transient_options():
    return TransientPlumeRunOptions(
        resource_budget=_budget(),
        max_frames=100,
        max_concentration_values=1_000_000,
    )


def _degadis_options(tmp_path: Path):
    return DegadisDiagnosticRunOptions(
        native_input_path=tmp_path / "case.inp",
        executable_directory=tmp_path / "executables",
        er1_path=tmp_path / "ER1",
        er2_path=tmp_path / "ER2",
        workspace_base=tmp_path / "workspace",
        artifact_root=tmp_path / "artifacts",
        timeout_seconds=1.0,
    )


def _unverified_degadis():
    # Changing only the registered case identity forces the frozen service to
    # stop at its applicability boundary, before any file or EXE access.
    return replace(fixed_v01_heavy_diagnostic_input(), case_id="ROUTER_UNVERIFIED")


def _fingerprint(value: Any, *, omit: frozenset[str] = frozenset()) -> Any:
    if isinstance(value, np.ndarray):
        return (
            "ndarray",
            value.shape,
            value.dtype.str,
            hashlib.sha256(np.ascontiguousarray(value).tobytes()).hexdigest(),
        )
    if is_dataclass(value) and not isinstance(value, type):
        return tuple(
            (item.name, _fingerprint(getattr(value, item.name), omit=omit))
            for item in fields(value)
            if item.name not in omit
        )
    if isinstance(value, dict):
        return tuple(sorted((key, _fingerprint(item, omit=omit)) for key, item in value.items()))
    if isinstance(value, (tuple, list)):
        return tuple(_fingerprint(item, omit=omit) for item in value)
    if type(value) is float and np.isnan(value):
        return ("float", "nan")
    return value


def test_route_contract_has_only_the_five_common_result_concerns():
    assert tuple(item.name for item in fields(Module3RunResult)) == (
        "run_status",
        "model_version",
        "warnings",
        "traceability",
        "payload",
    )
    assert SUPPORTED_CALCULATION_MODES == (
        "gaussian_briggs_v1.1",
        "gaussian_transient_plume_v0.1",
        "degadis_diagnostic_v0.1.2",
    )


def test_steady_route_is_numerically_identical_to_direct_call():
    data = _steady()
    direct = run_dispersion(data)
    routed = route_module3("gaussian_briggs_v1.1", data)
    assert routed.run_status == "succeeded"
    assert routed.model_version == "gaussian_briggs_v1.1"
    assert routed.warnings == tuple(item.code for item in routed.payload.warnings)
    assert _fingerprint(
        routed.payload,
        omit=frozenset({"run_id", "started_at", "finished_at"}),
    ) == _fingerprint(
        direct,
        omit=frozenset({"run_id", "started_at", "finished_at"}),
    )


def test_steady_route_reports_completed_real_steps_without_changing_result():
    data = _steady()
    events = []
    direct = run_dispersion(data)
    routed = route_module3(
        "gaussian_briggs_v1.1", data, progress_callback=events.append,
    )
    assert [event["completed"] for event in events] == list(range(1, 8))
    assert {event["total"] for event in events} == {7}
    assert _fingerprint(
        routed.payload, omit=frozenset({"run_id", "started_at", "finished_at"}),
    ) == _fingerprint(
        direct, omit=frozenset({"run_id", "started_at", "finished_at"}),
    )


def test_transient_route_is_numerically_identical_to_direct_call():
    data = _transient()
    options = _transient_options()
    direct = collect_transient_plume_run(
        data,
        max_frames=options.max_frames,
        max_concentration_values=options.max_concentration_values,
        resource_budget=options.resource_budget,
    )
    routed = route_module3(
        "gaussian_transient_plume_v0.1",
        data,
        execution_options=options,
    )
    assert routed.run_status == "succeeded"
    assert routed.model_version == "gaussian_transient_plume_v0.1"
    assert routed.warnings == direct.summary.warning_codes
    assert _fingerprint(routed.payload) == _fingerprint(direct)


def test_transient_route_reports_each_completed_frame_and_receptor_record():
    data = _transient()
    options = _transient_options()
    events = []
    routed = route_module3(
        "gaussian_transient_plume_v0.1", data,
        execution_options=options, progress_callback=events.append,
    )
    assert events
    assert [event["completed"] for event in events] == list(range(1, events[-1]["total"] + 1))
    assert all(event["total"] == events[-1]["total"] for event in events)
    assert events[-1]["message"] == "已汇总动态计算结果"
    assert routed.run_status == "succeeded"


def test_degadis_route_matches_direct_service_without_case_whitelist_gate(tmp_path: Path):
    data = _unverified_degadis()
    options = _degadis_options(tmp_path)
    kwargs = dict(
        native_input_path=options.native_input_path,
        executable_directory=options.executable_directory,
        er1_path=options.er1_path,
        er2_path=options.er2_path,
        workspace_base=options.workspace_base,
        artifact_root=options.artifact_root,
        timeout_seconds=options.timeout_seconds,
    )
    direct = run_project_diagnostic_case(data, **kwargs)
    routed = route_module3(DEGADIS_DIAGNOSTIC_MODE, data, execution_options=options)
    assert direct.status == "blocked"
    assert routed.run_status == "blocked"
    assert routed.model_version == "degadis_diagnostic_v0.1.2"
    direct_dict = direct.to_dict()
    routed_dict = routed.payload.to_dict()
    for key in ("project_input", "preprocessing", "native_parameters", "native_input_sha256", "errors"):
        assert routed_dict[key] == direct_dict[key]
    error_codes = {item["code"] for item in direct_dict["errors"]}
    assert "degadis_executable_directory_missing" in error_codes
    assert not any("unregistered" in code or "whitelist" in code for code in error_codes)


@pytest.mark.parametrize(
    ("mode", "input_name"),
    [
        ("gaussian_briggs_v1.1", "transient"),
        ("gaussian_briggs_v1.1", "degadis"),
        ("gaussian_transient_plume_v0.1", "steady"),
        ("gaussian_transient_plume_v0.1", "degadis"),
        (DEGADIS_DIAGNOSTIC_MODE, "steady"),
        (DEGADIS_DIAGNOSTIC_MODE, "transient"),
    ],
)
def test_every_cross_model_input_mismatch_fails_before_execution(
    monkeypatch, tmp_path: Path, mode: str, input_name: str
):
    import modules.module3_dispersion.router as router

    calls = []
    monkeypatch.setattr(router, "run_dispersion", lambda *a, **k: calls.append("steady"))
    monkeypatch.setattr(
        router, "collect_transient_plume_run", lambda *a, **k: calls.append("transient")
    )
    monkeypatch.setattr(
        router, "run_project_diagnostic_case", lambda *a, **k: calls.append("degadis")
    )
    inputs = {
        "steady": _steady(),
        "transient": _transient(),
        "degadis": fixed_v01_heavy_diagnostic_input(),
    }
    options = {
        "gaussian_briggs_v1.1": None,
        "gaussian_transient_plume_v0.1": _transient_options(),
        DEGADIS_DIAGNOSTIC_MODE: _degadis_options(tmp_path),
    }
    with pytest.raises(Module3RoutingError) as caught:
        route_module3(mode, inputs[input_name], execution_options=options[mode])
    assert caught.value.code == "input_type_mismatch"
    assert calls == []


@pytest.mark.parametrize("mode", ["", "steady", "Gaussian_Briggs_V1.1", "unknown"])
def test_unknown_modes_fail_closed_without_invoking_any_model(monkeypatch, mode: str):
    import modules.module3_dispersion.router as router

    calls = []
    monkeypatch.setattr(router, "run_dispersion", lambda *a, **k: calls.append("steady"))
    monkeypatch.setattr(
        router, "collect_transient_plume_run", lambda *a, **k: calls.append("transient")
    )
    monkeypatch.setattr(
        router, "run_project_diagnostic_case", lambda *a, **k: calls.append("degadis")
    )
    with pytest.raises(Module3RoutingError) as caught:
        route_module3(mode, _steady())
    assert caught.value.code == "calculation_mode_unknown"
    assert calls == []


@pytest.mark.parametrize("mode", [None, True, 1, 1.0, [], {}])
def test_calculation_mode_is_a_strict_string(mode: Any):
    with pytest.raises(Module3RoutingError) as caught:
        route_module3(mode, _steady())  # type: ignore[arg-type]
    assert caught.value.code == "calculation_mode_type_invalid"


def test_wrong_or_missing_execution_options_fail_before_execution(monkeypatch, tmp_path: Path):
    import modules.module3_dispersion.router as router

    calls = []
    monkeypatch.setattr(
        router, "collect_transient_plume_run", lambda *a, **k: calls.append("transient")
    )
    monkeypatch.setattr(
        router, "run_project_diagnostic_case", lambda *a, **k: calls.append("degadis")
    )
    with pytest.raises(Module3RoutingError) as transient_error:
        route_module3("gaussian_transient_plume_v0.1", _transient())
    assert transient_error.value.code == "execution_options_type_mismatch"
    with pytest.raises(Module3RoutingError) as degadis_error:
        route_module3(
            DEGADIS_DIAGNOSTIC_MODE,
            fixed_v01_heavy_diagnostic_input(),
            execution_options=_transient_options(),
        )
    assert degadis_error.value.code == "execution_options_type_mismatch"
    with pytest.raises(Module3RoutingError) as steady_error:
        route_module3(
            "gaussian_briggs_v1.1",
            _steady(),
            execution_options=_degadis_options(tmp_path),
        )
    assert steady_error.value.code == "execution_options_not_allowed"
    assert calls == []


@pytest.mark.parametrize("name", ["max_frames", "max_concentration_values"])
@pytest.mark.parametrize("bad", [True, 0, -1, 1.5, "10"])
def test_transient_options_are_strict(name: str, bad: Any):
    values = dict(resource_budget=_budget(), max_frames=10, max_concentration_values=10)
    values[name] = bad
    with pytest.raises((TypeError, ValueError)):
        TransientPlumeRunOptions(**values)


@pytest.mark.parametrize("bad", [True, False, 0, -1, float("nan"), float("inf"), "60"])
def test_degadis_timeout_is_strict_finite_and_positive(tmp_path: Path, bad: Any):
    with pytest.raises((TypeError, ValueError)):
        DegadisDiagnosticRunOptions(
            native_input_path=tmp_path / "case.inp",
            executable_directory=tmp_path,
            er1_path=tmp_path / "ER1",
            er2_path=tmp_path / "ER2",
            timeout_seconds=bad,
        )


def test_routing_error_is_structured_and_serializable():
    with pytest.raises(Module3RoutingError) as caught:
        route_module3("not-a-mode", _steady())
    payload = caught.value.to_dict()
    assert payload["code"] == "calculation_mode_unknown"
    assert payload["actual"] == "not-a-mode"
    json.dumps(payload, ensure_ascii=False, allow_nan=False)


def test_public_result_and_option_objects_are_frozen(tmp_path: Path):
    options = _degadis_options(tmp_path)
    with pytest.raises(Exception):
        options.timeout_seconds = 2.0  # type: ignore[misc]
