from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .contracts import ContractModel, NonEmptyString, TNO_DATASET_SCHEMA_VERSION, _error, _number
from .errors import Module4CalculationError


class TnoPoint(ContractModel):
    rbar: float
    dpbar: float

    @field_validator("rbar", "dpbar", mode="before")
    @classmethod
    def strict_numbers(cls, value: Any, info: Any) -> Any:
        return _number(value, info.field_name)

    @model_validator(mode="after")
    def validate_positive(self):
        if self.rbar <= 0.0 or self.dpbar <= 0.0:
            raise _error("tno_point_invalid", "curves", "rbar and dpbar must be greater than zero.")
        return self


class TnoCurve(ContractModel):
    r0: int
    points: tuple[TnoPoint, ...] = Field(min_length=2)

    @field_validator("r0", mode="before")
    @classmethod
    def strict_r0(cls, value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int):
            raise _error("r0_invalid", "r0", "R0 must be an integer from 1 to 10.")
        return value

    @model_validator(mode="after")
    def validate_curve(self):
        if not 1 <= self.r0 <= 10:
            raise _error("r0_invalid", "r0", "R0 must be an integer from 1 to 10.")
        if any(right.rbar <= left.rbar for left, right in zip(self.points, self.points[1:])):
            raise _error("tno_rbar_not_increasing", "points", "rbar must be strictly increasing.")
        if any(right.dpbar > left.dpbar for left, right in zip(self.points, self.points[1:])):
            raise _error("tno_dpbar_not_monotonic", "points", "dpbar must be monotonically non-increasing.")
        return self


class TnoCurveDataset(ContractModel):
    schema_version: Literal["m4_tno_curve_dataset_v1.0"] = TNO_DATASET_SCHEMA_VERSION
    model: Literal["TNO_Sachs_D1"]
    version: NonEmptyString
    dataset_version: NonEmptyString | None = None
    source_standard: NonEmptyString | None = None
    source_page: NonEmptyString | None = None
    source_file_name: NonEmptyString | None = None
    source_sha256: NonEmptyString | None = None
    source_page_image_file_name: NonEmptyString | None = None
    source_page_image_sha256: NonEmptyString | None = None
    digitization_method: NonEmptyString | None = None
    engineering_confirmation_basis: NonEmptyString | None = None
    created_at: NonEmptyString | None = None
    engineering_confirmed: bool
    curves: tuple[TnoCurve, ...] = Field(min_length=10, max_length=10)

    @field_validator("engineering_confirmed", mode="before")
    @classmethod
    def strict_bool(cls, value: Any) -> Any:
        if type(value) is not bool:
            raise _error("input_type_error", "engineering_confirmed", "A strict JSON/Python boolean is required.")
        return value

    @model_validator(mode="after")
    def validate_complete(self):
        ids = [curve.r0 for curve in self.curves]
        if len(set(ids)) != len(ids) or set(ids) != set(range(1, 11)):
            raise _error("tno_dataset_incomplete", "curves", "The dataset must contain exactly one curve for every R0 from 1 through 10.")
        if self.dataset_version is not None and self.dataset_version != self.version:
            raise _error("tno_dataset_version_mismatch", "dataset_version", "dataset_version must match version.")
        for field_name in ("source_sha256", "source_page_image_sha256"):
            value = getattr(self, field_name)
            if value is not None and (len(value) != 64 or any(character not in "0123456789abcdefABCDEF" for character in value)):
                raise _error("sha256_invalid", field_name, f"{field_name} must contain exactly 64 hexadecimal characters.")
        object.__setattr__(self, "curves", tuple(sorted(self.curves, key=lambda curve: curve.r0)))
        return self


FORMAL_TNO_DATASET_PATH = Path(__file__).with_name("data") / "tno_sachs_d1_gbt37243_2019_v1.json"


