from types import SimpleNamespace
import pytest
from leak_risk_desktop.latest_results import current_static_rows
from leak_risk_desktop.scenario_workspace import DEGADIS, STEADY


def test_current_static_catalog_keeps_heavy_and_gaussian_without_history():
    def row(task, model=DEGADIS, version=2, region_version=1, status="succeeded", owner="P", scene="S"):
        return task, dict(kind="m3", model=model, workspace_id=owner, created_at=task,
            inputs={}, metadata=dict(scenario_id=scene, scenario_version=version,
            source_records=[dict(source_type="m1_region_selection", record_id="R", version=region_version)])), dict(status=status)
    rows = [row("1-old",version=1),row("2-current"),
            row("3-other-map",region_version=2),row("4-other-owner",owner="Q"),
            row("5-gaussian",model=STEADY,scene="G"),
            row("6-history-only",scene="deleted")]
    records = [SimpleNamespace(scenario_id=s, current_version=2, snapshot_ref=object(),
               issue="",calculation_mode=m) for s,m in (("S",DEGADIS),("G",STEADY))]
    runs=SimpleNamespace(owner="P",list=lambda:rows)
    api=SimpleNamespace(current_calculation_inputs=lambda:records)
    assert {r[0] for r in current_static_rows(runs,api,("R",1))} == {"2-current","5-gaussian"}
    rows.append(row("7-failed",status="failed"))
    assert {r[0] for r in current_static_rows(runs,api,("R",1))} == {"5-gaussian"}


def test_saved_region_pair_is_used_for_legacy_field_and_source_placement():
    from leak_risk_desktop.m6_gis_data import source_point
    from leak_risk_desktop.m6_result_layers import TrialM3StaticResultProvider
    meta = dict(scenario_id="S", scenario_version=2, region_id="R", region_version=1)
    request = dict(kind="m3", model=DEGADIS, workspace_id="P", metadata=meta,
                   inputs=dict(source_x_m=7., source_y_m=12., coordinate_system={"id": "local"}))
    scene = SimpleNamespace(scenario_id="S", current_version=2, snapshot_ref=object(),
                            issue="", calculation_mode=DEGADIS)
    api = SimpleNamespace(current_calculation_inputs=lambda: [scene])
    row = ("base", request, {"status": "succeeded"})
    runs = SimpleNamespace(owner="P", list=lambda: [row])
    context = SimpleNamespace(region_id="R", version=1, display_point=lambda x, y, crs: (x, y))
    assert current_static_rows(runs, api, ("R", 1)) == [row]
    assert not current_static_rows(runs, api, ("R", 2))
    assert TrialM3StaticResultProvider._region_identity(request) == ("R", 1)
    assert source_point(request, context) == (7., 12.)
    record = dict(source_type="m1_region_selection", record_id="R", version="1")
    meta["source_records"] = [record]
    assert TrialM3StaticResultProvider._region_identity(request) == ("R", 1)
    for records in ([dict(record, version=2)], [dict(record, record_id="S")], [record, record]):
        meta["source_records"] = records
        assert not current_static_rows(runs, api, ("R", 1))
        with pytest.raises(ValueError):
            TrialM3StaticResultProvider._region_identity(request)
        assert source_point(request, context) is None
    del meta["source_records"], meta["region_version"]
    assert not current_static_rows(runs, api, ("R", 1))
    with pytest.raises(ValueError):
        TrialM3StaticResultProvider._region_identity(request)


def test_recover_snapshot_map_requires_exact_input_and_one_verified_binding(monkeypatch):
    from leak_risk_desktop import project_paths, scenario_sources
    from leak_risk_desktop.trial_service import TrialRuns
    ref = dict(artifact_id='snapshot', version='2', sha256='b' * 64)
    meta = dict(native_reference=ref, scenario_id='scene', scenario_version=2)
    crs = dict(coordinate_system_id='R', origin_description='map origin', length_unit='m',
               x_axis_direction='east', y_axis_direction='north')
    inputs = dict(coordinate_system=crs, release_rate=1.0)
    old = dict(meta, region_id='R', region_version=1, map_binding={'sha256': 'a' * 64})
    request = dict(kind='m3', model=DEGADIS, workspace_id='P', metadata=old, inputs=inputs)
    rows = [('old', request, {'status': 'succeeded'})]
    runs = SimpleNamespace(owner='P', list_models=lambda models: rows, session=lambda: object())
    region = SimpleNamespace(aggregate_id='R', version=1, coordinate_system=crs)
    monkeypatch.setattr(scenario_sources, 'ScenarioSourceCatalog',
                        lambda session: SimpleNamespace(regions=lambda: [region]))
    checked = []
    monkeypatch.setattr(project_paths, 'historical_map_path', lambda s, q: checked.append(q))
    recover = lambda: TrialRuns._saved_snapshot_region(runs, DEGADIS, inputs, meta)
    assert recover() == {'region_id': 'R', 'region_version': 1}
    assert checked == [request]
    request['inputs'] = dict(inputs, release_rate=2.)
    assert recover() == {}
    request['inputs'] = inputs
    old['native_reference'] = dict(ref, sha256='c' * 64)
    assert recover() == {}
    old['native_reference'] = ref
    rows.append(('conflict', dict(request, metadata=dict(old, region_id='other')), {'status': 'succeeded'}))
    with pytest.raises(ValueError, match='不一致'):
        recover()
    rows.pop()
    region.version = 2
    with pytest.raises(ValueError, match='已更新'):
        recover()
    region.version = 1
    region.coordinate_system = dict(crs, coordinate_system_id='other')
    with pytest.raises(ValueError):
        recover()
    def changed_map(session, saved):
        raise ValueError('底图哈希不一致')
    monkeypatch.setattr(project_paths, 'historical_map_path', changed_map)
    with pytest.raises(ValueError, match='底图哈希'):
        recover()
