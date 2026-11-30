"""Module 4 fire and explosion consequence-calculation core."""

from .contracts import (
    FireballInputSnapshot,
    FireballResult,
    JetFireInputSnapshot,
    JetFireResult,
    VceGridCell,
    VceInputSnapshot,
    VceResult,
)
from .errors import Module4CalculationError
from .fireball import calculate_fireball
from .jet_fire import calculate_jet_fire
from .router import (
    Module4ModelType,
    Module4RoutingError,
    Module4RunResult,
    SUPPORTED_MODEL_TYPES,
    route_module4,
)
from .tno import (
    FORMAL_TNO_DATASET_PATH,
    TnoCurve,
    TnoCurveDataset,
    TnoPoint,
    dpbar_from_rbar,
    load_formal_tno_dataset,
    rbar_from_dpbar,
)
from .vce import calculate_vce

__all__ = [
    "FireballInputSnapshot", "FireballResult", "JetFireInputSnapshot", "JetFireResult",
    "FORMAL_TNO_DATASET_PATH", "Module4CalculationError", "TnoCurve", "TnoCurveDataset", "TnoPoint",
    "Module4ModelType", "Module4RoutingError", "Module4RunResult", "SUPPORTED_MODEL_TYPES",
    "VceGridCell", "VceInputSnapshot", "VceResult", "calculate_fireball",
    "calculate_jet_fire", "calculate_vce", "dpbar_from_rbar",
    "load_formal_tno_dataset", "rbar_from_dpbar", "route_module4",
]