def load_formal_tno_dataset(path: str | Path = FORMAL_TNO_DATASET_PATH) -> TnoCurveDataset:
    """Load and defensively validate the project-approved external TNO data asset."""
    try:
        return TnoCurveDataset.from_json_file(path)
    except (OSError, ValueError) as exc:
        raise Module4CalculationError("tno_dataset_load_failed", "dataset", f"Unable to load TNO curve dataset: {exc}") from exc


def _curve(dataset: TnoCurveDataset, r0: int, *, engineering_use: bool) -> TnoCurve:
    if type(dataset) is not TnoCurveDataset:
        raise Module4CalculationError("input_contract_error", "dataset", "TnoCurveDataset is required.")
    checked = TnoCurveDataset.model_validate(dataset.model_dump(mode="python"))
    if engineering_use and not checked.engineering_confirmed:
        raise Module4CalculationError("tno_dataset_not_engineering_confirmed", "engineering_confirmed", "Unconfirmed TNO data cannot be used for engineering calculation.")
    if isinstance(r0, bool) or not isinstance(r0, int) or not 1 <= r0 <= 10:
        raise Module4CalculationError("r0_invalid", "r0", "R0 must be an integer from 1 to 10.")
    return checked.curves[r0 - 1]


def _log_log(x: float, x1: float, y1: float, x2: float, y2: float) -> float:
    return 10.0 ** (math.log10(y1) + (math.log10(x) - math.log10(x1)) / (math.log10(x2) - math.log10(x1)) * (math.log10(y2) - math.log10(y1)))


def dpbar_from_rbar(dataset: TnoCurveDataset, r0: int, rbar: float, *, engineering_use: bool = True) -> float:
    if isinstance(rbar, bool) or not isinstance(rbar, (int, float)) or not math.isfinite(rbar) or rbar <= 0.0:
        raise Module4CalculationError("tno_query_invalid", "rbar", "rbar must be a finite positive number.")
    curve = _curve(dataset, r0, engineering_use=engineering_use)
    if rbar < curve.points[0].rbar or rbar > curve.points[-1].rbar:
        raise Module4CalculationError("tno_query_out_of_range", "rbar", "TNO curve extrapolation is prohibited.")
    for point in curve.points:
        if rbar == point.rbar:
            return point.dpbar
    for left, right in zip(curve.points, curve.points[1:]):
        if left.rbar < rbar < right.rbar:
            return left.dpbar if left.dpbar == right.dpbar else _log_log(rbar, left.rbar, left.dpbar, right.rbar, right.dpbar)
    raise Module4CalculationError("tno_interpolation_failed", "rbar", "No interpolation interval was found.")


def rbar_from_dpbar(dataset: TnoCurveDataset, r0: int, dpbar: float, *, engineering_use: bool = True) -> float:
    if isinstance(dpbar, bool) or not isinstance(dpbar, (int, float)) or not math.isfinite(dpbar) or dpbar <= 0.0:
        raise Module4CalculationError("tno_query_invalid", "dpbar", "dpbar must be a finite positive number.")
    curve = _curve(dataset, r0, engineering_use=engineering_use)
    if dpbar > curve.points[0].dpbar or dpbar < curve.points[-1].dpbar:
        raise Module4CalculationError("tno_query_out_of_range", "dpbar", "TNO curve extrapolation is prohibited.")
    for index, point in enumerate(curve.points):
        if dpbar == point.dpbar:
            while index > 0 and curve.points[index - 1].dpbar == dpbar:
                index -= 1
            return curve.points[index].rbar
    for left, right in zip(curve.points, curve.points[1:]):
        if left.dpbar > dpbar > right.dpbar:
            return _log_log(dpbar, left.dpbar, left.rbar, right.dpbar, right.rbar)
    raise Module4CalculationError("tno_interpolation_failed", "dpbar", "No inverse interpolation interval was found.")


__all__ = [
    "FORMAL_TNO_DATASET_PATH", "TnoPoint", "TnoCurve", "TnoCurveDataset",
    "dpbar_from_rbar", "load_formal_tno_dataset", "rbar_from_dpbar",
]
