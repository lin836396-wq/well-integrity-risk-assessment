import json
from copy import deepcopy
from pathlib import Path
import pytest
from test_fire_linked_controls import ctx,app,fill,prepare_linked
from test_multicomponent_fire_ui import set_multi,submit_sync
from leak_risk_desktop.fire_drafts import save_drafts
from leak_risk_desktop.jet_fuel import resolve_gas
from leak_risk_desktop.m1_gas import GasCompositionManager
from common.composition_source import source_snapshot,rows_from_percent,validate_snapshot
from common.gas_identity import fingerprint,canonical_components,compare_components

def custom(p,values=None):
    p.composition_source.setCurrentIndex(p.composition_source.findData('custom_composition'))
    p._composition_snapshot=source_snapshot('custom_composition',rows_from_percent(values or {'C1':90.,'C2':5.,'H2S':1.,'N2':4.}),
        record_id='CUSTOM-test',record_version=1,**p.composition_owner())
    p.sync_composition_summary()

def save_record(w,r,values=None,new=False):
    values=values or r.adopted_mol_percent
    args=dict(region_id=r.region_record_id,region_version=r.region_version,name=r.name,
        sample_period=r.sample_period,data_source=r.data_source,notes=r.notes,raw_mol_percent=values,
        adopted_mol_percent=values,normalized=False,c6_plus_molar_mass_g_mol=r.c6_plus_molar_mass_g_mol,
        c6_plus_source=r.c6_plus_source,station_scope=r.station_scope,station_ids=r.station_ids)
    if not new:args.update(composition_id=r.composition_id,version=r.version,expected_etag=r.etag)
    return GasCompositionManager(w.session).save(**args)

@pytest.mark.parametrize('mode',['jet_fire','fireball','vce'])
@pytest.mark.parametrize('source',['current_base_data','custom_composition'])
def test_modes_save_compute_reopen_and_no_silent_overwrite(ctx,app,mode,source):
    w,path,_=ctx;p=w.fire_page;fill(p,mode)
    if source=='custom_composition':custom(p)
    body=p.save_linked();saved=deepcopy(body['metadata']['composition_source'])
    assert saved['source_mode']==source
    assert saved['source_task_id'] is None
    assert saved['derived_parameters']['fuel_molar_coefficient']>0
    task,request=submit_sync(w,p)
    assert request['metadata']['composition_source']==saved
    result_source=json.loads((w.trial_runs().root/task/'composition_source.json').read_text(encoding='utf-8'))
    assert result_source==saved
    set_multi(w,p)
    p.load_body(body)
    assert p.effective_composition()==saved
    save_drafts(w.session,p.export_editor());w.open_project(str(path));w.navigate(4);p=w.fire_page
    assert p.effective_composition()==saved
    prepared=p.prepare_body()['metadata']['composition_source']
    if source=='current_base_data':assert prepared['physical_fingerprint']!=saved['physical_fingerprint']
    else:assert prepared==saved
    assert body['metadata']['composition_source']==saved
    p.adopt_current_composition()
    assert p.effective_composition()['source_mode']=='current_base_data'
    assert p.effective_composition()['physical_fingerprint']!=saved['physical_fingerprint']

def test_version_dedup_current_and_history(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p)
    r=resolve_gas(w.session,p.region.currentData(),p.well.currentData());original=r.model_dump()
    same=save_record(w,r);assert (same.composition_id,same.version)==(r.composition_id,r.version)
    duplicate=save_record(w,r,new=True);assert duplicate==r
    changed=set_multi(w,p);assert changed.version==r.version+1
    manager=GasCompositionManager(w.session)
    assert manager.get(r.composition_id,r.version).model_dump()==original
    assert manager.current(r.region_record_id,r.region_version,r.station_ids[0])==changed
    assert save_record(w,changed)==changed
    with pytest.raises(ValueError):save_record(w,r)

def test_linked_source_readonly_stale_blocks_and_fresh_selects(ctx):
    w,_,_=ctx;p=w.fire_page
    old=prepare_linked(p,w)
    value=p.effective_composition()
    assert value['source_mode']=='linked_dispersion'
    assert value['components']==w.trial_runs().request(old)['inputs']['components']
    assert p.composition_source.isHidden() and p.composition_edit.isHidden()
    with pytest.raises(ValueError):p.composition_dialog(True)
    set_multi(w,p)
    p.refresh_steady_sources()
    assert '旧版天然气组成' in p.failure_detail.text()
    with pytest.raises(ValueError):p.effective_composition()
    new=prepare_linked(p,w)
    assert new!=old and p.steady.currentData()==new
    assert p.effective_composition()['source_task_id']==new

