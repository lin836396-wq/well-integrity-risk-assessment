from __future__ import annotations

import sys
from pathlib import Path
from types import MappingProxyType

from modules.module3_dispersion.degadis.executable_locator import DegadisExecutables
from modules.module3_dispersion.degadis.results import ExecutionStatus, ProcessExecution
from modules.module3_dispersion.degadis.runner import (
    execute_process,
    run_solver_chain,
    run_stage,
)
from modules.module3_dispersion.degadis.workspace import PreparedWorkspace


def test_execute_process_times_out_and_returns_without_hanging(tmp_path: Path) -> None:
    result = execute_process(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        cwd=tmp_path,
        timeout_seconds=0.05,
        stdout_path=tmp_path / "stdout.txt",
        stderr_path=tmp_path / "stderr.txt",
    )

    exit_code, timed_out, _, _, _, _, duration = result
    assert exit_code is None
    assert timed_out is True
    assert duration < 3.0
    assert (tmp_path / "stdout.txt").is_file()
    assert (tmp_path / "stderr.txt").is_file()


def test_timed_out_stage_returns_structured_timeout_status(tmp_path: Path) -> None:
    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
    workspace = PreparedWorkspace(
        run_id="dgrun_timeout",
        path=tmp_path,
        case_stem="sleeper.py",
        input_hashes=MappingProxyType({}),
    )

    stage = run_stage(
        stage="DEG1",
        executable=Path(sys.executable),
        workspace=workspace,
        timeout_seconds=0.05,
        required_suffixes=(),
    )

    assert stage.status is ExecutionStatus.TIMED_OUT
    assert stage.timed_out is True
    assert stage.exit_code is None


def test_deg1_failure_prevents_deg2s_execution(tmp_path: Path) -> None:
    workspace = PreparedWorkspace(
        run_id="dgrun_test",
        path=tmp_path,
        case_stem="b9",
        input_hashes=MappingProxyType({}),
    )
    executables = DegadisExecutables(
        deg1=tmp_path / "DEG1.exe",
        deg2s=tmp_path / "DEG2S.exe",
        sha256=MappingProxyType({}),
    )
    calls: list[str] = []

    def failed_stage(**kwargs: object) -> ProcessExecution:
        stage = str(kwargs["stage"])
        calls.append(stage)
        return ProcessExecution(
            stage=stage,
            command=(stage,),
            status=ExecutionStatus.FAILED,
            started_at="2026-01-01T00:00:00+00:00",
            finished_at="2026-01-01T00:00:01+00:00",
            duration_seconds=1.0,
            exit_code=7,
            timed_out=False,
            trap_found=False,
            stdout_path=str(tmp_path / "stdout.txt"),
            stderr_path=str(tmp_path / "stderr.txt"),
            required_outputs={"scl": False, "tr2": False},
        )

    chain = run_solver_chain(
        executables,
        workspace,
        timeout_seconds=1.0,
        stage_runner=failed_stage,
    )

    assert calls == ["DEG1"]
    assert len(chain.processes) == 1
    assert chain.status is ExecutionStatus.FAILED
    assert chain.error_code == "degadis_process_nonzero_exit"


def test_trap_is_structured_failure_and_prevents_deg2s(tmp_path: Path) -> None:
    workspace = PreparedWorkspace(
        run_id="dgrun_trap",
        path=tmp_path,
        case_stem="b9",
        input_hashes=MappingProxyType({}),
    )
    executables = DegadisExecutables(
        deg1=tmp_path / "DEG1.exe",
        deg2s=tmp_path / "DEG2S.exe",
        sha256=MappingProxyType({}),
    )
    calls: list[str] = []

    def trap_stage(**kwargs: object) -> ProcessExecution:
        stage = str(kwargs["stage"])
        calls.append(stage)
        return ProcessExecution(
            stage=stage,
            command=(stage,),
            status=ExecutionStatus.FAILED,
            started_at="2026-01-01T00:00:00+00:00",
            finished_at="2026-01-01T00:00:01+00:00",
            duration_seconds=1.0,
            exit_code=0,
            timed_out=False,
            trap_found=True,
            stdout_path=str(tmp_path / "stdout.txt"),
            stderr_path=str(tmp_path / "stderr.txt"),
            required_outputs={"scl": True, "tr2": True},
        )

    chain = run_solver_chain(
        executables,
        workspace,
        timeout_seconds=1.0,
        stage_runner=trap_stage,
    )

    assert calls == ["DEG1"]
    assert len(chain.processes) == 1
    assert chain.status is ExecutionStatus.FAILED
    assert chain.error_code == "degadis_trap_detected"


def test_missing_required_output_is_structured_failure(tmp_path: Path) -> None:
    workspace = PreparedWorkspace(
        run_id="dgrun_missing_output",
        path=tmp_path,
        case_stem="b9",
        input_hashes=MappingProxyType({}),
    )
    executables = DegadisExecutables(
        deg1=tmp_path / "DEG1.exe",
        deg2s=tmp_path / "DEG2S.exe",
        sha256=MappingProxyType({}),
    )

    def missing_output_stage(**kwargs: object) -> ProcessExecution:
        stage = str(kwargs["stage"])
        return ProcessExecution(
            stage=stage,
            command=(stage,),
            status=ExecutionStatus.FAILED,
            started_at="2026-01-01T00:00:00+00:00",
            finished_at="2026-01-01T00:00:01+00:00",
            duration_seconds=1.0,
            exit_code=0,
            timed_out=False,
            trap_found=False,
            stdout_path=str(tmp_path / "stdout.txt"),
            stderr_path=str(tmp_path / "stderr.txt"),
            required_outputs={"scl": True, "tr2": False},
        )

    chain = run_solver_chain(
        executables,
        workspace,
        timeout_seconds=1.0,
        stage_runner=missing_output_stage,
    )

    assert len(chain.processes) == 1
    assert chain.status is ExecutionStatus.FAILED
    assert chain.error_code == "degadis_required_output_missing"
