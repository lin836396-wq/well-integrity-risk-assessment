from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from modules.module3_dispersion.degadis.component_conversion import convert_diagnostic_components
from modules.module3_dispersion.degadis.properties import SPECIES
from modules.module3_dispersion.degadis.reconstruction import (
    extract_alpha_from_tr2,
    profile_from_v07_payload,
)
from modules.module3_dispersion.degadis.result_export import (
    consistency_metrics,
    export_diagnostic_result,
    load_v08_grid,
    read_exported_numeric_matrix,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4]
V07_ROOT = PROJECT_ROOT / "04_计算与测试结果" / "07_DEGADIS项目输入生成与单气相联调_V0.1"
V08_ROOT = PROJECT_ROOT / "04_计算与测试结果" / "08_DEGADIS二维模型一致性重建_V0.1"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _actual_result():
    payload = json.loads((V07_ROOT / "端到端运行结果.json").read_text(encoding="utf-8"))
    tr2 = V07_ROOT / "runs" / payload["controlled_runs"][0]["execution"]["run_id"] / "dgdiag1.tr2"
    alpha = extract_alpha_from_tr2(tr2.read_text(encoding="latin-1").splitlines())
    profile = profile_from_v07_payload(payload, alpha=alpha)
    grid, _ = load_v08_grid(V08_ROOT)
    components = payload["project_input"]["components"]
    return convert_diagnostic_components(
        grid,
        profile,
        mole_fractions={item["component_id"]: item["mole_fraction"] for item in components},
        molar_masses_kg_mol={key: SPECIES[key].molecular_weight_kg_mol for key in ("CH4", "H2S")},
        ambient_pressure_pa_a=float(payload["project_input"]["ambient_pressure_pa_a"]),
        source_run_id=payload["controlled_runs"][0]["execution"]["run_id"],
    )


def test_v08_component_conversion_closes_and_preserves_status() -> None:
    result = _actual_result()
    source_grid, _ = load_v08_grid(V08_ROOT)
    metrics = consistency_metrics(result)
    expected = json.loads((V07_ROOT / "端到端运行结果.json").read_text(encoding="utf-8"))["preprocessing"]["properties"]["component_mass_fractions"]
    actual = {item.species_id: item.mass_fraction for item in result.components}
    assert actual == expected
    assert metrics["finite_mixture_point_count"] == 10050
    assert metrics["nan_mixture_point_count"] == 1161
    assert metrics["all_finite_concentrations_nonnegative"]
    assert metrics["all_derived_layers_preserve_source_nan"]
    assert np.array_equal(result.status, source_grid.status)
    assert metrics["all_matrix_shapes_equal"]
    assert metrics["component_mass_closure"]["maximum_relative_error"] <= 3e-16
    assert metrics["component_ppmv_sum_closure"]["maximum_relative_error"] <= 5e-16
    for values in metrics["ppmv_primary_vs_mass_state_crosscheck"].values():
        assert values["maximum_relative_error"] <= 1e-15
    assert metrics["local_temperature_k"]["minimum"] < 310.0
    assert metrics["local_temperature_k"]["maximum"] <= 310.1


def test_v08_export_round_trip_and_repeat_are_identical(tmp_path) -> None:
    first = _actual_result()
    second = _actual_result()
    assert np.array_equal(first.status, second.status)
    assert np.array_equal(first.mixture_ppmv, second.mixture_ppmv, equal_nan=True)
    exported = export_diagnostic_result(first, tmp_path / "export")
    assert exported["summary"]["long_table_record_count"] == 11211 * 9
    restored = read_exported_numeric_matrix(tmp_path / "export" / "二维矩阵" / "mixture_kg_m3.csv")
    assert np.array_equal(restored, first.mixture_kg_m3, equal_nan=True)


def test_v07_v08_protected_files_and_v08_manifest_remain_unchanged() -> None:
    protected = (
        V07_ROOT / "端到端运行结果.json",
        V08_ROOT / "二维浓度矩阵.csv",
        V08_ROOT / "二维状态掩码.csv",
        V08_ROOT / "二维诊断网格输入.json",
        V08_ROOT / "sha256_manifest.txt",
    )
    before = {path: _sha256(path) for path in protected}
    manifest_count = 0
    for line in (V08_ROOT / "sha256_manifest.txt").read_text(encoding="utf-8").splitlines():
        expected_hash, relative_path, expected_size = line.split("  ")
        path = PROJECT_ROOT / relative_path
        # This manifest describes the frozen V07 test driver. V208 relocates its
        # artifact lookup; check the original archived driver against its original hash.
        if path == Path(__file__).with_name("test_reconstruction_v07.py"):
            path = (PROJECT_ROOT / "04_计算与测试结果" / "181_多组分后果模块联动修复_V0.1"
                    / "修改前测试" / "integration" / "module3_degadis" / path.name)
        assert path.is_file()
        assert path.stat().st_size == int(expected_size)
        assert _sha256(path) == expected_hash
        manifest_count += 1
    assert manifest_count == 36
    assert {path: _sha256(path) for path in protected} == before