@pytest.mark.parametrize('key,value',[('workspace_id','other'),('region_id','other'),('region_version',99),('station_id','other')])
def test_snapshot_owner_guard(ctx,key,value):
    w,_,_=ctx;p=w.fire_page;fill(p);s=p.effective_composition();owner=p.composition_owner();owner[key]=value
    with pytest.raises(ValueError):validate_snapshot(s,**owner)

def test_physical_values_and_alias_fingerprint():
    a=rows_from_percent({'CH4':90.,'H2S':10.});b=rows_from_percent({'H2S':10.,'C1':90.,'CO2':0.})
    assert fingerprint(canonical_components(a))==fingerprint(canonical_components(b))
    owner=dict(workspace_id='w',region_id='r',region_version=1,station_id='s')
    x=source_snapshot('custom_composition',a,record_id='a',record_version=1,**owner)
    y=source_snapshot('custom_composition',rows_from_percent({'C1':80.,'H2S':20.}),record_id='b',record_version=1,**owner)
    for k in ('fuel_molar_coefficient','molar_mass_g_mol'):assert x['derived_parameters'][k]!=y['derived_parameters'][k]
    for k in ('lfl_vol_percent','ufl_vol_percent'):assert x['derived_parameters']['flammability'][k]!=y['derived_parameters']['flammability'][k]
    with pytest.raises(ValueError):source_snapshot('custom_composition',a,source_task_id='old',**owner)

@pytest.mark.parametrize('values',[{'unknown':100},{'C1':99},{'C1':-1,'H2S':101},{'C1':float('nan')},{'C1':True}])
def test_custom_invalid(values):
    with pytest.raises(ValueError):rows_from_percent(values)

def test_old_full_input_recovered_missing_not_replaced(ctx):
    w,_,_=ctx;p=w.fire_page;fill(p);body=p.save_linked();expected=body['inputs']['fuel_composition']
    body['metadata'].pop('composition_source');set_multi(w,p);p.load_body(body)
    assert p.effective_composition()['provenance'].startswith('由历史计算输入核对')
    prepared=p.prepare_body()
    assert prepared['inputs']['fuel_composition']['adopted_mol_percent']!=expected['adopted_mol_percent']
    assert body['inputs']['fuel_composition']==expected
    assert prepared['metadata']['composition_source']['source_mode']=='current_base_data'
    fill(p,'vce');old=p.save_linked();old['metadata'].pop('composition_source');p.load_body(old)
    with pytest.raises(ValueError,match='历史来源信息不完整'):p.effective_composition()

def test_reference_safe_cleanup(ctx,tmp_path):
    from modules.module1_basic_data.gas_composition import _record
    from leak_risk_desktop.gas_retention import audit,clean_duplicates
    w,path,_=ctx;p=w.fire_page;fill(p);r=resolve_gas(w.session,p.region.currentData(),p.well.currentData());save_record(w,r)
    manager=GasCompositionManager(w.session)
    with manager.service(write=True) as svc:
        repo=svc.repository;values=r.model_dump(exclude={'content_sha256','composition_id'})
        with repo.transaction():
            repo.put(_record(composition_id='orphan-copy',**values),None)
            repo.put(_record(composition_id='referenced-copy',**values),None)
        (path.parent/'historical-audit.json').write_text(json.dumps({'record_id':'referenced-copy'}),encoding='utf-8')
        report=audit(repo,svc.owner,path)
        assert [x['composition_id'] for x in report['candidates']]==['orphan-copy']
        cleaned=clean_duplicates(repo,svc.owner,path,tmp_path/'cleanup.json')
        assert len(cleaned['candidates'])==1
        assert repo.get(svc.owner,'referenced-copy',1)
        assert repo.get(svc.owner,r.composition_id,r.version)
        assert not repo.db.execute("SELECT 1 FROM m1_gas_compositions WHERE composition_id='orphan-copy'").fetchone()
