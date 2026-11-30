"""Public service entry for already prepared native DEGADIS input files."""

from __future__ import annotations

import json
import math
import tempfile
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .executable_locator import (
    ExecutableValidationError,
    locate_official_executables,
    PRECISION_EXECUTABLE,
)
from .parser import DegadisParseError, parse_b9_listing
from .results import (
    DegadisExecutionResult,
    ExecutionIssue,
    ExecutionStatus,
    ProcessExecution,
)
from .runner import SolverStartError, run_solver_chain
from .workspace import (
    NativeCaseFiles,
    PreparedWorkspace,
    WorkspaceError,
    archive_workspace,
    prepare_workspace,
)


SOLVER_ID = "epa_degadis_native_exe"
SOLVER_VERSION = "2.1_12260"
from common.windows_io import io_path

ADAPTER_VERSION = "degadis_official_exe_adapter_v0.1"

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _artifact_paths(directory: Path) -> dict[str, str]:
    return {
        path.name: str(directory / path.name)
        for path in sorted(io_path(directory, child_room=32).iterdir(), key=lambda item: item.name.lower())
        if path.is_file()
    }


def _write_result(path: Path, result: DegadisExecutionResult) -> None:
    io_path(path).write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _remap_process_paths(
    processes: tuple[ProcessExecution, ...],
    source: Path,
    destination: Path,
) -> tuple[ProcessExecution, ...]:
    remapped = []
    for process in processes:
        stdout = destination / Path(process.stdout_path).relative_to(source)
        stderr = destination / Path(process.stderr_path).relative_to(source)
        remapped.append(
            replace(process, stdout_path=str(stdout), stderr_path=str(stderr))
        )
    return tuple(remapped)


