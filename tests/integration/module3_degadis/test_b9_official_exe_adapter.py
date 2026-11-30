from __future__ import annotations

import hashlib
from pathlib import Path

from modules.module3_dispersion.degadis import ExecutionStatus
from modules.module3_dispersion.degadis.comparison import compare_profiles
from modules.module3_dispersion.degadis.executable_locator import (
    DEFAULT_EXECUTABLE_SHA256,
)
from modules.module3_dispersion.degadis.parser import parse_b9_listing
from modules.module3_dispersion.degadis.service import (
    NativeCaseFiles,
    run_prepared_native_case,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4]
OFFICIAL_ROOT = (
    PROJECT_ROOT / "01_项目技术文档" / "09_DEGADIS官方参考资料_12260"
)
OFFICIAL_BIN = OFFICIAL_ROOT / "extracted" / "Degexe"
OFFICIAL_CASE = OFFICIAL_ROOT / "extracted" / "DegTestcases"
B9_HASHES = {
    "inp": "ad63d2cd4f930fd338de25b0404902c9d512e5ade933260e11ea27a7a868ac08",
    "er1": "a2a2d85b1769423024a2e12a92c5a0b3afcc096e5bf9c1a3612a73c9ccb5111e",
    "er2": "b59730b8f1cd2ab645614c22a7c051292097439f7647a623d8ea81f13cb253e7",
}


def _tree_fingerprint(root: Path) -> dict[str, tuple[int, str]]:
    return {
        str(path.relative_to(root)): (
            path.stat().st_size,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _b9_case() -> NativeCaseFiles:
    return NativeCaseFiles(
        case_stem="b9",
        input_file=OFFICIAL_CASE / "B9.INP",
        er1_file=OFFICIAL_CASE / "EXAMPLE.ER1",
        er2_file=OFFICIAL_CASE / "EXAMPLE.ER2",
        expected_sha256=B9_HASHES,
    )


def test_official_b9_runs_twice_matches_reference_and_preserves_archive(
    tmp_path: Path,
    monkeypatch,
) -> None:
    before = _tree_fingerprint(OFFICIAL_ROOT)
    work = tmp_path / "ascii_work"
    artifacts = tmp_path / "artifacts"
    monkeypatch.chdir(tmp_path)

    first = run_prepared_native_case(
        _b9_case(),
        executable_directory=OFFICIAL_BIN,
        timeout_seconds=30.0,
        workspace_base=work,
        artifact_root=artifacts,
    )
    second = run_prepared_native_case(
        _b9_case(),
        executable_directory=OFFICIAL_BIN,
        timeout_seconds=30.0,
        workspace_base=work,
        artifact_root=artifacts,
    )

    for result in (first, second):
        assert result.execution_status is ExecutionStatus.SUCCEEDED
        assert result.errors == ()
        assert result.executable_hashes == DEFAULT_EXECUTABLE_SHA256
        assert result.input_file_hashes == B9_HASHES
        assert result.parsed_profile is not None
        assert len(result.parsed_profile.rows) == 35
        assert [process.exit_code for process in result.process_executions] == [0, 0]
        assert all(not process.trap_found for process in result.process_executions)
        assert all(
            all(process.required_outputs.values())
            for process in result.process_executions
        )
        assert "b9.lis" in result.raw_artifact_paths
        assert "run_result.json" in result.raw_artifact_paths
        assert all(Path(path).is_file() for path in result.raw_artifact_paths.values())

    assert first.run_id != second.run_id
    assert first.execution_workspace != second.execution_workspace
    assert str(first.execution_workspace).isascii()
    assert str(second.execution_workspace).isascii()

    reference = parse_b9_listing(OFFICIAL_CASE / "b9.lis")
    first_comparison = compare_profiles(reference, first.parsed_profile)
    repeat_comparison = compare_profiles(first.parsed_profile, second.parsed_profile)
    assert first_comparison["profile_rows"] == 35
    assert first_comparison["logical_fields"] == 13
    assert first_comparison["numeric_values_compared"] == 350
    assert first_comparison["max_absolute_error"] == 0.0
    assert first_comparison["max_relative_error"] == 0.0
    assert first_comparison["all_within_field_print_tolerance"] is True
    assert repeat_comparison["max_absolute_error"] == 0.0
    assert repeat_comparison["max_relative_error"] == 0.0
    assert _tree_fingerprint(OFFICIAL_ROOT) == before
