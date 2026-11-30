from __future__ import annotations

import sys
from pathlib import Path

import pytest


SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from data import standard_scenario  # noqa: E402


@pytest.fixture
def standard_data() -> dict[str, object]:
    return standard_scenario()

