import json
import sqlite3
import pytest
from module1_support import graph,source_data
from modules.module1_basic_data import Module1Service,SQLiteRepository
from modules.module1_basic_data.importers import read_preview,commit_preview,write_template,write_bundle,read_bundle,safe_path,export_records,read_record_archive
from modules.module1_basic_data.contracts import canonical
from modules.module1_basic_data.repositories import M1Error

@pytest.mark.parametrize('suffix',['json','csv','xlsx'])
def test_explicit_template_preview_import_roundtrip(tmp_path,suffix):
    svc=Module1Service(SQLiteRepository(tmp_path/'db.sqlite'))
    try:
        name='中文模板.'+suffix
        row=dict(kind='source_record',payload_json=canonical(source_data()))
        p=write_template(tmp_path,name,[row])
        assert not p.errors and len(p.rows)==1
        out=commit_preview(svc,tmp_path,p,confirmed_sha256=p.sha256,actor='a',change_reason='explicit import')
        assert out[0].lifecycle_status=='draft' and out[0].payload()['title']==source_data()['title']
        assert p.sha256 in svc.repository.audit_rows()[-1][-1] or p.sha256 in svc.repository.audit_rows()[-1][2]
        with pytest.raises(M1Error):write_template(tmp_path,name,[row])
    finally:svc.repository.close()

def test_import_requires_confirmation_and_unchanged_original(tmp_path):
    svc=Module1Service(SQLiteRepository(tmp_path/'db.sqlite'))
    try:
        p=write_template(tmp_path,'input.json',[dict(kind='source_record',payload_json=canonical(source_data()))])
        with pytest.raises(M1Error):commit_preview(svc,tmp_path,p,confirmed_sha256='0'*64,actor='a',change_reason='bad')
        (tmp_path/'input.json').write_text('{}',encoding='utf-8')
        with pytest.raises(M1Error):commit_preview(svc,tmp_path,p,confirmed_sha256=p.sha256,actor='a',change_reason='changed')
        assert svc.repository.db.execute('select count(*) from records').fetchone()[0]==0
    finally:svc.repository.close()

def test_multirow_import_is_atomic(tmp_path,monkeypatch):
    svc=Module1Service(SQLiteRepository(tmp_path/'db.sqlite'))
    try:
        row=dict(kind='source_record',payload_json=canonical(source_data()))
        p=write_template(tmp_path,'input.csv',[row,row])
        original=svc.repository.put;calls=[]
        def second_fails(*args):
            calls.append(1)
            if len(calls)==2:raise sqlite3.OperationalError('injected second row fault')
            return original(*args)
        monkeypatch.setattr(svc.repository,'put',second_fails)
        with pytest.raises(M1Error):commit_preview(svc,tmp_path,p,confirmed_sha256=p.sha256,actor='a',change_reason='atomic')
        assert svc.repository.db.execute('select count(*) from records').fetchone()[0]==0
        assert not svc.repository.audit_rows()
    finally:svc.repository.close()

def test_invalid_sheet_formula_unknown_column_and_bad_basis(tmp_path):
    from openpyxl import Workbook
    wb=Workbook();ws=wb.active;ws.title='records';ws.append(['kind','payload_json']);ws.append(['source_record','=1+1'])
    wb.save(tmp_path/'formula.xlsx');wb.close()
    with pytest.raises(M1Error,match='formulas'):read_preview(tmp_path,'formula.xlsx')
    (tmp_path/'bad.csv').write_text('kind,wrong\nsource_record,1\n',encoding='utf-8')
    with pytest.raises(M1Error):read_preview(tmp_path,'bad.csv')
    p=write_template(tmp_path,'invalid.json',[dict(kind='gas_mixture',payload_json=canonical(dict(mixture_name='bad',composition_basis='mol%',components=[])))])
    assert p.errors
    svc=Module1Service(SQLiteRepository(tmp_path/'d.db'))
    try:
        with pytest.raises(M1Error):commit_preview(svc,tmp_path,p,confirmed_sha256=p.sha256,actor='a',change_reason='bad')
    finally:svc.repository.close()

@pytest.mark.parametrize('path',['../secret','C:/secret','/secret','a\\b','NUL','a/COM1.txt','bad.','bad ','x:y',''])
def test_path_traversal_reserved_and_ambiguous_paths(path,tmp_path):
    with pytest.raises(M1Error):safe_path(tmp_path,path)

def test_bundle_utf8_roundtrip_and_tamper(tmp_path):
    svc,_,b=graph(tmp_path/'db.sqlite')
    try:
        assert write_bundle(svc,b,tmp_path,'发布包.json')==b
        assert read_bundle(svc,tmp_path,'发布包.json')==b
        raw=json.loads((tmp_path/'发布包.json').read_text(encoding='utf-8'))
        raw['payload']['h2s_mole_fraction']=.2
        (tmp_path/'篡改.json').write_text(json.dumps(raw),encoding='utf-8')
        with pytest.raises(M1Error):read_bundle(svc,tmp_path,'篡改.json')
    finally:svc.repository.close()

def test_geojson_requires_explicit_matching_crs_and_point(tmp_path):
    data=dict(well_name='井',project_id='p',coordinate_system_id='c',coordinate_system_version='1',x_m=10.,y_m=20.,source_record_ids=['s'])
    body={'type':'FeatureCollection','features':[{'type':'Feature','geometry':{'type':'Point','coordinates':[10.,20.]},'properties':data}]}
    f=tmp_path/'well.geojson';f.write_text(json.dumps(body),encoding='utf-8')
    assert not read_preview(tmp_path,f.name).errors
    body['features'][0]['geometry']['coordinates'][0]=True
    f.write_text(json.dumps(body),encoding='utf-8')
    with pytest.raises(M1Error):read_preview(tmp_path,f.name)

@pytest.mark.parametrize('suffix',['json','csv','xlsx'])
def test_record_archive_preserves_versions_without_import_authority(tmp_path,suffix):
    svc,records,b=graph(tmp_path/'db.sqlite')
    try:
        refs=[r.ref for r in records.values()]
        archived=export_records(svc,refs,tmp_path,'archive.'+suffix)
        assert archived==tuple(records.values())
        assert read_record_archive(tmp_path,'archive.'+suffix)==archived
        with pytest.raises(M1Error):read_preview(tmp_path,'archive.'+suffix)
        with pytest.raises((M1Error,FileExistsError)):export_records(svc,refs,tmp_path,'archive.'+suffix)
        with pytest.raises(M1Error):svc.verify_bundle(archived[0].model_dump())
    finally:svc.repository.close()
