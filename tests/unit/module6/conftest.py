"""Existing engineering-model test cases. All inputs remain development data."""
from pathlib import Path
import json
import importlib.util
import pytest
from data import standard_scenario
from modules.module2_scenario import build_snapshot
from modules.module3_dispersion.kernel import run_dispersion

ROOT=Path(__file__).resolve().parents[3]
PROJECT=ROOT.parent

@pytest.fixture(scope='module')
def steady():
    s=build_snapshot(standard_scenario(),snapshot_id='M6-EXISTING-STANDARD')[0]
    return s,run_dispersion(s)

@pytest.fixture(scope='module')
def dynamic():
    from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
    from modules.module3_dispersion.gaussian_transient_plume.dynamic_runner import collect_transient_plume_run
    from modules.module3_dispersion.gaussian_transient_plume.resource_precheck import ResourceBudget
    p=PROJECT/'04_计算与测试结果/33_高斯有限持续烟羽多时刻与组分结果_V0.1/动态诊断算例输入.json'
    s=GaussianTransientPlumeInputSnapshot.model_validate_json(p.read_text(encoding='utf-8'))
    # Explicit test-only resource policy, not a production default or hardware limit.
    b=ResourceBudget.model_validate(dict(budget_schema_version='gaussian_transient_plume_resource_budget_v0.1',byte_unit_basis='binary_iec',
        max_grid_points=1000,max_output_times=20,max_evaluation_heights=3,max_output_frames=60,max_components=5,max_concentration_units=3,
        max_fixed_receptors=10,max_numeric_matrices_per_frame=30,max_state_masks_per_frame=5,max_full_retention_matrix_count=2000,
        max_long_table_records=1000000,max_streaming_working_set_bytes=512*1024**2,max_full_retention_bytes=1024**3,
        max_receptor_records=10000,max_estimated_output_bytes=1024**3,max_selected_output_files=1000))
    result=collect_transient_plume_run(s,max_frames=60,max_concentration_values=1000000,resource_budget=b)
    return s,result

def load_test_support():
    spec=importlib.util.spec_from_file_location('m6_m5_existing_support',ROOT/'tests/module5_phase2_support.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

@pytest.fixture(scope='module')
def risk_real(steady):
    """Frozen steady result -> existing M5 model; frequency/population synthetic."""
    from modules.module5_risk.adapters import adapt_steady_m3
    from modules.module5_risk.phase2_contracts import RiskRequestV13
    from modules.module5_risk.phase2_service import calculate_risk_v13
    s,r=steady
    d=adapt_steady_m3(r,s,result_dataset_id='D',source_record_id='SRC',input_bytes=s.model_dump_json().encode())
    base=load_test_support().make_v13('toxic_dispersion',values=(1,)*9).model_dump(mode='json')
    points=[p for p in d.grid.points if p.global_x_m in (100,200,300) and p.global_y_m in (-50,0,50)]
    assert len(points)==9
    grid=d.grid.model_copy(update={'points':tuple(p.model_copy(update={'point_id':f'P{i}'}) for i,p in enumerate(points))})
    base.update(risk_grid=grid.model_dump(mode='json'),datasets=[d.model_dump(mode='json')])
    q=RiskRequestV13.model_validate(base);res=calculate_risk_v13(q)
    assert res.execution_status=='succeeded',res.issues
    return q,res

@pytest.fixture(scope='module')
def linked():
    p=ROOT/'tests/integration/module3_module4/test_steady_gaussian_vce_link.py'
    spec=importlib.util.spec_from_file_location('m6_existing_link_case',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    from services.module3_vce_adapter import run_steady_gaussian_vce_link
    s=m.linked_snapshot();r=run_steady_gaussian_vce_link(s,m.options())
    return s,r

def publication_path(kind):
    return PROJECT/f'04_计算与测试结果/46_D09空间效应发布与真实联调_V0.1/samples/{kind}/publication_m4_effect_field_v1.0.json'
