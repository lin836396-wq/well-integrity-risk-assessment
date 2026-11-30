"""Isolated ASCII workspace creation and native input staging."""

from __future__ import annotations

import re
import os
from contextlib import contextmanager
import shutil
import tempfile
import uuid
from common.windows_io import io_path
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .executable_locator import sha256_file


CASE_STEM = re.compile(r"^[A-Za-z0-9_]{1,8}$")


class WorkspaceError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class NativeCaseFiles:
    case_stem: str
    input_file: Path
    er1_file: Path
    er2_file: Path
    expected_sha256: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_file", Path(self.input_file))
        object.__setattr__(self, "er1_file", Path(self.er1_file))
        object.__setattr__(self, "er2_file", Path(self.er2_file))
        object.__setattr__(
            self,
            "expected_sha256",
            MappingProxyType(dict(self.expected_sha256)),
        )


@dataclass(frozen=True)
class PreparedWorkspace:
    run_id: str
    path: Path
    case_stem: str
    input_hashes: Mapping[str, str]


def _default_workspace_base() -> Path:
    return Path(tempfile.gettempdir()) / "degadis_adapter_v0_1"


@contextmanager
def isolated_native_directory(project_folder):
    """Create and own a unique writable ASCII staging root for a desktop task."""
    candidates = []
    try:
        candidates.append(Path(tempfile.gettempdir()))
    except FileNotFoundError:
        pass  # The project and per-user locations still need a write probe.
    candidates.append(Path(project_folder))
    for key in ("LOCALAPPDATA", "PUBLIC"):
        if os.environ.get(key):
            parent = Path(os.environ[key])
            candidates.extend([parent / "Temp", parent / "Documents"])
    if os.name == "nt" and os.environ.get("SystemRoot"):
        candidates.append(Path(os.environ["SystemRoot"]) / "Temp")
    attempts = []
    for parent in dict.fromkeys(candidates):
        if not str(parent.resolve()).isascii() or not parent.is_dir():
            attempts.append(f"{parent}（非 ASCII 或不存在）")
            continue
        try:
            owned = tempfile.TemporaryDirectory(prefix="wsr_dg_", dir=parent)
        except OSError as exc:
            attempts.append(f"{parent}（{exc}）")
            continue
        with owned as name:
            yield Path(name)
        return
    raise WorkspaceError("degadis_no_writable_workspace",
                         "找不到可写的 ASCII 工作位置，请配置当前用户可写的 TEMP 目录。" + "；".join(attempts))


def _validate_source(
    logical_name: str,
    path: Path,
    expected_sha256: Mapping[str, str],
) -> str:
    purpose = {"inp":"求解输入", "er1":"第一阶段控制文件 ER1", "er2":"稳态阶段控制文件 ER2"}[logical_name]
    if not path.is_file():
        raise WorkspaceError(
            "degadis_input_missing",
            f"缺少{purpose}：{path}。请核对文件位置。",
        )
    if path.stat().st_size <= 0:
        raise WorkspaceError(
            "degadis_input_empty",
            f"Required native input is empty: {logical_name} ({path}).",
        )
    expected = expected_sha256.get(logical_name)
    if expected is None:
        raise WorkspaceError(
            "degadis_input_hash_not_supplied",
            f"Expected SHA-256 is required for native input {logical_name}.",
        )
    actual = sha256_file(path)
    if actual.lower() != expected.lower():
        raise WorkspaceError(
            "degadis_input_hash_mismatch",
            f"SHA-256 mismatch for {logical_name}: expected {expected.lower()}, got {actual.lower()}.",
        )
    return actual.lower()


def prepare_workspace(
    case: NativeCaseFiles,
    *,
    workspace_base: str | Path | None = None,
) -> PreparedWorkspace:
    """Validate native inputs, then copy them into a unique ASCII work directory."""

    if not CASE_STEM.fullmatch(case.case_stem):
        raise WorkspaceError(
            "degadis_case_stem_invalid",
            "case_stem must contain 1-8 ASCII letters, digits, or underscores.",
        )

    sources = {
        "inp": io_path(case.input_file).resolve(),
        "er1": case.er1_file.resolve(),
        "er2": case.er2_file.resolve(),
    }
    verified = {
        name: _validate_source(name, path, case.expected_sha256)
        for name, path in sources.items()
    }

    base = Path(workspace_base).resolve() if workspace_base else _default_workspace_base().resolve()
    if not str(base).isascii():
        raise WorkspaceError(
            "degadis_workspace_not_ascii",
            f"DEGADIS execution workspace must have an entirely ASCII path: {base}",
        )
    base.mkdir(parents=True, exist_ok=True)
    run_id = f"dgrun_{uuid.uuid4().hex}"
    run_dir = base / run_id
    run_dir.mkdir()
    if not str(run_dir).isascii():
        raise WorkspaceError(
            "degadis_workspace_not_ascii",
            f"Generated DEGADIS workspace is not ASCII: {run_dir}",
        )

    destinations = {
        "inp": run_dir / f"{case.case_stem}.inp",
        "er1": run_dir / f"{case.case_stem}.er1",
        "er2": run_dir / f"{case.case_stem}.er2",
    }
    try:
        for name, source in sources.items():
            shutil.copy2(source, destinations[name])
            copied_hash = sha256_file(destinations[name])
            if copied_hash != verified[name]:
                raise WorkspaceError(
                    "degadis_staged_input_hash_mismatch",
                    f"Staged input changed during copy: {name}.",
                )
    except Exception:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise

    return PreparedWorkspace(
        run_id=run_id,
        path=run_dir,
        case_stem=case.case_stem,
        input_hashes=MappingProxyType(verified),
    )


def archive_workspace(workspace: PreparedWorkspace, artifact_root: str | Path) -> Path:
    """Copy a completed native workspace to durable storage without overwriting."""

    destination_root = Path(artifact_root).resolve()
    storage_root = io_path(destination_root, child_room=96)
    storage_root.mkdir(parents=True, exist_ok=True)
    destination = destination_root / workspace.run_id
    storage_destination = storage_root / workspace.run_id
    if storage_destination.exists():
        raise WorkspaceError(
            "degadis_artifact_collision",
            f"Artifact directory already exists: {destination}",
        )
    # Stage as a short sibling. A nested copy of the UUID path can exceed
    # Windows path limits even when the final destination is fully accessible.
    staging = Path(tempfile.mkdtemp(prefix=".dg_", dir=storage_root))
    try:
        shutil.copytree(workspace.path, staging, dirs_exist_ok=True)
        staging.rename(storage_destination)
    finally:
        if staging.is_dir():
            shutil.rmtree(staging)
    return destination
