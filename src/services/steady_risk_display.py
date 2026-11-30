"""Dense, display-only H2S individual-risk field from immutable M3 snapshots.

This service does not run the M3 grid solver and does not change a saved M5
result.  It reuses the frozen point evaluator at bounded display positions,
then applies the exact effect/exposure/frequency records saved in RiskRequestV14.
"""
from __future__ import annotations

import hashlib
import math
import time

import numpy as np

from contracts.m3_input import M3InputSnapshot
from leak_risk_desktop.risk_display import (
    MAX_DISPLAY_HEIGHT,
    MAX_DISPLAY_PIXELS,
    MAX_DISPLAY_WIDTH,
    RiskDisplayField,
)
from leak_risk_desktop.trial_service import raw
from modules.module5_risk.effects import conversion_factor
from modules.module5_risk.prepared_effect import PreparedEffect
from modules.module5_risk.v14 import RiskRequestV14
from services.module3_vce_adapter import evaluate_steady_mixture_kg_m3

METHOD = "m3_snapshot_dense_h2s_ir_v1"


def display_shape(bounds, source_shape, viewport=(0, 0)):
    """Choose near-square physical samples under the shared display budget."""
    xmin, xmax, ymin, ymax = (float(v) for v in bounds)
    rows, columns = source_shape
    vw, vh = (max(1, int(v or 1)) for v in viewport)
    width_m, height_m = xmax - xmin, ymax - ymin
    # At least three display samples per official risk cell.  More samples are
    # useful only up to roughly 1.25 per logical canvas pixel.
    wanted_w = max(columns * 3, int(vw * 1.25))
    wanted_h = max(rows * 3, int(vh * 1.25))
    spacing = max(
        width_m / max(2, min(MAX_DISPLAY_WIDTH, wanted_w) - 1),
        height_m / max(2, min(MAX_DISPLAY_HEIGHT, wanted_h) - 1),
    )
    width = min(MAX_DISPLAY_WIDTH, max(columns * 3, int(math.ceil(width_m / spacing)) + 1))
    height = min(MAX_DISPLAY_HEIGHT, max(rows * 3, int(math.ceil(height_m / spacing)) + 1))
    if width * height > MAX_DISPLAY_PIXELS:
        factor = math.sqrt(MAX_DISPLAY_PIXELS / (width * height))
        width = max(columns * 3, int(width * factor))
        height = max(rows * 3, int(height * factor))
    # A final defensive cap is required when a large source grid itself is
    # already near the display budget.
    while width * height > MAX_DISPLAY_PIXELS:
        if width >= height and width > 2:
            width -= 1
        elif height > 2:
            height -= 1
    return width, height


def _h2s_mass_fraction(snapshot: M3InputSnapshot) -> float:
    components = tuple(snapshot.components)
    if sum(c.component_id == "H2S" for c in components) != 1:
        raise ValueError("加密显示：稳态输入快照缺少唯一硫化氢组分。")
    molar_mass = math.fsum(c.mole_fraction * c.molar_mass_kg_mol for c in components)
    h2s = next(c for c in components if c.component_id == "H2S")
    return h2s.mole_fraction * h2s.molar_mass_kg_mol / molar_mass


def _probability_array(concentration, evaluator: PreparedEffect):
    """Vectorised equivalent of PreparedEffect.evaluate for steady H2S."""
    values = np.asarray(concentration, dtype=float)
    converted = values * evaluator.factor
    valid = np.isfinite(converted) & (converted >= 0)
    positive = valid & (converted > 0)
    if evaluator.effect is not None:
        valid &= (~positive | ((converted >= evaluator.effect.concentration_min) &
                               (converted <= evaluator.effect.concentration_max)))
        positive &= valid
    probabilities = np.zeros(values.shape, dtype=float)
    if evaluator.duration > 0 and positive.any():
        c = converted[positive]
        probit = evaluator.a + evaluator.b * (evaluator.n * np.log(c) +
                                               math.log(evaluator.duration))
        scaled = (probit - 5.0) / math.sqrt(2.0)
        probabilities[positive] = np.fromiter(
            (0.5 * math.erfc(-float(value)) for value in scaled),
            dtype=float,
            count=len(scaled),
        )
    return probabilities, valid


def steady_h2s_ir_at_positions(snapshot, dataset, scenario, effect, exposure,
                               toxic_exposure, x, y, z):
    """Evaluate display IR at arbitrary positions from one immutable leaf."""
    snapshot = M3InputSnapshot.model_validate(snapshot)
    x, y, z = (np.asarray(value, dtype=float) for value in (x, y, z))
    if x.shape != y.shape or x.shape != z.shape:
        raise ValueError("加密显示：X/Y/高度采样数组形状不一致。")
    in_domain = ((x >= snapshot.domain_x_min_m) & (x <= snapshot.domain_x_max_m) &
                 (y >= snapshot.domain_y_min_m) & (y <= snapshot.domain_y_max_m))
    concentration = np.zeros(x.shape, dtype=float)
    if in_domain.any():
        concentration[in_domain] = evaluate_steady_mixture_kg_m3(
            snapshot, x[in_domain], y[in_domain], z[in_domain]) * _h2s_mass_fraction(snapshot)
    evaluator = PreparedEffect(dataset, effect, exposure)
    if toxic_exposure is not None:
        evaluator.seconds = toxic_exposure.effective_time_s
        evaluator.duration = toxic_exposure.effective_time_s / 60.0
        evaluator.name = "h2s_explicit_risk_duration"
    probability, valid = _probability_array(concentration, evaluator)
    return scenario.annual_frequency * probability, valid & in_domain


