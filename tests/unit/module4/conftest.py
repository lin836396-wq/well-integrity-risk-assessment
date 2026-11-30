from __future__ import annotations

import pytest

from modules.module4_fire_explosion import TnoCurve, TnoCurveDataset, TnoPoint


@pytest.fixture
def confirmed_tno_dataset() -> TnoCurveDataset:
    curves = []
    for r0 in range(1, 11):
        curves.append(TnoCurve(
            r0=r0,
            points=(
                TnoPoint(rbar=1.0, dpbar=1.0),
                TnoPoint(rbar=2.0, dpbar=0.5),
                TnoPoint(rbar=4.0, dpbar=0.25),
                TnoPoint(rbar=8.0, dpbar=0.125),
            ),
        ))
    return TnoCurveDataset(
        model="TNO_Sachs_D1",
        version="synthetic_interpolation_fixture_v1",
        engineering_confirmed=True,
        curves=tuple(curves),
    )
