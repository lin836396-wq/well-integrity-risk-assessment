from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True, slots=True)
class WarningMessage:
    code: str
    message: str
    scope: Literal["run", "point"]

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "scope": self.scope}


@dataclass(frozen=True, slots=True)
class DispersionResult:
    run_id: str
    snapshot_id: str
    scenario_id: str
    input_schema_version: str
    model_version: str
    run_status: Literal["succeeded"]
    started_at: str
    finished_at: str
    component_ids: tuple[str, ...]
    x_global_m: NDArray[np.float64]
    y_global_m: NDArray[np.float64]
    x_downwind_m: NDArray[np.float64]
    y_crosswind_m: NDArray[np.float64]
    mixture_concentration_kg_m3: NDArray[np.float64]
    component_concentration_kg_m3: NDArray[np.float64]
    component_concentration_mg_m3: NDArray[np.float64]
    component_concentration_ppmv: NDArray[np.float64]
    applicability_flag: NDArray[np.str_]
    warnings: tuple[WarningMessage, ...]
    result_summary: dict[str, object]

    @property
    def nx(self) -> int:
        return int(self.x_global_m.shape[1])

    @property
    def ny(self) -> int:
        return int(self.x_global_m.shape[0])

