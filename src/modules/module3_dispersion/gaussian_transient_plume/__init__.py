"""Public single-time API for the Gaussian finite-duration transient plume."""

from .propagation import propagation_envelope
from .results import (
    FieldEvaluation,
    PointEvaluation,
    PointsEvaluation,
    PropagationEnvelope,
    PropagationState,
    ReceptorEvaluation,
    ValueStatus,
)
from .single_time import (
    evaluate_transient_plume_field,
    evaluate_transient_plume_point,
    evaluate_transient_plume_points,
    evaluate_transient_receptors_at_time,
)

__all__ = [
    "FieldEvaluation",
    "PointEvaluation",
    "PointsEvaluation",
    "PropagationEnvelope",
    "PropagationState",
    "ReceptorEvaluation",
    "ValueStatus",
    "evaluate_transient_plume_field",
    "evaluate_transient_plume_point",
    "evaluate_transient_plume_points",
    "evaluate_transient_receptors_at_time",
    "propagation_envelope",
]
