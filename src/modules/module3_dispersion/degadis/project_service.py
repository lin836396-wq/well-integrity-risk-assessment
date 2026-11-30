"""Project-form diagnostic input to official DEGADIS execution workflow."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import math
from pathlib import Path
from typing import Any

from .executable_locator import sha256_file
from .native_input import NativeInputError, map_project_to_native, write_native_input
from .project_input import DiagnosticProjectInput
from .properties import PropertyPreprocessResult, preprocess_single_phase
from .results import DegadisExecutionResult
from .service import run_prepared_native_case
from .workspace import NativeCaseFiles


ER1_SHA256 = "a2a2d85b1769423024a2e12a92c5a0b3afcc096e5bf9c1a3612a73c9ccb5111e"
ER2_SHA256 = "b59730b8f1cd2ab645614c22a7c051292097439f7647a623d8ea81f13cb253e7"
WORKFLOW_VERSION = "degadis_project_diagnostic_workflow_v0.1"


@dataclass(frozen=True)
class ProjectDiagnosticRunResult:
    workflow_version: str
    status: str
    project_input: DiagnosticProjectInput
    preprocessing: PropertyPreprocessResult
    native_parameters: dict[str, Any] | None
    native_input_path: str | None
    native_input_sha256: str | None
    native_field_checks: tuple[dict[str, Any], ...]
    execution: DegadisExecutionResult | None
    errors: tuple[dict[str, str], ...]
    coverage_attempts: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_version": self.workflow_version,
            "status": self.status,
            "project_input": self.project_input.to_dict(),
            "preprocessing": self.preprocessing.to_dict(),
            "native_parameters": self.native_parameters,
            "native_input_path": self.native_input_path,
            "native_input_sha256": self.native_input_sha256,
            "native_field_checks": list(self.native_field_checks),
            "execution": self.execution.to_dict() if self.execution else None,
            "errors": list(self.errors),
            "coverage_attempts": list(self.coverage_attempts),
        }


def diagnostic_failure(result: ProjectDiagnosticRunResult) -> str:
    stages = {"artifact_preparation":"结果目录无法写入", "artifact_archive":"结果归档失败",
              "workspace_preparation":"工作目录或配套输入准备失败", "executable_validation":"求解程序检查失败",
              "process_start":"求解进程启动失败", "process_execution":"无法执行求解进程", "result_parsing":"无法读取完整沿程剖面",
              "result_validation":"求解结果文件不完整", "native_generation":"求解输入准备失败"}
    codes = {"degadis_process_timeout":"求解超时，已终止进程",
             "degadis_process_nonzero_exit":"求解进程异常退出", "degadis_trap_detected":"求解程序报告异常",
             "degadis_required_output_missing":"求解未生成完整输出"}
    messages = []
    for issue in result.errors:
        stage = issue.get("stage") or issue.get("category")
        label = codes.get(issue["code"], stages.get(stage, "诊断输入未通过校验"))
        messages.append(f"{label}：{issue['message']} [{issue['code']}]")
    return "；".join(messages) or f"诊断未完成（{result.status}）"


def run_project_diagnostic_case(
    project: DiagnosticProjectInput,
    *,
    native_input_path: str | Path,
    executable_directory: str | Path,
    er1_path: str | Path,
    er2_path: str | Path,
    workspace_base: str | Path | None = None,
    artifact_root: str | Path | None = None,
    timeout_seconds: float = 60.0,
    cancel_check=None,
) -> ProjectDiagnosticRunResult:
    preprocessing = preprocess_single_phase(project)
    if not preprocessing.eligible_for_degadis:
        return ProjectDiagnosticRunResult(
            workflow_version=WORKFLOW_VERSION,
            status=preprocessing.status,
            project_input=project,
            preprocessing=preprocessing,
            native_parameters=None,
            native_input_path=None,
            native_input_sha256=None,
            native_field_checks=(),
            execution=None,
            errors=tuple(item.to_dict() for item in preprocessing.errors),
        )
    attempts = []
    try:
        native_parameters = map_project_to_native(project, preprocessing)
        target = 0.0
        if not project.diagnostic_only:
            speed = math.hypot(project.wind_x_m_s, project.wind_y_m_s)
            target = max(0.0, max(
                ((x - project.source_x_m) * project.wind_x_m_s
                 + (y - project.source_y_m) * project.wind_y_m_s) / speed
                for x in (project.domain_x_min_m, project.domain_x_max_m)
                for y in (project.domain_y_min_m, project.domain_y_max_m)))
        for attempt in range(7):
            if cancel_check and cancel_check():
                raise InterruptedError("DEGADIS calculation cancelled")
            candidate = Path(native_input_path)
            if not project.diagnostic_only:
                candidate = candidate.parent / f"coverage_{attempt}" / candidate.name
            native_hash, checks = write_native_input(candidate, native_parameters)
            case = NativeCaseFiles(
                case_stem="dgdiag1", input_file=candidate,
                er1_file=Path(er1_path), er2_file=Path(er2_path),
                expected_sha256={"inp": native_hash, "er1": ER1_SHA256, "er2": ER2_SHA256},
            )
            execution = run_prepared_native_case(
                case, executable_directory=executable_directory,
                timeout_seconds=timeout_seconds,
                **({"cancel_check":cancel_check} if cancel_check else {}),
                workspace_base=workspace_base, artifact_root=artifact_root,
                precise_stations=not project.diagnostic_only,
            )
            rows = execution.parsed_profile.rows if execution.parsed_profile else ()
            last = rows[-1].distance_m if rows else 0.0
            attempts.append(dict(run_id=execution.run_id,
                stop_mole_fraction=native_parameters.solver_stop_mole_fraction,
                target_downwind_m=target, last_station_m=last,
                input_path=str(candidate.resolve()),
                execution_status=execution.execution_status.value))
            if (project.diagnostic_only or execution.execution_status.value != "succeeded"
                    or last >= target or attempt == 6):
                break
            native_parameters = replace(native_parameters,
                solver_stop_mole_fraction=native_parameters.solver_stop_mole_fraction / 10.0)
        native_hash, checks = write_native_input(native_input_path, native_parameters)
    except InterruptedError:
        raise
    except (NativeInputError, OSError) as exc:
        return ProjectDiagnosticRunResult(
            workflow_version=WORKFLOW_VERSION,
            status="failed",
            project_input=project,
            preprocessing=preprocessing,
            native_parameters=None,
            native_input_path=str(native_input_path),
            native_input_sha256=sha256_file(native_input_path) if Path(native_input_path).is_file() else None,
            native_field_checks=(),
            execution=None,
            errors=({"code": getattr(exc, "code", "native_input_io_error"), "field": "native_input", "message": str(exc), "category": "native_generation"},),
        )
    return ProjectDiagnosticRunResult(
        workflow_version=WORKFLOW_VERSION,
        status=execution.execution_status.value,
        project_input=project,
        preprocessing=preprocessing,
        native_parameters=native_parameters.to_dict(),
        native_input_path=str(Path(native_input_path).resolve()),
        native_input_sha256=native_hash,
        native_field_checks=tuple(item.to_dict() for item in checks),
        execution=execution,
        errors=tuple(asdict(item) for item in execution.errors),
        coverage_attempts=tuple(attempts),
    )


__all__ = ["ProjectDiagnosticRunResult", "run_project_diagnostic_case"]
