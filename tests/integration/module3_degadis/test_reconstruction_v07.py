from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from modules.module3_dispersion.degadis.reconstruction import (
    RECONSTRUCTED,
    extract_alpha_from_tr2,
    profile_from_v07_payload,
    reconstruct_point,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4]
V07_ROOT = PROJECT_ROOT / "04_计算与测试结果" / "07_DEGADIS项目输入生成与单气相联调_V0.1"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_v07_raw_profile_is_unchanged_and_original_stations_reconstruct() -> None:
    result_path = V07_ROOT / "端到端运行结果.json"
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    run = payload["controlled_runs"][0]
    artifacts = {name: V07_ROOT / "runs" / run["execution"]["run_id"] / name for name in run["execution"]["raw_artifact_paths"]}
    listing = artifacts["dgdiag1.lis"]
    tr2 = artifacts["dgdiag1.tr2"]
    before = {_path: _sha256(_path) for _path in (listing, tr2, result_path)}
    alpha = extract_alpha_from_tr2(tr2.read_text(encoding="latin-1").splitlines())
    assert math.isclose(alpha, 0.084677386, rel_tol=0.0, abs_tol=5e-10)
    profile = profile_from_v07_payload(payload, alpha=alpha)
    assert len(profile.stations) == 33
    for station in profile.stations:
        point = reconstruct_point(profile, station.distance_m, 0.0, 0.0)
        assert point.status in {RECONSTRUCTED, "below_output_threshold"}
        assert point.concentration_kg_m3 == station.centerline_mass_concentration_kg_m3
    assert {_path: _sha256(_path) for _path in before} == before
