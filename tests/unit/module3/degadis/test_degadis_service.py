from __future__ import annotations

import shutil
from pathlib import Path

from modules.module3_dispersion.degadis import ExecutionStatus
from modules.module3_dispersion.degadis.executable_locator import sha256_file
from modules.module3_dispersion.degadis.service import (
    NativeCaseFiles,
    run_prepared_native_case,
)


PROJECT_ROOT = Path(__file__).resolve().parents[5]
OFFICIAL_BIN = (
    PROJECT_ROOT
    / "01_项目技术文档"
    / "09_DEGADIS官方参考资料_12260"
    / "extracted"
    / "Degexe"
)


def test_missing_input_returns_structured_failure_instead_of_printing_only(
    tmp_path: Path,
) -> None:
    er1 = tmp_path / "source.er1"
    er2 = tmp_path / "source.er2"
    er1.write_bytes(b"er1")
    er2.write_bytes(b"er2")
    case = NativeCaseFiles(
        case_stem="b9",
        input_file=tmp_path / "missing.inp",
        er1_file=er1,
        er2_file=er2,
        expected_sha256={
            "inp": "0" * 64,
            "er1": sha256_file(er1),
            "er2": sha256_file(er2),
        },
    )

    result = run_prepared_native_case(
        case,
        executable_directory=OFFICIAL_BIN,
        workspace_base=tmp_path / "work",
    )

    assert result.execution_status is ExecutionStatus.BLOCKED
    assert result.parsed_profile is None
    assert [issue.code for issue in result.errors] == ["degadis_input_missing"]
    assert result.process_executions == ()


def test_invalid_timeout_returns_structured_block_without_starting_a_process(
    tmp_path: Path,
) -> None:
    placeholder = tmp_path / "placeholder"
    placeholder.write_bytes(b"x")
    case = NativeCaseFiles(
        case_stem="b9",
        input_file=placeholder,
        er1_file=placeholder,
        er2_file=placeholder,
        expected_sha256={"inp": "x", "er1": "x", "er2": "x"},
    )

    result = run_prepared_native_case(
        case,
        executable_directory=tmp_path,
        timeout_seconds=0.0,
    )

    assert result.execution_status is ExecutionStatus.BLOCKED
    assert [issue.code for issue in result.errors] == ["degadis_timeout_invalid"]
    assert result.process_executions == ()


def test_unapproved_executable_hash_returns_structured_block(tmp_path: Path) -> None:
    copied_bin = tmp_path / "bin"
    copied_bin.mkdir()
    for name in ("DEG1.exe", "DEG2S.exe"):
        shutil.copy2(OFFICIAL_BIN / name, copied_bin / name)
    with (copied_bin / "DEG1.exe").open("ab") as stream:
        stream.write(b"hash-drift")
    placeholder = tmp_path / "placeholder"
    placeholder.write_bytes(b"x")
    digest = sha256_file(placeholder)
    case = NativeCaseFiles(
        case_stem="b9",
        input_file=placeholder,
        er1_file=placeholder,
        er2_file=placeholder,
        expected_sha256={"inp": digest, "er1": digest, "er2": digest},
    )

    result = run_prepared_native_case(
        case,
        executable_directory=copied_bin,
        workspace_base=tmp_path / "work",
    )

    assert result.execution_status is ExecutionStatus.BLOCKED
    assert [issue.code for issue in result.errors] == [
        "degadis_executable_hash_mismatch"
    ]
    assert result.process_executions == ()
