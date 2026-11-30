from __future__ import annotations

import inspect
from dataclasses import fields, replace
from pathlib import Path

import pytest

from modules.module3_dispersion.degadis.project_input import (
    fixed_v01_heavy_diagnostic_input,
)
from modules.module3_dispersion.degadis.project_service import (
    run_project_diagnostic_case,
)


def test_direct_construction_rejects_malformed_diagnostic_flag_before_service(
    tmp_path: Path,
) -> None:
    native = tmp_path / "must_not_exist.inp"
    with pytest.raises(TypeError, match="^diagnostic_only must be a strict boolean$"):
        replace(
            fixed_v01_heavy_diagnostic_input(),
            diagnostic_only="false",  # type: ignore[arg-type]
        )
    assert not native.exists()


def test_project_service_retains_defense_for_corrupted_instance(
    tmp_path: Path,
) -> None:
    valid = fixed_v01_heavy_diagnostic_input()
    project = object.__new__(type(valid))
    for item in fields(valid):
        value = "false" if item.name == "diagnostic_only" else getattr(valid, item.name)
        object.__setattr__(project, item.name, value)
    native = tmp_path / "must_not_exist.inp"
    result = run_project_diagnostic_case(
        project,
        native_input_path=native,
        executable_directory=tmp_path / "missing_bin",
        er1_path=tmp_path / "missing.er1",
        er2_path=tmp_path / "missing.er2",
    )
    assert result.status == "blocked"
    assert result.execution is None
    assert result.native_parameters is None
    assert result.native_input_path is None
    assert not native.exists()
    assert [error["code"] for error in result.errors] == [
        "diagnostic_only_type_invalid"
    ]
    assert result.errors[0]["category"] == "input_error"


def test_project_service_exposes_no_threshold_override_bypass() -> None:
    parameters = inspect.signature(run_project_diagnostic_case).parameters
    assert "experimental_density_ratio_min" not in parameters
    assert "experimental_near_dew_margin_pa" not in parameters
