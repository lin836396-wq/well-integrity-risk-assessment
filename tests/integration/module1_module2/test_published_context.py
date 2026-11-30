"""M1 publishes facts, M2 alone constructs the immutable solver snapshot."""
import ast
import json
from pathlib import Path
import pytest
from module1_support import graph
from data import standard_scenario
from modules.module1_basic_data import apply_published_context
from modules.module1_basic_data.repositories import M1Error
from modules.module2_scenario import Module2ApplicationService,Module2Scenario
from modules.module2_scenario.scenario import TRANSIENT,DEGADIS,GENERATED

ROOT=Path(__file__).resolve().parents[4]

def test_steady_projection_fields_and_861_nodes(tmp_path):
    svc,r,b=graph(tmp_path/'db.sqlite',engineering=True)
    try:
        old=Module2Scenario(**standard_scenario(),scenario_name='调用方显式场景');before=old.to_json()
        new=apply_published_context(svc,b,old)
        snapshot,report=Module2ApplicationService().create_snapshot(new)
        assert report.can_snapshot
        assert snapshot.grid_shape==(41,21) and 41*21==861
        assert snapshot.source_x_m==0 and snapshot.source_y_m==0
        assert snapshot.source_height_m==old.source_height_m
        assert snapshot.release_rate_kg_s==old.release_rate_kg_s
        assert snapshot.coordinate_system.coordinate_system_id==r['coordinate'].ref.record_id
        assert snapshot.gas_mixture_id==r['mixture'].ref.record_id
        assert snapshot.gas_mixture_version=='1'
        assert [(x.component_id,x.mole_fraction) for x in snapshot.components]==[('CH4',.9),('H2S',.1)]
        assert new.scenario_id==old.scenario_id and new.scenario_version==old.scenario_version+1
        assert old.to_json()==before
        assert new.upstream_records[0]['bundle']['payload']['quality_status']=='formal'
        # No stale context auto-refresh after upstream changes.
        frozen=snapshot.model_dump_json()
        nr=svc.create_next_version(r['mixture'].ref,actor='a',change_reason='next')
        svc.validate_version(nr.ref,actor='v');svc.approve_version(nr.ref,reviewer='r');svc.publish_version(nr.ref,publisher='p')
        assert snapshot.model_dump_json()==frozen
        with pytest.raises(M1Error):apply_published_context(svc,b,old)
        assert svc.verify_bundle(b,historical_replay=True)==b
    finally:svc.repository.close()

def test_dynamic_prefill_recomputes_derived_assessment_in_m2(tmp_path):
    svc,r,b=graph(tmp_path/'db.sqlite',engineering=True)
    try:
        raw=json.loads((ROOT/'04_计算与测试结果/34_高斯有限持续烟羽资源导出与内部验收_V0.1/验收输入快照.json').read_text(encoding='utf-8'))
        params={k:v for k,v in raw.items() if k not in GENERATED}
        old=Module2Scenario(scenario_name='调用方动态场景',calculation_mode=TRANSIENT,model_parameters={'values':params})
        new=apply_published_context(svc,b,old)
        assert 'regime_assessment' not in new.model_parameters.values
        snapshot,report=Module2ApplicationService().create_snapshot(new)
        assert report.can_snapshot
        assert snapshot.model_version==TRANSIENT
        assert snapshot.gas_mixture_id==r['mixture'].ref.record_id
        assert snapshot.regime_assessment is not None
        assert snapshot.regime_assessment!=raw['regime_assessment']
    finally:svc.repository.close()

def test_degadis_prefill_carries_m1_identity_but_is_not_implicit_calculation_approval(tmp_path):
    svc,_,b=graph(tmp_path/'db.sqlite',engineering=True)
    try:
        scene=apply_published_context(svc,b,Module2Scenario(calculation_mode=DEGADIS))
        values=scene.model_parameters.values
        assert values['components'] and values['source_x_m'] is not None and values['source_y_m'] is not None
        report=Module2ApplicationService().validate(scene)
        assert not report.can_snapshot
        assert report.errors
    finally:svc.repository.close()

def test_no_bare_or_unpublished_or_rehashed_context_entry(tmp_path):
    svc,_,b=graph(tmp_path/'db.sqlite')
    try:
        for bad in (b.payload,b.payload.model_dump(),{**b.model_dump(),'bundle_id':'unregistered'}):
            with pytest.raises(M1Error):apply_published_context(svc,bad,Module2Scenario(**standard_scenario()))
    finally:svc.repository.close()

def test_m1_never_imports_or_calls_solvers():
    base=ROOT/'02_软件源代码/src/modules/module1_basic_data'
    for f in base.glob('*.py'):
        tree=ast.parse(f.read_text(encoding='utf-8'))
        imports=[n.module for n in ast.walk(tree) if isinstance(n,ast.ImportFrom) and n.module]
        assert not any(x.startswith(('modules.module3','modules.module4','modules.module5')) for x in imports)
        calls=[n.func.attr for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)]
        assert 'run' not in calls and 'route_module3' not in calls