def dense_steady_h2s_risk_field(request, source_inputs, selected_scenario_ids=None,
                                viewport=(0, 0), progress=None, cancel=None):
    """Return one bounded model-evaluated field for selected steady-H2S leaves.

    ``source_inputs`` maps immutable source task IDs to their saved M3 input
    dictionaries.  A non-H2S or untraced selection returns ``(None, reason)``
    so the caller can retain the existing generic display interpolator.
    """
    started = time.perf_counter()
    q = RiskRequestV14.model_validate(request)
    selected_ids = set(selected_scenario_ids or (s.scenario_id for s in q.base.scenarios))
    scenarios = [s for s in q.base.scenarios if s.scenario_id in selected_ids]
    if not scenarios:
        return None, "没有选中的事故场景。"
    if any(s.consequence_type != "toxic_dispersion" for s in scenarios):
        return None, "当前选择包含非稳态H₂S场景，沿用通用显示插值。"
    datasets = {d.result_dataset_id: d for d in q.base.datasets}
    effects = {e.effect_config_id: e for e in q.base.effects}
    exposures = {e.exposure_config_id: e for e in q.base.exposures}
    toxic = {e.scenario_id: e for e in q.toxic_exposures}
    audits = tuple(a for a in q.height_alignment
                   if a.get("method") == "m3_snapshot_h2s_point_query_v1")
    grid = q.independent_grid
    width, height = display_shape((grid.xmin, grid.xmax, grid.ymin, grid.ymax),
                                  grid.shape, viewport)
    x = np.linspace(grid.xmin, grid.xmax, width)
    y = np.linspace(grid.ymin, grid.ymax, height)
    total = width * height
    combined = np.zeros(total, dtype=float)
    supported = np.ones(total, dtype=bool)
    source_tasks = []
    sample_x, sample_y = np.meshgrid(x, y)
    flat_x, flat_y = sample_x.ravel(), sample_y.ravel()
    flat_z = np.full(total, grid.height_m, dtype=float)
    for scenario_index, scenario in enumerate(scenarios):
        if cancel and cancel():
            raise InterruptedError("个人风险加密显示已取消")
        dataset = datasets.get(scenario.result_dataset_id)
        if dataset is None or dataset.species_id != "H2S" or dataset.model_version != "gaussian_briggs_v1.1":
            return None, "所选毒性后果不是可追溯的稳态H₂S结果，沿用通用显示插值。"
        audit = next((a for a in audits if a.get("source_run_id") == dataset.source_run_id
                      and a.get("source_task") in source_inputs), None)
        if audit is None:
            return None, "缺少本结果对应的稳态H₂S高度对齐快照，沿用通用显示插值。"
        snapshot = M3InputSnapshot.model_validate(source_inputs[audit["source_task"]])
        encoded = raw(snapshot.model_dump(mode="json"))
        if (hashlib.sha256(encoded).hexdigest() != audit.get("source_input_sha256") or
                snapshot.scenario_id != dataset.source_scenario_id):
            return None, "稳态H₂S来源快照身份不匹配，沿用通用显示插值。"
        source_tasks.append(audit["source_task"])
        in_domain = ((flat_x >= snapshot.domain_x_min_m) & (flat_x <= snapshot.domain_x_max_m) &
                     (flat_y >= snapshot.domain_y_min_m) & (flat_y <= snapshot.domain_y_max_m))
        indices = np.flatnonzero(in_domain)
        batch_size = 65_536
        scenario_risk = np.zeros(total, dtype=float)
        scenario_valid = np.zeros(total, dtype=bool)
        for start in range(0, len(indices), batch_size):
            if cancel and cancel():
                raise InterruptedError("个人风险加密显示已取消")
            batch = indices[start:start + batch_size]
            risk, valid = steady_h2s_ir_at_positions(
                snapshot,dataset,scenario,effects.get(scenario.effect_config_id),
                exposures.get(scenario.exposure_config_id),toxic.get(scenario.scenario_id),
                flat_x[batch],flat_y[batch],flat_z[batch])
            scenario_risk[batch]=risk;scenario_valid[batch]=valid
            if progress:
                completed = scenario_index * total + min(start + len(batch), total)
                progress(completed, len(scenarios) * total)
        supported &= scenario_valid
        combined += scenario_risk
    values = np.ma.array(combined.reshape(height, width), mask=~supported.reshape(height, width))
    elapsed = time.perf_counter() - started
    trace = dict(
        method=METHOD,
        display_only=True,
        evaluation_height_m=grid.height_m,
        sample_width=width,
        sample_height=height,
        sample_count=total,
        elapsed_s=elapsed,
        source_tasks=source_tasks,
        scenario_ids=[s.scenario_id for s in scenarios],
        risk_request_sha256=q.sha256(),
        meaning="加密显示位置由保存的M3快照直接求值；正式风险统计仍使用原风险网格",
    )
    return RiskDisplayField(
        x=x,
        y=y,
        values=values,
        method=METHOD,
        source_shape=grid.shape,
        estimated=np.zeros(values.shape, dtype=bool),
        original_valid=None,
        original_zero=None,
        trace=trace,
    ), ""
