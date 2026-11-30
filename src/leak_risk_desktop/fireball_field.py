"""V0.1 fireball display adapter; frozen D09 ground-plane support only.

Native x is horizontal distance from the accident's ground projection. The
frozen evaluator alone computes sqrt(H**2+x**2) and atmospheric path minus D/2.
No new physical formula, receiver orientation or temporal law is introduced.
"""
from __future__ import annotations
from typing import Any
from modules.module4_fire_explosion.contracts import FireballInputSnapshot, FireballResult
from .jet_field import JetFieldStore


class FireballFieldStore(JetFieldStore):
    """Separate, content-addressed fireball resources; legacy artifacts untouched."""
    model = 'fireball'
    version = 'desktop_fireball_field_v0.1'
    suffix = '.fireball_fields'
    input_type = FireballInputSnapshot
    result_type = FireballResult
    default_max_half_width_m = 5000.0

    def verify(self, task: str, context: Any) -> tuple:
        request, snap, result, image_hash = super().verify(task, context)
        if result.fireball_center_height_m != result.maximum_diameter_m or result.maximum_diameter_m <= 0:
            raise ValueError('火球球心高度必须符合原模型H＝D，不能替换为事故源高。')
        return request, snap, result, image_hash

    def initial_radius(self, result: FireballResult) -> float:
        return 1.1 * result.minor_injury_horizontal_radius_m

    def geometry(self, result: FireballResult) -> dict:
        return dict(
            height_basis='D09火球地面评价平面0 m；事故源高0 m；球心高度H＝D，不是0 m',
            direction='static_sphere_no_azimuth',
            quantity='static_incident_heat_flux_kw_m2_not_dose_or_time_series',
            distance_basis='horizontal_from_accident_projection; kernel computes slant and surface path',
            receiver_basis='frozen_VF_D_squared_over_4_H_squared_plus_x_squared; no_surface_normal_input',
            center_height_m=result.fireball_center_height_m,
            diameter_m=result.maximum_diameter_m, duration_s=result.duration_s)
