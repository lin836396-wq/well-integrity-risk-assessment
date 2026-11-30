"""Locate and authenticate the archived EPA DEGADIS executables."""

from __future__ import annotations

import sys
import hashlib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping


DEFAULT_EXECUTABLE_SHA256: Mapping[str, str] = MappingProxyType(
    {
        "DEG1.exe": "bf1056139b848a14847e7fff0c8ce4d864250e2582632b1a40be9bf52f129666",
        "DEG2S.exe": "73de4c0964068682e0e40fe4cbe53005bfe0e79ff768095c5aaeb38d54b3e8af",
    }
)

PRECISION_EXECUTABLE = "DEG2S_precise.exe"
PRECISION_SHA256 = "069575a35086c89798fc1bd030cb4827410705ff8086b8aa2a0b7b541264e595"


class ExecutableValidationError(ValueError):
    """Raised when the configured executable backend is missing or untrusted."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DegadisExecutables:
    deg1: Path
    deg2s: Path
    sha256: Mapping[str, str]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def diagnostic_resource_paths():
    """Resolve dependencies from the current distribution, independent of cwd."""
    if getattr(sys, "frozen", False):
        executables = controls = Path(sys._MEIPASS) / "solvers" / "degadis"
    else:
        official = Path(__file__).resolve().parents[5] / "01_项目技术文档" / "09_DEGADIS官方参考资料_12260" / "extracted"
        executables = official / "Degexe"
        controls = official / "DegTestcases"
    return dict(executable_directory=str(executables), er1_path=str(controls / "EXAMPLE.ER1"),
                er2_path=str(controls / "EXAMPLE.ER2"))


def locate_official_executables(
    directory: str | Path,
    *,
    allowlist: Mapping[str, str] = DEFAULT_EXECUTABLE_SHA256,
    precise_stations: bool = False,
) -> DegadisExecutables:
    """Authenticate both stages, including the source-built station writer when selected."""

    base = Path(directory).expanduser().resolve()
    if not base.is_dir():
        raise ExecutableValidationError(
            "degadis_executable_directory_missing",
            f"找不到 DEG1.exe、DEG2S.exe 的程序目录： {base}",
        )

    second = PRECISION_EXECUTABLE if precise_stations else "DEG2S.exe"
    paths = {"DEG1.exe": base / "DEG1.exe", second: base / second}
    if precise_stations and not getattr(sys, "frozen", False):
        paths[second] = Path(__file__).resolve().parents[4] / "native" / "degadis" / second
    hashes: dict[str, str] = {}
    for name, path in paths.items():
        if not path.is_file():
            raise ExecutableValidationError(
                "degadis_executable_missing",
                f"缺少求解程序，请核对程序目录： {path}",
            )
        expected = PRECISION_SHA256 if name == PRECISION_EXECUTABLE else allowlist.get(name)
        if expected is None:
            raise ExecutableValidationError(
                "degadis_executable_not_whitelisted",
                f"No SHA-256 whitelist entry exists for {name}.",
            )
        actual = sha256_file(path)
        if actual.lower() != expected.lower():
            raise ExecutableValidationError(
                "degadis_executable_hash_mismatch",
                f"SHA-256 mismatch for {name}: expected {expected.lower()}, got {actual.lower()}.",
            )
        hashes[name] = actual.lower()

    return DegadisExecutables(
        deg1=paths["DEG1.exe"],
        deg2s=paths[second],
        sha256=MappingProxyType(hashes),
    )
