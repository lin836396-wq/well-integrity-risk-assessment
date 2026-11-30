"""Controlled DEG1 -> DEG2S execution with explicit failure gates."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from .executable_locator import DegadisExecutables
from .results import ExecutionStatus, ProcessExecution
from .workspace import PreparedWorkspace


@dataclass(frozen=True)
class SolverChainExecution:
    status: ExecutionStatus
    processes: tuple[ProcessExecution, ...]
    listing_path: Path | None
    error_code: str | None
    error_message: str | None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decode_output(data: bytes | None) -> str:
    if not data:
        return ""
    for encoding in ("ascii", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


class SolverStartError(OSError):
    """The Windows process could not be created."""


def execute_process(
    command: Sequence[str],
    *,
    cwd: str | Path,
    timeout_seconds: float,
    stdout_path: str | Path,
    stderr_path: str | Path,
    cancel_check=None,
) -> tuple[int | None, bool, str, str, str, str, float]:
    """Execute a process without a shell and terminate it safely on timeout."""

    started_at = _utc_now()
    started = time.perf_counter()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if cancel_check and cancel_check():
        raise InterruptedError("已取消重气诊断，未发布结果。")
    try:
        child = subprocess.Popen(list(command), cwd=Path(cwd), stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, creationflags=creationflags)
    except OSError as exc:
        raise SolverStartError(f"无法启动 {command[0]}（工作目录 {cwd}）：{exc}") from exc
    with child as process:
        try:
            timed_out = False
            while True:
                if cancel_check and cancel_check():
                    raise InterruptedError("已取消重气诊断，未发布结果。")
                remaining = timeout_seconds - (time.perf_counter() - started)
                if remaining <= 0:
                    process.kill()
                    stdout, stderr = process.communicate()
                    exit_code, timed_out = None, True
                    break
                try:
                    stdout, stderr = process.communicate(timeout=min(remaining, 0.15) if cancel_check else remaining)
                    exit_code = process.returncode
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
    finished_at = _utc_now()
    duration = time.perf_counter() - started
    Path(stdout_path).write_bytes(stdout)
    Path(stderr_path).write_bytes(stderr)
    return (
        exit_code,
        timed_out,
        _decode_output(stdout),
        _decode_output(stderr),
        started_at,
        finished_at,
        duration,
    )


def _contains_trap(texts: Sequence[str], files: Sequence[Path]) -> bool:
    if any("TRAP" in text.upper() for text in texts):
        return True
    for path in files:
        if path.is_file() and b"TRAP" in path.read_bytes().upper():
            return True
    return False


def run_stage(
    *,
    stage: str,
    executable: Path,
    workspace: PreparedWorkspace,
    timeout_seconds: float,
    required_suffixes: Sequence[str],
    cancel_check=None,
) -> ProcessExecution:
    command = (str(executable), workspace.case_stem)
    stdout_path = workspace.path / f"{stage}.stdout.txt"
    stderr_path = workspace.path / f"{stage}.stderr.txt"
    (
        exit_code,
        timed_out,
        stdout,
        stderr,
        started_at,
        finished_at,
        duration,
    ) = execute_process(
        command,
        cwd=workspace.path,
        timeout_seconds=timeout_seconds,
        stdout_path=stdout_path,
        stderr_path=stderr_path,
        cancel_check=cancel_check,
    )
    required = {
        suffix: (
            (workspace.path / f"{workspace.case_stem}.{suffix}").is_file()
            and (workspace.path / f"{workspace.case_stem}.{suffix}").stat().st_size > 0
        )
        for suffix in required_suffixes
    }
    files_for_trap = [
        workspace.path / f"{workspace.case_stem}.{suffix}"
        for suffix in required_suffixes
    ]
    trap_found = _contains_trap((stdout, stderr), files_for_trap)
    if timed_out:
        status = ExecutionStatus.TIMED_OUT
    elif exit_code != 0 or trap_found or not all(required.values()):
        status = ExecutionStatus.FAILED
    else:
        status = ExecutionStatus.SUCCEEDED
    return ProcessExecution(
        stage=stage,
        command=command,
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        duration_seconds=duration,
        exit_code=exit_code,
        timed_out=timed_out,
        trap_found=trap_found,
        stdout_path=str(stdout_path),
        stderr_path=str(stderr_path),
        required_outputs=required,
    )


def _failure_from_stage(stage: ProcessExecution) -> tuple[str, str]:
    if stage.timed_out:
        return (
            "degadis_process_timeout",
            f"{stage.stage} exceeded the configured timeout and was terminated.",
        )
    if stage.exit_code not in (0, None):
        return (
            "degadis_process_nonzero_exit",
            f"{stage.stage} exited with code {stage.exit_code}.",
        )
    if stage.trap_found:
        return ("degadis_trap_detected", f"{stage.stage} emitted TRAP text.")
    missing = [name for name, present in stage.required_outputs.items() if not present]
    return (
        "degadis_required_output_missing",
        f"{stage.stage} did not produce non-empty required outputs: {missing}.",
    )


def _combine_listing(workspace: PreparedWorkspace) -> Path:
    scl = workspace.path / f"{workspace.case_stem}.scl"
    sr3 = workspace.path / f"{workspace.case_stem}.Sr3"
    listing = workspace.path / f"{workspace.case_stem}.lis"
    content = scl.read_bytes() + sr3.read_bytes() + b"\x1a"
    listing.write_bytes(content)
    if listing.stat().st_size <= 1:
        raise OSError("Combined DEGADIS listing is empty.")
    return listing


def run_solver_chain(
    executables: DegadisExecutables,
    workspace: PreparedWorkspace,
    *,
    timeout_seconds: float,
    cancel_check=None,
    stage_runner: Callable[..., ProcessExecution] = run_stage,
) -> SolverChainExecution:
    """Run DEG1 then DEG2S; DEG2S is never invoked after a DEG1 failure."""

    deg1 = stage_runner(
        stage="DEG1",
        executable=executables.deg1,
        workspace=workspace,
        timeout_seconds=timeout_seconds,
        **({"cancel_check": cancel_check} if cancel_check else {}),
        required_suffixes=("scl", "tr2"),
    )
    if deg1.status is not ExecutionStatus.SUCCEEDED:
        code, message = _failure_from_stage(deg1)
        return SolverChainExecution(
            status=deg1.status,
            processes=(deg1,),
            listing_path=None,
            error_code=code,
            error_message=message,
        )

    deg2s = stage_runner(
        stage="DEG2S",
        executable=executables.deg2s,
        workspace=workspace,
        timeout_seconds=timeout_seconds,
        **({"cancel_check": cancel_check} if cancel_check else {}),
        required_suffixes=("Sr3",),
    )
    if deg2s.status is not ExecutionStatus.SUCCEEDED:
        code, message = _failure_from_stage(deg2s)
        return SolverChainExecution(
            status=deg2s.status,
            processes=(deg1, deg2s),
            listing_path=None,
            error_code=code,
            error_message=message,
        )

    try:
        listing = _combine_listing(workspace)
    except OSError as exc:
        return SolverChainExecution(
            status=ExecutionStatus.FAILED,
            processes=(deg1, deg2s),
            listing_path=None,
            error_code="degadis_listing_build_failed",
            error_message=str(exc),
        )
    return SolverChainExecution(
        status=ExecutionStatus.SUCCEEDED,
        processes=(deg1, deg2s),
        listing_path=listing,
        error_code=None,
        error_message=None,
    )
