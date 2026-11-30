"""D09 consumer boundary v1.1: fingerprints/bindings, never signatures.

Reuse upstream DATA validators only. No M4 evaluation, interpolation or radius
inversion. Domain checks mirror frozen publication.py's approved ground domain.
Unknown samples remain unknown; they cannot become valid effects or FORMAL IR.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from contracts.m4_effect_field import M4EffectPublication

from .contracts import ConsequenceDataset, RiskError


def _reject(field: str, message: str, code: str = 'd09_domain_not_supported') -> None:
    raise RiskError(code, field, message, stage='ingest')


def _check_embedded_numbers(raw: Any, checked: Any, field: str) -> None:
    """Upstream result models are not strict; prevent numeric coercion here."""
    if type(checked) in (int, float):
        try:
            finite = type(raw) in (int, float) and math.isfinite(raw)
        except OverflowError:
            finite = False
        if not finite:
            _reject(field, 'Embedded numeric metadata must be finite JSON numbers', 'publication_binding_mismatch')
    elif isinstance(raw, dict) and isinstance(checked, dict):
        for key in raw:
            _check_embedded_numbers(raw[key], checked[key], f'{field}.{key}')
    elif isinstance(raw, list) and isinstance(checked, (tuple, list)):
        for i, (a, b) in enumerate(zip(raw, checked)):
            _check_embedded_numbers(a, b, f'{field}.{i}')


def read_verified_publication(publication: Any) -> M4EffectPublication:
    """Require a full envelope and verify all non-null samples in its domain.

    A publisher may explicitly publish unknown out-of-domain points; preserving
    these nulls is safe. V1.3 risk admission separately rejects unsupported global
    geometry even for an all-null field. A bare dataset is never an envelope.
    """
    from contracts.m4_effect_field import M4EffectPublication
    from modules.module4_fire_explosion.contracts import (
        JetFireInputSnapshot, FireballInputSnapshot, VceInputSnapshot,
        JetFireResult, FireballResult, VceResult,
    )
    if isinstance(publication, (str, Path)):
        p = M4EffectPublication.from_json_file(publication)
    elif type(publication) is M4EffectPublication:
        p = M4EffectPublication.model_validate(publication.model_dump())
    elif isinstance(publication, dict) and 'schema_version' in publication:
        p = M4EffectPublication.model_validate(publication)
    else:
        _reject('publication', 'V1.3 requires the full m4_effect_field_v1.0 envelope, not a bare dataset', 'd09_publication_required')
    d = p.dataset
    pairs = {'jet_fire': (JetFireInputSnapshot, JetFireResult),
             'fireball': (FireballInputSnapshot, FireballResult),
             'vce': (VceInputSnapshot, VceResult)}
    inp_cls, out_cls = pairs[d.consequence_type]
    inp = inp_cls.model_validate_json(p.input_snapshot_json)
    res = out_cls.model_validate_json(p.upstream_result_json)
    _check_embedded_numbers(json.loads(p.input_snapshot_json), inp.model_dump(), 'input_snapshot_json')
    _check_embedded_numbers(json.loads(p.upstream_result_json), res.model_dump(), 'upstream_result_json')
    if d.consequence_type == 'jet_fire' and inp.jet_direction != res.jet_direction:
        _reject('jet_direction', 'Input and result jet directions differ', 'publication_binding_mismatch')
    if d.time_mode != ('steady' if d.consequence_type == 'jet_fire' else 'event_peak'):
        _reject('time_mode', 'Time semantics differ from the frozen publisher', 'publication_binding_mismatch')
    if d.implementation_revision != p.publisher_version:
        _reject('implementation_revision', 'Publisher revision mismatch', 'publication_binding_mismatch')
    curve = None
    if d.consequence_type == 'vce':
        # Asset identity and bounds only: no dpbar evaluation or M4 solve.
        from modules.module4_fire_explosion.tno import FORMAL_TNO_DATASET_PATH, TnoCurveDataset
        raw = FORMAL_TNO_DATASET_PATH.read_bytes()
        asset = TnoCurveDataset.model_validate_json(raw)
        curve = next(c for c in asset.curves if c.r0 == inp.r0)
        if (hashlib.sha256(raw).hexdigest(), asset.version, curve.points[0].rbar, curve.points[-1].rbar) != (
                p.tno_dataset_sha256, p.tno_dataset_version, p.normalized_distance_min, p.normalized_distance_max):
            _reject('tno_dataset', 'Published TNO identity/bounds differ from frozen asset', 'publication_binding_mismatch')
        if res.r0 != inp.r0 or not math.isfinite(res.sachs_length_scale_m) or res.sachs_length_scale_m <= 0:
            _reject('upstream_result', 'Invalid or mismatched upstream VCE scale/R0', 'publication_binding_mismatch')
    for point, value in zip(d.grid.points, d.values):
        if value.value is None:
            continue
        require_ground_geometry(d, inp, point)
        radius = math.hypot(point.global_x_m-inp.source_x_m, point.global_y_m-inp.source_y_m)
        if not math.isfinite(radius) or (radius == 0 and d.consequence_type != 'fireball'):
            _reject(f'grid.points.{point.point_id}', 'Non-finite distance or source singularity cannot carry a valid value')
        if d.consequence_type == 'jet_fire' and radius > inp.max_calculation_distance_m:
            _reject(f'grid.points.{point.point_id}', 'Outside configured jet distance')
        if curve is not None:
            rbar = radius/res.sachs_length_scale_m
            if not math.isfinite(rbar) or not curve.points[0].rbar <= rbar <= curve.points[-1].rbar:
                _reject(f'grid.points.{point.point_id}', 'Outside frozen TNO range; no extrapolation')
    return p


def require_ground_geometry(dataset: ConsequenceDataset, inp: Any, point: Any) -> None:
    """Exact approved domain from frozen D09 publication.py, no new tolerance."""
    if inp.source_z_m != 0 or dataset.m4_publication_trace.source_xyz_m[2] != 0:
        _reject('source_z_m', 'D09 supports source_z=0 only; elevated-source mapping is not approved')
    if point.evaluation_height_m != 0:
        _reject(f'grid.points.{point.point_id}.evaluation_height_m', 'D09 supports ground receptors only')
    if dataset.consequence_type == 'jet_fire' and inp.jet_direction != 'vertical':
        _reject('jet_direction', 'Horizontal jet radial mapping is not approved')


def verified_request_publications(request: Any) -> dict[str, Any]:
    """Bind immutable full envelope JSON to the exact selected dataset at use."""
    from contracts.m4_effect_field import M4EffectPublication
    from modules.module4_fire_explosion.contracts import JetFireInputSnapshot, FireballInputSnapshot, VceInputSnapshot
    registry = {}
    datasets = {d.result_dataset_id: d for d in request.datasets}
    for raw in request.m4_publications_json:
        p = read_verified_publication(M4EffectPublication.model_validate_json(raw))
        key = p.dataset.result_dataset_id
        if key in registry or key not in datasets or p.dataset != datasets[key]:
            _reject('m4_publications_json', 'Duplicate, unreferenced or non-identical publication payload', 'publication_binding_mismatch')
        registry[key] = p
    for scenario in request.scenarios:
        if not scenario.selected_for_risk:
            continue
        d = datasets.get(scenario.result_dataset_id)
        if d is None or d.producer_module != 'module4' or d.synthetic:
            continue
        if d.result_dataset_id not in registry:
            _reject('m4_publications_json', 'Selected real M4 dataset lacks its full publication', 'd09_publication_required')
        p = registry[d.result_dataset_id]
        cls = {'jet_fire': JetFireInputSnapshot, 'fireball': FireballInputSnapshot, 'vce': VceInputSnapshot}[d.consequence_type]
        inp = cls.model_validate_json(p.input_snapshot_json)
        for point in d.grid.points:
            require_ground_geometry(d, inp, point)
    return registry


def qualifies_formal_ir(request: Any, selection: Any) -> bool:
    """Single quality ceiling: qualification cannot upgrade upstream provenance.

    All currently approved D09 envelopes are SCREENING_ONLY, including those
    labelled engineering_supplied. Real model evaluation is NOT field evidence.
    Synthetic/unknown/missing D09 provenance cannot bypass this rule. Non-D09
    formal qualification retains the existing bound-source/scope requirements.
    """
    if request.ir_qualification is None or not selection.physical_leaf_coverage_complete:
        return False
    datasets = {d.result_dataset_id: d for d in request.datasets}
    for s in request.scenarios:
        if not s.selected_for_risk:
            continue
        d = datasets[s.result_dataset_id]
        if d.synthetic or d.producer_module == 'module4' or d.m4_publication_trace is not None or d.quality_status != 'FORMAL':
            return False
    return all(s.approval_status == 'approved' for s in request.sources)
