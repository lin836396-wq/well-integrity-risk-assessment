from __future__ import annotations

from pathlib import Path

import pytest

from modules.module3_dispersion.degadis.executable_locator import sha256_file
from modules.module3_dispersion.degadis.workspace import (
    NativeCaseFiles,
    WorkspaceError,
    prepare_workspace,
)


def _case(source: Path) -> NativeCaseFiles:
    source.mkdir(parents=True, exist_ok=True)
    paths = {}
    for logical, filename, content in (
        ("inp", "source.inp", b"input"),
        ("er1", "source.er1", b"er-one"),
        ("er2", "source.er2", b"er-two"),
    ):
        path = source / filename
        path.write_bytes(content)
        paths[logical] = path
    return NativeCaseFiles(
        case_stem="b9",
        input_file=paths["inp"],
        er1_file=paths["er1"],
        er2_file=paths["er2"],
        expected_sha256={key: sha256_file(path) for key, path in paths.items()},
    )


def test_workspace_is_ascii_isolated_and_preserves_input_hashes(tmp_path: Path) -> None:
    case = _case(tmp_path / "inputs")
    base = tmp_path / "work"

    first = prepare_workspace(case, workspace_base=base)
    second = prepare_workspace(case, workspace_base=base)

    assert first.path != second.path
    assert str(first.path).isascii()
    assert str(second.path).isascii()
    assert first.input_hashes == second.input_hashes
    assert (first.path / "b9.inp").read_bytes() == b"input"
    assert (first.path / "b9.er1").read_bytes() == b"er-one"
    assert (first.path / "b9.er2").read_bytes() == b"er-two"


def test_missing_native_input_is_a_structured_workspace_error(tmp_path: Path) -> None:
    case = _case(tmp_path / "inputs")
    case.input_file.unlink()

    with pytest.raises(WorkspaceError) as caught:
        prepare_workspace(case, workspace_base=tmp_path / "work")

    assert caught.value.code == "degadis_input_missing"


def test_native_input_hash_drift_is_blocked(tmp_path: Path) -> None:
    case = _case(tmp_path / "inputs")
    case.er1_file.write_bytes(b"changed")

    with pytest.raises(WorkspaceError) as caught:
        prepare_workspace(case, workspace_base=tmp_path / "work")

    assert caught.value.code == "degadis_input_hash_mismatch"


def test_non_ascii_workspace_base_is_rejected(tmp_path: Path) -> None:
    case = _case(tmp_path / "inputs")

    with pytest.raises(WorkspaceError) as caught:
        prepare_workspace(case, workspace_base=tmp_path / "中文工作目录")

    assert caught.value.code == "degadis_workspace_not_ascii"
