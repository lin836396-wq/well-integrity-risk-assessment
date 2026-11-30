"""Experimental local adapter for the EPA DEGADIS 2.1 dated 12260 executables.

This package is physically and contractually separate from the frozen Gaussian
kernel.  It accepts prepared native DEGADIS input files, not M3InputSnapshot.
"""

from .executable_locator import (
    DEFAULT_EXECUTABLE_SHA256,
    DegadisExecutables,
    ExecutableValidationError,
    locate_official_executables,
)
from .results import DegadisExecutionResult, ExecutionStatus
from .service import NativeCaseFiles, run_prepared_native_case

__all__ = [
    "DEFAULT_EXECUTABLE_SHA256",
    "DegadisExecutables",
    "DegadisExecutionResult",
    "ExecutionStatus",
    "ExecutableValidationError",
    "NativeCaseFiles",
    "locate_official_executables",
    "run_prepared_native_case",
]
