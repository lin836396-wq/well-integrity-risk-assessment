from __future__ import annotations

import hashlib
import math
from pathlib import Path

from modules.module3_dispersion.degadis.comparison import compare_profiles
from modules.module3_dispersion.degadis.project_input import fixed_v01_heavy_diagnostic_input
from modules.module3_dispersion.degadis.project_service import run_project_diagnostic_case


PROJECT_ROOT = Path(__file__).resolve().parents[4]
OFFICIAL_ROOT = PROJECT_ROOT / "01_项目技术文档" / "09_DEGADIS官方参考资料_12260"
OFFICIAL_EXTRACTED = OFFICIAL_ROOT / "extracted"


def _fingerprint(root: Path) -> dict[str, tuple[int, str]]:
    return {
        str(path.relative_to(root)): (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_project_diagnostic_runs_twice_and_preserves_official_files(tmp_path: Path) -> None:
    before = _fingerprint(OFFICIAL_ROOT)
    generated = tmp_path / "generated" / "dgdiag1.inp"
    run_kwargs = dict(
        native_input_path=generated,
        executable_directory=OFFICIAL_EXTRACTED / "Degexe",
        er1_path=OFFICIAL_EXTRACTED / "DegTestcases" / "EXAMPLE.ER1",
        er2_path=OFFICIAL_EXTRACTED / "DegTestcases" / "EXAMPLE.ER2",
        workspace_base=tmp_path / "ascii_work",
        artifact_root=tmp_path / "runs",
        timeout_seconds=30.0,
    )
    first = run_project_diagnostic_case(fixed_v01_heavy_diagnostic_input(), **run_kwargs)
    first_bytes = generated.read_bytes()
    second = run_project_diagnostic_case(fixed_v01_heavy_diagnostic_input(), **run_kwargs)

    for result in (first, second):
        assert result.status == "succeeded"
        assert result.errors == ()
        assert result.preprocessing.eligible_for_degadis
        assert result.execution is not None
        assert result.execution.errors == ()
        assert result.execution.parsed_profile is not None
        assert len(result.execution.parsed_profile.rows) > 0
        assert [process.exit_code for process in result.execution.process_executions] == [0, 0]
        assert all(not process.trap_found for process in result.execution.process_executions)
        assert all(all(process.required_outputs.values()) for process in result.execution.process_executions)
        for row in result.execution.parsed_profile.rows:
            values = (
                row.distance_m,
                row.centerline_mole_fraction,
                row.mass_concentration_kg_m3,
                row.mixture_density_kg_m3,
                row.gamma,
                row.temperature_k,
                row.core_half_width_m,
                row.sz_m,
                row.sy_m,
            )
            assert all(math.isfinite(value) for value in values)
    assert generated.read_bytes() == first_bytes
    comparison = compare_profiles(first.execution.parsed_profile, second.execution.parsed_profile)
    assert comparison["max_absolute_error"] == 0.0
    assert comparison["max_relative_error"] == 0.0
    assert first.execution.run_id != second.execution.run_id
    assert _fingerprint(OFFICIAL_ROOT) == before
