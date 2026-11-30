from pathlib import Path
import importlib.util
import pytest

spec=importlib.util.spec_from_file_location('m5_phase2_support_unit',Path(__file__).resolve().parents[2]/'module5_phase2_support.py')
support=importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)

@pytest.fixture
def make_v13(): return support.make_v13

@pytest.fixture
def v13(): return support.make_v13()

@pytest.fixture
def criteria_v13(): return support.criteria()
