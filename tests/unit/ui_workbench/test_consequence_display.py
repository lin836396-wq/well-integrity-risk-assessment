"""Shared consequence display preferences and source routing; no solving."""
from types import SimpleNamespace
import pytest
from leak_risk_desktop.m6_jet_fire import JetFirePage
from leak_risk_desktop.m6_vce import VcePage
from leak_risk_desktop.m6_fireball import FireballPage
from leak_risk_desktop.m6_view_state import ViewPreferences


def selection(model,task='task'):
    return SimpleNamespace(model=model,context=SimpleNamespace(region_id='region',version=3),
                           results=SimpleNamespace(currentData=lambda:task))


@pytest.mark.parametrize('model,key',[
    ('jet_fire','region:3:task'),('fireball','fireball:region:3:task'),('vce','vce:region:3:task')])
def test_palette_namespace_keeps_legacy_jet_keys(model,key):
    assert JetFirePage.palette_key(selection(model))==key
    assert JetFirePage.palette_key(selection(model,None)) is None


@pytest.mark.parametrize('kind,model,key',[
    ('m4','vce','inputs'),('link','steady_vce','options')])
def test_vce_both_sources_keep_explicit_explosion_center(kind,model,key):
    request=dict(kind=kind,model=model,inputs=dict(source_x_m=12,source_y_m=34),
                 options=dict(explosion_source_x_m=56,explosion_source_y_m=78))
    page=SimpleNamespace(request=request)
    assert VcePage.accept_request(page,request)
    assert VcePage.source_point(page)==((12,34) if key=='inputs' else (56,78))
    assert VcePage.display_unit=='kPa' and VcePage.thresholds_key=='thresholds_kpa'


def test_no_new_source_route_or_quantity():
    assert not VcePage.accept_request(None,dict(kind='m3',model='gaussian_briggs_v1.1'))
    assert FireballPage.display_unit=='kW/m²'
    assert FireballPage.values_key=='values_kw_m2'


def test_three_models_and_two_vce_results_save_independently(tmp_path):
    path=tmp_path/'project.json';path.write_text('{}')
    doc=SimpleNamespace(workspace_id='p')
    session=SimpleNamespace(path=path,document=doc,saved=doc,readonly=False)
    prefs=ViewPreferences(session)
    choices=[('jet_fire','task','red_light'),('fireball','task','red_blue'),
             ('vce','direct','red_light'),('vce','linked','red_blue')]
    for model,task,colour in choices:
        prefs.jet_palettes[JetFirePage.palette_key(selection(model,task))]=colour
    assert prefs.save()=='显示设置已保存。'
    assert ViewPreferences(session).jet_palettes==prefs.jet_palettes
    session.document=SimpleNamespace(workspace_id='another')
    assert ViewPreferences(session).jet_palettes=={}
