"""QTest editor operations and package round trips (not manual desktop QA)."""
import copy
import hashlib
from PySide6.QtCore import Qt,QEvent
from PySide6.QtTest import QTest
import pytest
from test_risk_v14_editor import ctx,base_ctx,app,click,generate,sources
from leak_risk_desktop.risk_workspace import save_editor,load_editor,SUFFIX
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.project_transfer import export_project,import_project
from modules.module5_risk.scenario_frequency import evaluate


def populate(p):
    p._rows=[dict(task=str(i+1)*32,name='UI测试 '+kind,kind=kind,state='succeeded',selected=False,
        frequency='',exposure_s='') for i,kind in enumerate(('vce','jet_fire','fireball','toxic_dispersion'))]
    p.fill_sources()


def type_value(edit,text,app):
    edit.setFocus();edit.selectAll();QTest.keyClicks(edit,text);app.processEvents()


def test_four_types_switch_and_edit(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;populate(p)
    for i,fs in enumerate(('1e-5','2.5e-6','1e-6','1.332375e-5')):
        p.sources.setCurrentCell(i,1);app.processEvents()
        for key,value in dict(frequency=fs,weather_probability='1',wind_probability='1',immediate_probability='.2').items():
            type_value(p.frequency_fields[key],value,app)
        if i in (0,3):type_value(p.frequency_fields['delayed_probability'],'.25',app)
        assert p.frequency_form.isRowVisible(p.frequency_labels['delayed_probability'])==(i in (0,3))
        assert p.effect_form.isRowVisible(p.exposure_label)==(i!=0)
        if i: type_value(p.exposure,'10',app)
        assert float(p.joint_frequency.text().split()[0])==pytest.approx([2e-6,5e-7,2e-7,7.99425e-6][i])
        assert not p.exposure.isReadOnly()
    assert p._rows[3]['exposure_s']=='600.0'
    before=copy.deepcopy(p._rows)
    for i in (1,0,3,2):p.sources.setCurrentCell(i,1);app.processEvents()
    assert p._rows==before
    assert p.sources.columnCount()==3
    click(p,'保存风险设置',app);assert not p.dirty
    p.sources.setCurrentCell(1,1);type_value(p.frequency_fields['immediate_probability'],'0',app)
    assert p.joint_frequency.text()=='0 次/年' and p.dirty


def test_legacy_backup_and_unknown_probability(ctx,app):
    w,path,_=ctx;w.navigate(5);p=w.risk_page;populate(p)
    p._rows[0]['probability']='.2';p.capture();old=copy.deepcopy(p.export_editor())
    save_editor(w.session,old);original=path.with_suffix(SUFFIX).read_bytes()
    p.fill_sources();assert '不能反推' in p.branch_note.text()
    assert p.frequency_fields['weather_probability'].text()==''
    p.sources.cellWidget(0,0).setChecked(True)
    with pytest.raises(ValueError,match='天气概率'):p.selected_rows()
    type_value(p.frequency_fields['frequency'],'2e-5',app);p.save()
    backups=list(path.parent.glob('*.risk-editor.json.before-branches-*.bak'))
    assert len(backups)==1 and backups[0].read_bytes()==original
    assert load_editor(w.session)['regions'][p.key]['rows'][0]['probability']=='.2'


def test_parameters_round_trip_package_without_result_copy(ctx,tmp_path,app):
    w,path,_=ctx;w.navigate(5);p=w.risk_page;populate(p)
    for i in range(4):
        p.sources.setCurrentCell(i,1)
        for key in ('frequency','weather_probability','wind_probability','immediate_probability','delayed_probability'):
            type_value(p.frequency_fields[key],str((i+1)/10),app)
        if i:type_value(p.exposure,str(i+5),app)
    p.save();expected=copy.deepcopy(p.export_editor())
    package=export_project(path,tmp_path/'四类事故.wsrproject',risk_editor_state=expected)
    target=import_project(package,tmp_path/'中文 space')
    fresh=TrialMainWindow()
    try:
        fresh.open_project(str(target));fresh.navigate(5);app.processEvents();other=fresh.risk_page
        # These are UI-only fixture rows with no consequence files, hence
        # source availability must become missing, never fake success.
        assert len(other._rows)==4
        for a,b in zip(p._rows,other._rows):
            for key in ('task','frequency','exposure_s','weather_probability','wind_probability','immediate_probability','delayed_probability','conditional_delayed_probability'):
                assert a.get(key)==b.get(key)
            assert b['state']=='来源已缺失'
        other.save();package2=export_project(target,tmp_path/'再次导出.wsrproject',risk_editor_state=other.export_editor())
        assert package2.exists()
    finally:
        fresh.risk_page.dirty=False;sources._close(fresh,app);fresh.deleteLater();app.sendPostedEvents(None,QEvent.Type.DeferredDelete)


def test_frequency_edit_does_not_rewrite_formatted_toxic_duration(ctx,app):
    w,_,_=ctx;w.navigate(5);p=w.risk_page;populate(p)
    precise='1234.5678901234567';p._rows[3]['exposure_s']=precise
    p.sources.setCurrentCell(3,1);app.processEvents()
    type_value(p.frequency_fields['frequency'],'1e-5',app)
    assert p._rows[3]['exposure_s']==precise


def test_historical_toxic_settings_require_explicit_correction(ctx,app):
    w,path,_=ctx
    w.navigate(5);p=w.risk_page;populate(p)
    row=p._rows[3]
    row.update(selected=True,frequency='1e-5',weather_probability='.5',wind_probability='.25',
               immediate_probability='.2',delayed_probability='.9',exposure_s='3600')
    p.fill_sources();p.sources.setCurrentCell(3,1)
    assert p.frequency_fields['delayed_probability'].text()==''
    assert p.exposure.text()=='60' and '不能超过30 min' in p.effective_time.text()
    with pytest.raises(ValueError,match='延迟点火概率'):p.save()
    type_value(p.frequency_fields['delayed_probability'],'.3',app)
    assert p.joint_frequency.text()=='7e-07 次/年'
    with pytest.raises(ValueError,match='不能超过30 min'):p.save()
    type_value(p.exposure,'30',app);p.save()
    saved=load_editor(w.session)['regions'][p.key]['rows'][3]
    assert saved['delayed_probability']=='.9'
    assert float(saved['conditional_delayed_probability'])==.3 and float(saved['exposure_s'])==1800


def test_radio_source_is_exclusive_and_independent_of_edit_focus(ctx,app):
    from PySide6.QtWidgets import QRadioButton,QPushButton
    w,_,_=ctx
    w.navigate(5)
    p=w.risk_page
    populate(p)
    assert not {'全选','取消全选'} & {b.text() for b in p.tabs.widget(0).findChildren(QPushButton)}
    assert all(isinstance(p.sources.cellWidget(i,0),QRadioButton) for i in range(4))
    with pytest.raises(ValueError,match='请单选一个独立后果来源'):p.selected_rows()
    QTest.mouseClick(p.sources.cellWidget(0,0),Qt.MouseButton.LeftButton)
    p._rows[1].update(frequency='1e-5',weather_probability='1',wind_probability='1',
                        immediate_probability='.2',exposure_s='20')
    QTest.mouseClick(p.sources.cellWidget(1,0),Qt.MouseButton.LeftButton)
    assert not p.sources.cellWidget(0,0).isChecked()
    assert p.sources.currentRow()==1
    p.sources.setCurrentCell(3,1)
    assert p.selection_count.text()=='本次计算来源：'+p._rows[1]['name']
    assert [r['task'] for r in p.selected_rows()]==[p._rows[1]['task']]
    p._rows.reverse()
    p.fill_sources()
    p.save()
    rows=load_editor(w.session)['regions'][p.key]['rows']
    assert [r['task'] for r in rows if r['selected']]==['2'*32]


def test_historical_multi_source_draft_is_not_silently_rewritten(ctx,app):
    w,path,_=ctx;w.navigate(5);p=w.risk_page;populate(p)
    for row in p._rows[:2]:row['selected']=True
    p.capture();save_editor(w.session,p.export_editor())
    original=path.with_suffix(SUFFIX).read_bytes();rows=copy.deepcopy(p._rows)
    p.fill_sources()
    assert p._rows==rows and '历史设置含多个来源' in p.selection_count.text()
    assert not any(p.sources.cellWidget(i,0).isChecked() for i in range(4))
    with pytest.raises(ValueError,match='请单选'):p.selected_rows()
    assert path.with_suffix(SUFFIX).read_bytes()==original
    QTest.mouseClick(p.sources.cellWidget(1,0),Qt.MouseButton.LeftButton)
    assert [r['task'] for r in p._rows if r['selected']]==['2'*32]
    assert path.with_suffix(SUFFIX).read_bytes()==original
