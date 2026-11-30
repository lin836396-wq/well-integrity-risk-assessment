from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from modules.module3_dispersion.degadis.executable_locator import (
    DEFAULT_EXECUTABLE_SHA256,
    ExecutableValidationError,
    locate_official_executables,
)


PROJECT_ROOT = Path(__file__).resolve().parents[5]
OFFICIAL_BIN = (
    PROJECT_ROOT
    / "01_项目技术文档"
    / "09_DEGADIS官方参考资料_12260"
    / "extracted"
    / "Degexe"
)


def _copy_executables(destination: Path) -> None:
    destination.mkdir()
    for name in ("DEG1.exe", "DEG2S.exe"):
        shutil.copy2(OFFICIAL_BIN / name, destination / name)


def test_locator_accepts_only_the_archived_official_hashes(tmp_path: Path) -> None:
    copied = tmp_path / "bin"
    _copy_executables(copied)

    located = locate_official_executables(copied)

    assert located.sha256 == DEFAULT_EXECUTABLE_SHA256
    assert located.deg1 == copied.resolve() / "DEG1.exe"
    assert located.deg2s == copied.resolve() / "DEG2S.exe"


def test_locator_blocks_an_executable_not_in_the_hash_whitelist(tmp_path: Path) -> None:
    copied = tmp_path / "bin"
    _copy_executables(copied)
    with (copied / "DEG1.exe").open("ab") as stream:
        stream.write(b"not-the-approved-binary")

    with pytest.raises(ExecutableValidationError) as caught:
        locate_official_executables(copied)

    assert caught.value.code == "degadis_executable_hash_mismatch"
