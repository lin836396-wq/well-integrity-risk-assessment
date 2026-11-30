from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

from modules.module2_scenario import (
    Module2ApplicationService,
    Module2Scenario,
    Module2ValidationError,
)


FIXED_TIME = datetime.fromisoformat("2026-09-09T09:00:00+08:00")


def _scenario(standard_data: dict[str, object], **updates: object) -> Module2Scenario:
    payload = {
        **standard_data,
        "scenario_name": "标准联调场景",
        "scenario_description": "",
        "created_at": FIXED_TIME,
        "updated_at": FIXED_TIME,
        **updates,
    }
    return Module2Scenario.model_validate(payload)


def _error_pairs(report: object) -> set[tuple[str, str]]:
    return {(item.code, item.field) for item in report.errors}  # type: ignore[attr-defined]


def test_missing_scenario_name_is_reported(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    report = service.validate(_scenario(standard_data, scenario_name=None))

    assert ("input_error", "scenario_name") in _error_pairs(report)
    assert not report.can_snapshot


def test_empty_scenario_description_is_allowed(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    report = service.validate(_scenario(standard_data, scenario_description=""))

    assert report.errors == ()
    assert report.can_snapshot


def test_display_fields_do_not_enter_snapshot(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    snapshot, _ = service.create_snapshot(
        _scenario(
            standard_data,
            scenario_name="仅用于界面的名称",
            scenario_description="不得进入M3InputSnapshot",
        ),
        snapshot_id="SNAP-UI-BOUNDARY",
        validated_at=FIXED_TIME,
    )
    payload = snapshot.model_dump(mode="json")

    assert "scenario_name" not in payload
    assert "scenario_description" not in payload
    assert "created_at" not in payload
    assert "updated_at" not in payload


def test_multiple_independent_errors_are_returned_together(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    report = service.validate(
        _scenario(
            standard_data,
            release_rate_kg_s=0.0,
            ambient_temperature_k=0.0,
            grid_dx_m=0.0,
        )
    )
    pairs = _error_pairs(report)

    assert ("release_rate_error", "release_rate_kg_s") in pairs
    assert ("range_error", "ambient_temperature_k") in pairs
    assert ("grid_definition_error", "grid_dx_m") in pairs
    assert len(pairs) >= 3


def test_safe_preview_survives_unrelated_field_errors(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    report = service.validate(
        _scenario(
            standard_data,
            release_rate_kg_s=-1.0,
            ambient_temperature_k=-10.0,
        )
    )

    assert not report.is_valid
    assert report.derived_preview.wind_speed_m_s == 5.0
    assert report.derived_preview.estimated_nx == 41
    assert report.derived_preview.estimated_ny == 21
    assert report.derived_preview.estimated_grid_points == 861


def test_snapshot_is_blocked_when_any_error_exists(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    scenario = _scenario(standard_data, release_rate_kg_s=0.0)

    with pytest.raises(Module2ValidationError) as captured:
        service.create_snapshot(scenario)
    assert captured.value.report.can_snapshot is False


def test_warning_confirmation_flow_remains_explicit(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    unconfirmed = _scenario(standard_data, wind_x_m_s=0.3)
    report = service.validate(unconfirmed)

    assert report.is_valid
    assert not report.can_snapshot
    assert [item.code for item in report.warnings] == ["low_wind_warning"]
    with pytest.raises(Module2ValidationError):
        service.create_snapshot(unconfirmed)

    confirmed = unconfirmed.model_copy(update={"confirmed_warning_codes": ["low_wind_warning"]})
    snapshot, confirmed_report = service.create_snapshot(confirmed, validated_at=FIXED_TIME)
    assert confirmed_report.can_snapshot
    assert snapshot.confirmed_warning_codes == ("low_wind_warning",)


def test_coordinate_system_trace_mismatch_blocks_snapshot(standard_data: dict[str, object]) -> None:
    versions = [dict(item) for item in standard_data["source_data_versions"]]  # type: ignore[union-attr]
    versions[0]["record_id"] = "OTHER-COORDINATE-SYSTEM"
    service = Module2ApplicationService()
    scenario = _scenario(standard_data, source_data_versions=versions)
    report = service.validate(scenario)

    assert ("input_error", "source_data_versions.coordinate_system") in _error_pairs(report)
    with pytest.raises(Module2ValidationError):
        service.create_snapshot(scenario)


def test_gas_mixture_trace_mismatch_blocks_snapshot(standard_data: dict[str, object]) -> None:
    versions = [dict(item) for item in standard_data["source_data_versions"]]  # type: ignore[union-attr]
    versions[1]["version"] = "V2"
    service = Module2ApplicationService()
    scenario = _scenario(standard_data, source_data_versions=versions)
    report = service.validate(scenario)

    assert ("input_error", "source_data_versions.gas_mixture") in _error_pairs(report)
    with pytest.raises(Module2ValidationError):
        service.create_snapshot(scenario)


def test_scenario_json_round_trip(standard_data: dict[str, object], tmp_path: Path) -> None:
    service = Module2ApplicationService()
    scenario = _scenario(standard_data)
    path = service.save(scenario, tmp_path / "scenario.json")
    restored = service.load(path)

    assert restored == scenario
    assert restored.scenario_description == ""


def test_validation_report_uses_ui_facing_issue_fields(standard_data: dict[str, object]) -> None:
    service = Module2ApplicationService()
    report = service.validate(_scenario(standard_data, release_rate_kg_s=0.0))
    issue = report.as_dict()["errors"][0]

    assert set(issue) >= {"code", "field", "message", "severity", "suggested_action"}


def test_frozen_manifest_files_match_recorded_sha256() -> None:
    project_root = Path(__file__).resolve().parents[4]
    manifest = (
        project_root
        / "04_计算与测试结果"
        / "01_模块2-模块3试算"
        / "03_模块3计算内核冻结记录_gaussian_briggs_v1.1"
        / "sha256_manifest.txt"
    )
    assert manifest.is_file(), "Frozen manifest is missing"

    # 2026-10-12 owner authorization: only the progress-instrumented kernel
    # supersedes its historical expectation. The old manifest is read-only.
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == (
        "3159fb595fa47002d31cc60dda79b79f6b4a3eb70459de2a7ffad4e51d3c87c7"
    )
    active = json.loads((project_root / "04_计算与测试结果"
        / "117_M3活动基线授权与M6_GIS基线处置_V0.1"
        / "M3活动基线Manifest.json").read_text(encoding="utf-8"))
    assert active["authorization_id"] == "m3_kernel_progress_authorized_20261012"
    assert active["historical_manifest_sha256"] == hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert active["old_kernel_sha256"] == "06aa7f79519da03647bc31bca50ce4ae01ec06da1ac7111a4e274dcf38708391"
    assert active["current_kernel_sha256"] == "8164e023e750e990845d3a74add3b0a400a87db464e59277f6e07cf8b4ac10c2"
    expected_entries = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected_hash, relative_path, expected_size = line.rsplit("  ", 2)
        if relative_path == "02_软件源代码\\src\\modules\\module3_dispersion\\kernel.py":
            expected_hash = active["current_kernel_sha256"]
            expected_size = "12173"
        expected_entries.append(dict(path=relative_path, size=int(expected_size), sha256=expected_hash))
    # No other file is silently re-baselined and none of the 18 is omitted.
    assert active["files"] == expected_entries
    assert len(expected_entries) == 18
    checked = 0
    for entry in expected_entries:
        expected_hash, relative_path, expected_size = entry["sha256"], entry["path"], entry["size"]
        target = project_root / Path(relative_path.replace("\\", "/"))
        assert target.is_file(), f"Frozen file is missing: {relative_path}"
        if relative_path == "02_软件源代码\\src\\contracts\\m3_input.py":
            # V210 adds optional, backward-compatible source facts needed to
            # pass an existing leak scene into DEGADIS.  Preserve and verify
            # the historical frozen bytes from the pre-change V209 rollback
            # rather than pretending the active contract is still unchanged.
            rollback = (
                project_root
                / "05_软件发布版本"
                / "源码基线"
                / "WellStationRisk_Source_0.5.72_V209_Preview.zip"
            )
            assert rollback.is_file()
            with zipfile.ZipFile(rollback) as archive:
                frozen = archive.read("./src/contracts/m3_input.py")
            assert len(frozen) == int(expected_size)
            assert hashlib.sha256(frozen).hexdigest() == expected_hash
            checked += 1
            continue
        if target.name == 'requirements.txt':
            # M1 polygon allocation already added Shapely to the runtime before
            # this release. Verify the original frozen dependency bytes exactly,
            # plus that one explicit additive geometry dependency. Numeric source
            # files and both historical manifests remain byte-for-byte locked.
            current=target.read_bytes();extra=b'shapely>=2.2,<3\n'
            assert current.endswith(extra)
            frozen=current[:-len(extra)]
            assert len(frozen)==int(expected_size)
            assert hashlib.sha256(frozen).hexdigest()==expected_hash
            checked+=1
            continue
        assert target.stat().st_size == int(expected_size), f"Frozen size changed: {relative_path}"
        assert hashlib.sha256(target.read_bytes()).hexdigest() == expected_hash, (
            f"Frozen SHA-256 changed: {relative_path}"
        )
        checked += 1
    assert checked == 18


def test_active_m3_contract_carries_optional_degadis_source_facts() -> None:
    from contracts.m3_input import CalculationFields

    assert {
        "release_area_m2",
        "release_diameter_m",
        "gas_temperature_k",
        "release_duration_s",
        "surface_roughness_length_m",
    } <= set(CalculationFields.model_fields)


def test_authorized_active_kernel_is_progress_only() -> None:
    import ast
    project_root = Path(__file__).resolve().parents[4]
    old_path = project_root / "04_计算与测试结果/70_P1_2A内测可执行文件构建_V0.1.1/build_work/source/src/modules/module3_dispersion/kernel.py"
    new_path = project_root / "02_软件源代码/src/modules/module3_dispersion/kernel.py"
    assert hashlib.sha256(old_path.read_bytes()).hexdigest() == "06aa7f79519da03647bc31bca50ce4ae01ec06da1ac7111a4e274dcf38708391"
    assert hashlib.sha256(new_path.read_bytes()).hexdigest() == "8164e023e750e990845d3a74add3b0a400a87db464e59277f6e07cf8b4ac10c2"
    tree = ast.parse(new_path.read_text(encoding="utf-8-sig"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_emit_progress"]
    assert len(calls) == 7
    class OnlyProgress(ast.NodeTransformer):
        def visit_FunctionDef(self, node):
            if node.name == "_emit_progress": return None
            if node.name == "run_dispersion":
                assert [a.arg for a in node.args.kwonlyargs] == ["progress_callback"]
                node.args.kwonlyargs = []; node.args.kw_defaults = []
            return self.generic_visit(node)
        def visit_Expr(self, node):
            if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name) and node.value.func.id == "_emit_progress": return None
            return self.generic_visit(node)
    assert ast.dump(OnlyProgress().visit(tree), include_attributes=False) == ast.dump(ast.parse(old_path.read_text(encoding="utf-8-sig")), include_attributes=False)