def run_prepared_native_case(
    case: NativeCaseFiles,
    *,
    executable_directory: str | Path,
    timeout_seconds: float = 60.0,
    workspace_base: str | Path | None = None,
    artifact_root: str | Path | None = None,
    cancel_check=None,
    precise_stations: bool = False,
) -> DegadisExecutionResult:
    """Run prepared native files through DEG1 and DEG2S.

    This experimental V0.1 entry intentionally does not accept the Gaussian
    M3InputSnapshot and does not generate native inputs from project gas data.
    """

    started_at = _utc_now()
    fallback_run_id = f"dgrun_{uuid.uuid4().hex}"
    workspace: PreparedWorkspace | None = None
    executable_hashes: dict[str, str] = {}
    input_hashes: dict[str, str] = {}
    processes: tuple[ProcessExecution, ...] = ()
    parsed_profile = None
    errors: list[ExecutionIssue] = []
    warnings = [
        ExecutionIssue(
            code="experimental_local_official_exe_backend",
            message=("The archived DEG1 and source-built DEG2S with extended station output are enabled for local research validation."
                     if precise_stations else "The archived official executable backend is enabled only for local research validation."),
            stage="configuration",
        ),
        ExecutionIssue(
            code="official_exe_redistribution_unresolved",
            message="Official executable licensing and redistribution permission remain unresolved.",
            stage="configuration",
        ),
    ]
    status = ExecutionStatus.FAILED

    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0.0:
        errors.append(
            ExecutionIssue(
                code="degadis_timeout_invalid",
                message="timeout_seconds must be greater than zero.",
                stage="configuration",
            )
        )
        status = ExecutionStatus.BLOCKED
    else:
        try:
            io_stage = "artifact_preparation"
            if artifact_root is not None:
                target = io_path(artifact_root, child_room=32)
                target.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryFile(dir=target) as probe:
                    probe.write(b"ok")
            io_stage = "executable_validation"
            executables = locate_official_executables(executable_directory, precise_stations=precise_stations)
            executable_hashes = dict(executables.sha256)
            io_stage = "workspace_preparation"
            workspace = prepare_workspace(case, workspace_base=workspace_base)
            input_hashes = dict(workspace.input_hashes)
            io_stage = "process_execution"
            chain = run_solver_chain(
                executables,
                workspace,
                timeout_seconds=timeout_seconds,
                **({"cancel_check":cancel_check} if cancel_check else {}),
            )
            processes = chain.processes
            status = chain.status
            if chain.error_code:
                errors.append(
                    ExecutionIssue(
                        code=chain.error_code,
                        message=chain.error_message or "DEGADIS solver chain failed.",
                        stage=processes[-1].stage if processes else "execution",
                    )
                )
            elif chain.listing_path is None:
                status = ExecutionStatus.FAILED
                errors.append(
                    ExecutionIssue(
                        code="degadis_listing_missing",
                        message="Solver chain completed without a listing path.",
                        stage="result_validation",
                    )
                )
            else:
                try:
                    parsed_profile = parse_b9_listing(chain.listing_path)
                except DegadisParseError as exc:
                    status = ExecutionStatus.FAILED
                    errors.append(
                        ExecutionIssue(
                            code=exc.code,
                            message=str(exc),
                            stage="result_parsing",
                        )
                    )
        except ExecutableValidationError as exc:
            status = ExecutionStatus.BLOCKED
            errors.append(
                ExecutionIssue(code=exc.code, message=str(exc), stage="executable_validation")
            )
        except WorkspaceError as exc:
            status = ExecutionStatus.BLOCKED
            errors.append(
                ExecutionIssue(code=exc.code, message=str(exc), stage="workspace_preparation")
            )
        except SolverStartError as exc:
            status = ExecutionStatus.FAILED
            errors.append(ExecutionIssue(code="degadis_start_failed", message=str(exc), stage="process_start"))
        except InterruptedError:
            raise
        except OSError as exc:
            status = ExecutionStatus.FAILED
            errors.append(
                ExecutionIssue(
                    code="degadis_adapter_io_error",
                    message=str(exc),
                    stage=io_stage,
                )
            )

    finished_at = _utc_now()
    run_id = workspace.run_id if workspace else fallback_run_id
    raw_paths = _artifact_paths(workspace.path) if workspace else {}
    result = DegadisExecutionResult(
        run_id=run_id,
        solver_id=("epa_degadis_source_precision" if PRECISION_EXECUTABLE in executable_hashes else SOLVER_ID),
        solver_version=(SOLVER_VERSION + "_SSOUT_ES24.16E3" if PRECISION_EXECUTABLE in executable_hashes
                        else SOLVER_VERSION),
        adapter_version=ADAPTER_VERSION,
        execution_status=status,
        executable_hashes=executable_hashes,
        started_at=started_at,
        finished_at=finished_at,
        input_file_hashes=input_hashes,
        raw_artifact_paths=raw_paths,
        warnings=tuple(warnings),
        errors=tuple(errors),
        parsed_profile=parsed_profile,
        process_executions=processes,
        execution_workspace=str(workspace.path) if workspace else None,
    )

    if workspace:
        metadata_path = workspace.path / "run_result.json"
        result = replace(
            result,
            raw_artifact_paths={**result.raw_artifact_paths, metadata_path.name: str(metadata_path)},
        )
        _write_result(metadata_path, result)
        if artifact_root is not None:
            try:
                archived = archive_workspace(workspace, artifact_root)
                archived_paths = _artifact_paths(archived)
                result = replace(
                    result,
                    raw_artifact_paths=archived_paths,
                    process_executions=_remap_process_paths(
                        result.process_executions, workspace.path, archived
                    ),
                )
                _write_result(archived / "run_result.json", result)
            except (WorkspaceError, OSError) as exc:
                result = replace(
                    result,
                    execution_status=ExecutionStatus.FAILED,
                    errors=result.errors
                    + (
                        ExecutionIssue(
                            code=getattr(exc, "code", "degadis_artifact_archive_failed"),
                            message=str(exc),
                            stage="artifact_archive",
                        ),
                    ),
                )
                _write_result(metadata_path, result)
    return result


__all__ = ["NativeCaseFiles", "run_prepared_native_case"]
