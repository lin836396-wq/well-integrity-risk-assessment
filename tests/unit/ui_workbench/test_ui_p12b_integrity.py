"""V72 regression: malformed native artifacts cannot become usable results."""
from pathlib import Path
import pytest
from test_ui_p1_scenarios import ctx
from test_ui_p12b import prepared,submit
from leak_risk_desktop.scenario_workspace import loads,dumps
from leak_risk_desktop.transient_run import TransientRunService
from leak_risk_desktop.transient_browser import inspect_transient_reference,TransientResultBrowser
from leak_risk_desktop.workspace import WorkspaceSession,digest


def damage(data,kind):
    f=data['frames'][0]
    if kind=='frame_missing':data['frames'].pop()
    elif kind=='payload_missing':f.pop('concentrations')
    elif kind=='time':f['output_time_s']+=0.25
    elif kind=='height':f['evaluation_height_m']+=1
    elif kind=='shape':f['field']['mixture_kg_m3']=[[0.0]]
    elif kind=='grid_coordinates':f['field']['global_x_m'][0][0]+=0.5
    elif kind=='unit':f['sampled_maxima'][0]['unit']='Pa'
    elif kind=='unit_semantics':f['sampled_maxima'][0]['quantity']='overpressure'
    elif kind=='receptor_missing':data['receptor_time_series']=[];data['summary']['receptor_record_count']=0
    elif kind=='receptor_duplicate':data['receptor_time_series'][1]=data['receptor_time_series'][0]
    elif kind=='numeric_string':f['field']['mixture_kg_m3'][0][0]='0.0'
    elif kind=='summary_identity':data['summary']['snapshot_id']='forged'
    else:raise AssertionError(kind)


@pytest.mark.parametrize('kind',['frame_missing','payload_missing','time','height','shape',
    'grid_coordinates','unit','unit_semantics','receptor_missing','receptor_duplicate','numeric_string','summary_identity'])
def test_serialized_invalid_contract_never_registered(ctx,monkeypatch,kind):
    import leak_risk_desktop.transient_run as module
    api,doc,ref,svc=prepared(ctx);receipt=submit(api,doc,ref,svc)
    original=module.encoded
    def bad(payload):
        value=loads(dumps(original(payload)));damage(value,kind);return value
    monkeypatch.setattr(module,'encoded',bad)
    state=svc.execute(receipt)
    assert state.status=='failed' and state.error_code=='result_integrity_failed',state
    assert not svc.session().document.result_refs
    assert (Path(receipt.path).parent/'result.json').is_file() # original defect evidence retained
    assert TransientRunService(api.session.path).read(receipt)==state


def test_general_counts_not_fixture_constants(ctx):
    api,doc,ref,svc=prepared(ctx)
    params={**dict(doc.scenario.model_parameters.values),'explicit_output_times_s':[1.,6.,12.],
        'eval_heights_m':[2.], 'fixed_receptors':[], 'domain_x_min_m':-50.,'domain_x_max_m':110.,
        'domain_y_min_m':-55.,'domain_y_max_m':105.,'grid_dx_m':80.,'grid_dy_m':80.}
    doc=api.edit(doc,parameters=params)
    for w in api.validate(doc).report['warnings']:
        if w['requires_confirmation']:doc=api.confirm(doc,w['code'],True)
    ref=api.persist(doc,snapshot=True);receipt=submit(api,doc,ref,svc);state=svc.execute(receipt)
    assert state.status=='succeeded',state
    result=loads(Path(state.result_reference.path).read_text(encoding='utf-8'))
    assert result['summary']['frame_count']==3 and result['summary']['grid_point_count']==9
    assert result['summary']['receptor_record_count']==0


def test_tamper_restart_browser_retains_history_and_zero_solver(ctx,monkeypatch):
    from PySide6.QtWidgets import QApplication
    from leak_risk_desktop.result_browser import ResultBrowser
    import modules.module3_dispersion.router as router
    import modules.module4_fire_explosion.publication as pub
    import services.module3_vce_adapter as link
    app=QApplication.instance() or QApplication([])
    api,doc,ref,svc=prepared(ctx);receipt=submit(api,doc,ref,svc);state=svc.execute(receipt)
    assert state.status=='succeeded'
    path=Path(state.result_reference.path);state_path=path.parent/'state.json';history=state_path.read_bytes()
    fresh=WorkspaceSession();fresh.open(api.session.path,readonly=True)
    errors=[];browser=TransientResultBrowser(fresh,lambda:None,errors.append);browser.lane.setCurrentIndex(1)
    assert browser.rows[0][1].code=='loader_missing'
    # Same browser/service instance: content-hash caching must not mask changes.
    value=loads(path.read_text(encoding='utf-8'));damage(value,'shape');path.write_text(dumps(value),encoding='utf-8')
    def forbidden(*a,**kw):pytest.fail('readonly solver/publisher call')
    for obj,name in ((router,'route_module3'),(pub,'publish_m4_effect_field'),(link,'run_steady_gaussian_vce_link')):
        monkeypatch.setattr(obj,name,forbidden)
    with pytest.raises(ValueError,match='result_changed'):TransientRunService(api.session.path).read(receipt)
    check=inspect_transient_reference(fresh,state.result_reference)
    assert check.code=='result_integrity_failed' and check.capability=='unavailable' and not check.views
    browser.reload();assert browser.rows[0][1].code=='result_integrity_failed'
    monkeypatch.setattr(ResultBrowser,'open_selected',lambda *a:pytest.fail('invalid detail opened'))
    browser.open_selected();assert errors and '完整性检查未通过' in str(errors[-1])
    assert state_path.read_bytes()==history
    assert fresh.document.result_refs==(state.result_reference,) # reference not silently deleted
    browser.close()


def test_forged_consistent_hash_cannot_hide_structural_fault(ctx):
    api,doc,ref,svc=prepared(ctx);receipt=submit(api,doc,ref,svc);state=svc.execute(receipt)
    assert state.status=='succeeded'
    path=Path(state.result_reference.path);raw=loads(path.read_text(encoding='utf-8'));damage(raw,'unit')
    path.write_text(dumps(raw),encoding='utf-8')
    forged=state.result_reference.model_copy(update={'sha256':digest(path.read_bytes())})
    disk=svc.session();disk.revise(result_refs=(forged,));disk.save()
    state_path=path.parent/'state.json'
    state_path.write_text(state.model_copy(update={'result_reference':forged}).model_dump_json(),encoding='utf-8')
    history=state_path.read_bytes()
    restarted=TransientRunService(api.session.path)
    with pytest.raises(ValueError,match='result_integrity_failed'):restarted.read(receipt)
    check=inspect_transient_reference(restarted.session(),forged)
    assert check.code=='result_integrity_failed' and not check.views
    assert state_path.read_bytes()==history


def test_readback_input_fingerprint_and_identity(ctx):
    api,doc,ref,svc=prepared(ctx);receipt=submit(api,doc,ref,svc);state=svc.execute(receipt)
    assert state.status=='succeeded'
    task=svc.submission(receipt);p=Path(task.native_input.path)
    p.write_bytes(p.read_bytes()+b' ')
    with pytest.raises(ValueError,match='input_changed'):svc._result_readback(task,Path(state.result_reference.path))
