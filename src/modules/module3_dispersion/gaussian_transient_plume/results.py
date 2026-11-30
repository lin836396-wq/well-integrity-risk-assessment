"""Immutable result structures for the V0.1 single-time transient plume prototype."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from collections import Counter
from typing import Any

import numpy as np
from numpy.typing import NDArray


class PropagationState(str, Enum):
    BEFORE_RELEASE = "before_release"
    UPWIND_OR_SOURCE_ZONE = "upwind_or_source_zone"
    FRONT_NOT_ARRIVED = "front_not_arrived"
    ACTIVE_PLUME = "active_plume"
    RELEASE_STOPPED_BUT_PLUME_PRESENT = "release_stopped_but_plume_present"
    PLUME_PASSED = "plume_passed"
    NUMERICAL_ERROR = "numerical_error"


class ValueStatus(str, Enum):
    COMPUTED = "computed"
    EXACT_ZERO = "exact_zero"
    NATURAL_UNDERFLOW = "natural_underflow"
    NOT_COMPUTABLE = "not_computable"
    CALCULATION_FAILED = "calculation_failed"


ACTIVE_STATES = frozenset((PropagationState.ACTIVE_PLUME,
                          PropagationState.RELEASE_STOPPED_BUT_PLUME_PRESENT))


def summarize_states(states, *, envelope=None):
    """One source of evaluated-set counts, independent of concentration magnitude.

    `active_region_empty` on PropagationEnvelope retains the V0.3 continuous
    region meaning. `evaluation_set_empty` below describes only sampled points.
    """
    if isinstance(states, dict):
        counts = dict(states)
        for key, count in counts.items():
            PropagationState(key)
            if type(count) is not int or count < 0:
                raise ValueError("invalid state count")
    else:
        items = np.asarray(states, dtype=object)
        if any(type(s) is not PropagationState for s in items.flat):
            raise ValueError("unknown or untyped propagation state")
        counts = dict(Counter(s.value for s in items.flat))
    total = sum(counts.values())
    active = sum(counts.get(s.value, 0) for s in ACTIVE_STATES)
    if envelope is not None and envelope.active_region_empty and active:
        raise ValueError("active points contradict empty continuous propagation region")
    return {"point_count": total, "active_point_count": active,
            "evaluation_set_empty": active == 0, "state_counts": counts}


def readonly_array(value: Any, *, dtype: Any = None) -> NDArray[Any]:
    """Return an owned, immutable array so callers cannot mutate result state."""
    result = np.array(value, dtype=dtype, copy=True)
    result.setflags(write=False)
    return result


@dataclass(frozen=True, slots=True)
class PropagationEnvelope:
    query_time_s: float
    release_started: bool
    release_stopped: bool
    leading_edge_downwind_m: float
    trailing_edge_downwind_m: float
    active_region_empty: bool
    active_lower_downwind_m: float | None
    active_upper_downwind_m: float | None
    active_lower_inclusive: bool
    active_upper_inclusive: bool
    released_mass_kg: float


@dataclass(frozen=True, slots=True)
class PointEvaluation:
    query_time_s: float
    global_x_m: float
    global_y_m: float
    evaluation_height_m: float
    downwind_x_m: float
    crosswind_y_m: float
    retarded_release_time_s: float
    mixture_kg_m3: float
    propagation_state: PropagationState
    status_reason: str
    near_source_warning: bool
    applicability_flags: tuple[str, ...]
    value_status: ValueStatus
    sigma_y_m: float | None
    sigma_z_m: float | None
    model_version: str
    input_schema_version: str
    warning_codes: tuple[str, ...]
    confirmed_warning_codes: tuple[str, ...]

    @property
    def evaluation_statistics(self):
        return summarize_states([self.propagation_state])


@dataclass(frozen=True, slots=True)
class PointsEvaluation:
    envelope: PropagationEnvelope
    evaluation_height_m: NDArray[np.float64]
    global_x_m: NDArray[np.float64]
    global_y_m: NDArray[np.float64]
    downwind_x_m: NDArray[np.float64]
    crosswind_y_m: NDArray[np.float64]
    retarded_release_time_s: NDArray[np.float64]
    mixture_kg_m3: NDArray[np.float64]
    propagation_state: NDArray[np.object_]
    status_reason: NDArray[np.object_]
    near_source_warning: NDArray[np.bool_]
    applicability_flags: NDArray[np.object_]
    value_status: NDArray[np.object_]
    sigma_y_m: NDArray[np.float64]
    sigma_z_m: NDArray[np.float64]
    model_version: str
    input_schema_version: str
    warning_codes: tuple[str, ...]
    confirmed_warning_codes: tuple[str, ...]

    @property
    def evaluation_statistics(self):
        return summarize_states(self.propagation_state, envelope=self.envelope)


@dataclass(frozen=True, slots=True)
class FieldEvaluation:
    envelope: PropagationEnvelope
    evaluation_height_m: float
    global_x_m: NDArray[np.float64]
    global_y_m: NDArray[np.float64]
    downwind_x_m: NDArray[np.float64]
    crosswind_y_m: NDArray[np.float64]
    mixture_kg_m3: NDArray[np.float64]
    propagation_state: NDArray[np.object_]
    status_reason: NDArray[np.object_]
    near_source_warning: NDArray[np.bool_]
    value_status: NDArray[np.object_]
    state_counts: dict[str, int]
    finite_value_count: int
    deterministic_zero_count: int
    nan_count: int
    natural_underflow_count: int
    model_version: str
    input_schema_version: str
    warning_codes: tuple[str, ...]
    confirmed_warning_codes: tuple[str, ...]

    @property
    def evaluation_statistics(self):
        stats = summarize_states(self.propagation_state, envelope=self.envelope)
        if stats["state_counts"] != self.state_counts:
            raise ValueError("field summary state counts do not match matrix")
        return stats


@dataclass(frozen=True, slots=True)
class ReceptorEvaluation:
    receptor_id: str
    receptor_name: str | None
    result: PointEvaluation


__all__ = [
    "FieldEvaluation",
    "PointEvaluation",
    "PointsEvaluation",
    "PropagationEnvelope",
    "PropagationState",
    "ReceptorEvaluation",
    "ValueStatus",
    "readonly_array",
]
