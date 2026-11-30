"""Immutable result objects for multi-time transient-plume diagnostics.

The structures in this module are deliberately not a frozen public result
contract.  They organise the V0.1 prototype while retaining the V32 field and
point semantics without reinterpretation.
"""
from __future__ import annotations

IMPLEMENTATION_VERSION = "gaussian_transient_plume_impl_v0.1.2"


class NumericalResultError(ArithmeticError, ValueError):
    """V0.1.1 failure envelope; never a successful NaN/Infinity result."""

    def __init__(self, field, message, *, time=None, height=None, species=None, x=None, y=None):
        self.issue = dict(code="numerical_error", field=field, message=message,
                          severity="error", suggested_action="核对输入及数值范围；不得接受本次结果",
                          query_time_s=time, evaluation_height_m=height,
                          species_id=species, global_x_m=x, global_y_m=y)
        super().__init__(message)

from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from .results import FieldEvaluation, PointEvaluation, PropagationState, ValueStatus, summarize_states


RESOURCE_BUDGET_STATUS = "not_configured"


def readonly_array(value: Any, *, dtype: Any = None) -> NDArray[Any]:
    """Create an owned, immutable array, including immutable object arrays."""
    source = np.asarray(value, dtype=dtype)
    shape = source.shape
    array = np.ascontiguousarray(source)
    result = np.frombuffer(array.tobytes(), dtype=array.dtype).reshape(shape)
    result.setflags(write=False)
    return result


@dataclass(frozen=True, slots=True)
class ConcentrationValues:
    kg_m3: NDArray[np.float64]
    mg_m3: NDArray[np.float64]
    ppmv: NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class ComponentConcentration:
    component_id: str
    component_name: str
    mole_fraction: float
    mass_fraction: float
    molar_mass_kg_mol: float
    concentration: ConcentrationValues


@dataclass(frozen=True, slots=True)
class ClosureMetric:
    name: str
    max_absolute_error: float
    max_relative_error: float
    valid_value_count: int
    nan_count: int
    deterministic_zero_count: int
    max_error_time_s: float | None
    max_error_height_m: float | None
    max_error_global_x_m: float | None
    max_error_global_y_m: float | None


@dataclass(frozen=True, slots=True)
class ConvertedConcentrations:
    mixture_molar_mass_kg_mol: float
    mixture: ConcentrationValues
    components: tuple[ComponentConcentration, ...]
    mass_closure: ClosureMetric
    ppmv_path_closure: ClosureMetric
    ppmv_component_sum_closure: ClosureMetric


@dataclass(frozen=True, slots=True)
class SampledMaximum:
    species_id: str
    quantity: str
    unit: str
    value: float
    output_time_s: float
    evaluation_height_index: int
    evaluation_height_m: float
    global_x_m: float
    global_y_m: float
    grid_i: int
    grid_j: int
    propagation_state: PropagationState
    value_status: ValueStatus


@dataclass(frozen=True, slots=True)
class DynamicFrame:
    output_time_s: float
    evaluation_height_index: int
    evaluation_height_m: float
    field: FieldEvaluation
    concentrations: ConvertedConcentrations
    sampled_maxima: tuple[SampledMaximum, ...]
    resource_budget_status: str = RESOURCE_BUDGET_STATUS

    @property
    def evaluation_statistics(self):
        return self.field.evaluation_statistics


@dataclass(frozen=True, slots=True)
class ReceptorTimeRecord:
    receptor_id: str
    receptor_name: str | None
    output_time_s: float
    point: PointEvaluation
    concentrations: ConvertedConcentrations

    @property
    def evaluation_statistics(self):
        return self.point.evaluation_statistics


@dataclass(frozen=True, slots=True)
class DynamicRunSummary:
    snapshot_id: str
    model_version: str
    input_schema_version: str
    output_time_count: int
    evaluation_height_count: int
    frame_count: int
    grid_point_count: int
    component_count: int
    receptor_count: int
    receptor_record_count: int
    total_nan_values: int
    total_deterministic_zero_values: int
    total_natural_underflow_values: int
    state_counts: tuple[tuple[str, int], ...]
    sampled_maxima: tuple[SampledMaximum, ...]
    receptor_maxima: tuple[SampledMaximum, ...]
    has_before_release_frame: bool
    has_release_active_frame: bool
    has_after_release_frame: bool
    warning_codes: tuple[str, ...]
    confirmed_warning_codes: tuple[str, ...]
    resource_budget_status: str = RESOURCE_BUDGET_STATUS

    @property
    def evaluation_statistics(self):
        return summarize_states(dict(self.state_counts))


@dataclass(frozen=True, slots=True)
class DynamicRunCollection:
    frames: tuple[DynamicFrame, ...]
    receptor_time_series: tuple[ReceptorTimeRecord, ...]
    summary: DynamicRunSummary


__all__ = [
    "ClosureMetric",
    "ComponentConcentration",
    "ConcentrationValues",
    "ConvertedConcentrations",
    "DynamicFrame",
    "DynamicRunCollection",
    "DynamicRunSummary",
    "RESOURCE_BUDGET_STATUS",
    "ReceptorTimeRecord",
    "SampledMaximum",
    "readonly_array",
]
