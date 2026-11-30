"""Real report acceptance and synthetic failure cases; no report in the release."""
from pathlib import Path
from copy import deepcopy
from decimal import Decimal
import hashlib
import os
import sqlite3

import pytest
from pypdf import PdfReader, PdfWriter
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QCheckBox, QLabel
from leak_risk_desktop.gas_report_pdf import read_report, parse_pages, station_key
from leak_risk_desktop.gas_report_dialog import GasReportDialog
from test_ui_m1_gas_composition import app, _window, _close, _valid, sqlite_count
from test_fire_linked_controls import ctx, prepare_linked


REFERENCE = Path(os.environ.get('WELLSTATIONRISK_TEST_GAS_PDF', str(Path.home()/'Desktop/天然气（高石009-H18井）(YS26060082).pdf')))
EXPECTED_SHA = '6c54613ae5caa4ae0d9c5b0daaacd070e3200b91ba989796794e6c45f1c67a67'


@pytest.fixture(scope='module')
def pages():
    if not REFERENCE.is_file():
        pytest.skip('Set WELLSTATIONRISK_TEST_GAS_PDF to the original acceptance PDF')
    assert hashlib.sha256(REFERENCE.read_bytes()).hexdigest() == EXPECTED_SHA
    return [p.extract_text() for p in PdfReader(REFERENCE).pages]


@pytest.fixture
def report(pages):
    return read_report(REFERENCE)


def test_reference_all_rows_states_and_totals(report):
    expected = {'氦气': .04, '氢气': .46, '氮气': 1.41, '二氧化碳': 3.89, '甲烷': 93.75,
                '乙烷': .04, '丙烷': None, '正丁烷': .07, '异丁烷': .03, '异戊烷': None,
                '正戊烷': None, '新戊烷': None, '己烷及更重组分': None, '硫化氢': .31}
    assert len(report.components) == 14
    assert {r.name: r.value for r in report.components} == expected
    assert report.detected_total == Decimal('100.00')
    # Actual PDF contains FIVE nondetects (the request's '4' is inconsistent).
    assert report.nondetect_count == 5
    assert all(r.raw == '未检出' and r.detection_limit_percent == .01 for r in report.components if r.not_detected)
    assert not report.errors


def test_metadata_pressure_reference_and_auxiliary(report):
    m = report.metadata
    assert m['报告编号'] == 'YS26060082' and m['样品编号'] == 'ES26007537'
    assert m['样品名称'] == '天然气(高石009-H18井A环空)'
    assert m['取样日期'] == '2026-06-02' and m['检验日期'] == '2026-06-02至2026-06-08'
    assert '4.5MPa' in m['取样位置']
    assert (m['参比压力（kPa）'], m['参比温度（℃）']) == (101.325, 20)
    assert m['检测单位'] == '陕西省石油产品质量监督检验二站有限公司'
    expected = {'密度': .7219, '相对密度': .5994, '高位发热量': 35.06, '低位发热量': 31.59,
                '沃泊指数': 45.291, '压缩因子': .9981, '硫化氢质量浓度': 4440, '硫化氢体积分数': .31}
    assert {k: v['value'] for k, v in report.properties.items()} == expected
    assert report.h2s_check == '核对一致'
    values = report.values(confirm_nondetect=True, confirm_unsupported=True)
    assert values['H2S'] == .31 and sum(values.values()) == pytest.approx(100)
    assert not {'pressure_pa', 'temperature_k', 'density', 'nC6'} & values.keys()


def test_nondetect_requires_explicit_acknowledgements(report):
    with pytest.raises(ValueError, match='未检出'):
        report.values()
    with pytest.raises(ValueError, match='新戊烷'):
        report.values(confirm_nondetect=True)
    values = report.values(confirm_nondetect=True, confirm_unsupported=True)
    assert values['C3'] == values['iC5'] == values['nC5'] == values['C6+'] == 0
    assert not any(r.code == 'nC6' for r in report.components)


def test_cross_page_whitespace_and_headers(pages):
    body = pages[3]
    left, right = body.split('8 正丁烷', 1)
    altered = pages[:3] + [left, '检测报告\n共4页 第3页\n序号 检测项目 检测结果 检测依据\n8 正 丁 烷'+right.replace('(mol/mol)%', '（mol / mol）％').replace('己烷及更重组分', '己烷及\n更重组分')] + pages[4:]
    r = parse_pages(altered)
    assert len(r.components) == 14 and r.detected_total == 100 and not r.errors


def test_values_and_identity_not_hardcoded(pages):
    altered = [p.replace('YS26060082', 'AB12345678').replace('高石009-H18', '验证井123-X2').replace('93.75', '93.65').replace('1.41', '1.51') for p in pages]
    r = parse_pages(altered)
    assert r.metadata['报告编号'] == 'AB12345678'
    assert next(x for x in r.components if x.code == 'C1').value == 93.65
    assert next(x for x in r.components if x.code == 'N2').value == 1.51
    assert r.detected_total == 100 and not r.errors


@pytest.mark.parametrize('old,new,reason', [
    ('硫化氢体积分数，% 0.31', '硫化氢体积分数，% 0.32', '硫化氢'),
    ('氦气，(mol/mol)% 0.04', '未知气体，(mol/mol)% 0.04', '不支持'),
    ('(mol/mol)%', '(g/g)%', '单位'),
    ('氦气，(mol/mol)% 0.04', '氦气 0.04', '单位'),
    ('93.75', '91.75', '合计'),
    ('天然气组成检测结果', '无法识别的表', '无法识别'),
    ('天然气组成检出限0.01%', '检出限未说明', '检出限'),
    ('7 丙烷，(mol/mol)% 未检出', '7 氦气，(mol/mol)% 0.01', '冲突'),
    ('0.04 GB/T', 'NaN GB/T', '无法可靠读取'),
])
def test_invalid_reports_never_partially_fill(pages, old, new, reason):
    r = parse_pages([p.replace(old, new) for p in pages])
    assert any(reason in e for e in r.errors), r.errors
    with pytest.raises(ValueError):
        r.values(confirm_nondetect=True, confirm_unsupported=True)


@pytest.mark.parametrize('kind', ['scanned', 'encrypted', 'corrupt', 'missing'])
def test_file_failures(tmp_path, kind):
    p = tmp_path/'input.pdf'
    if kind in ('scanned', 'encrypted'):
        w = PdfWriter(); w.add_blank_page(100, 100)
        if kind == 'encrypted':
            w.encrypt('not-a-user-password')
        with p.open('wb') as stream:
            w.write(stream)
    elif kind == 'corrupt':
        p.write_bytes(b'%PDF-corrupt')
    expected = {'scanned': '扫描版PDF', 'encrypted': '密码保护', 'corrupt': 'PDF读取失败', 'missing': 'PDF读取失败'}
    with pytest.raises(ValueError, match=expected[kind]):
        read_report(p)


def test_station_identity_is_exact_and_confirmed(app, report):
    assert station_key('高石 009－H18井') == station_key('高石009-H18')
    assert station_key('高石009-H1') != station_key('高石009-H18井')
    d = GasReportDialog(report, {}, [('a', '其他井'), ('b', '高石009-H18井')], ['a'])
    try:
        checks = d.findChildren(QCheckBox)
        assert len(checks) == 1
        assert checks[0].text() == '我已核对识别结果和处理规则，确认填入所选井站'
        assert '可能不一致' in d.target_notice.text() and not d.accept_button.isEnabled()
        d.confirm_check.setChecked(True)
        assert d.accept_button.isEnabled()  # Explicit mismatch acceptance is permitted.
        d.confirm_check.setChecked(False)
        assert not d.accept_button.isEnabled()
        d.confirm_check.setChecked(True)
        d.target.setCurrentIndex(2)
        assert not d.confirm_check.isChecked() and not d.accept_button.isEnabled()
        assert '井号核对一致' in d.target_notice.text()
        assert d.table.rowCount() == 17
        labels = '\n'.join(label.text() for label in d.findChildren(QLabel))
        assert '未检出：5项' in labels and '归一化前合计：100.00%' in labels and '归一化后合计：100.00%' in labels
        assert '新戊烷' in d.warning.toPlainText() and '本次忽略数值填入' in d.warning.toPlainText()
        d.reject()
        assert d.result() == QDialog.DialogCode.Rejected
    finally:
        d.close()


def test_reselect_creates_fresh_unconfirmed_preview(app, report):
    first = GasReportDialog(report, {}, [('a', '高石009-H18井')], ['a'])
    try:
        first.confirm_check.setChecked(True)
        assert first.accept_button.isEnabled()
        first.reselect.click()
        assert first.result() == GasReportDialog.RESELECT
    finally:
        first.close()
    second = GasReportDialog(report, {}, [('a', '高石009-H18井')], ['a'])
    try:
        assert not second.confirm_check.isChecked()
        assert not second.accept_button.isEnabled()
    finally:
        second.close()


def test_serious_error_blocks_single_confirmation(app, report):
    broken = deepcopy(report)
    broken.errors.append('组分合计异常且无法归一化')
    dialog = GasReportDialog(broken, {}, [('a', '高石009-H18井')], ['a'])
    try:
        dialog.confirm_check.setChecked(True)
        assert not dialog.accept_button.isEnabled()
    finally:
        dialog.close()


def fill(gas, report):
    target = gas.station_list.item(0).data(Qt.ItemDataRole.UserRole)
    gas.fill_gas_report(report, [target], confirm_target=True, confirm_nondetect=True, confirm_unsupported=True)
    return target


def test_fill_save_trace_deduplicate_and_reopen(tmp_path, app, report):
    window, _, gas = _window(tmp_path, app)
    try:
        db = Path(window.session.document.m1_database)
        before = db.read_bytes()
        target = fill(gas, report)
        assert db.read_bytes() == before  # Confirm Fill is not a save.
        assert gas.inputs['H2S'].text() == '0.31' and gas.inputs['He'].text() == '0.04'
        assert gas.inputs['nC6'].text() == '' and gas.inputs['C6+'].text() == '0'
        assert gas.save() == 'saved'
        identity = (gas.current.composition_id, gas.current.version)
        first = gas.current
        receipt = gas.manager.reports(first)[0]
        assert receipt['metadata']['参比压力（kPa）'] == 101.325
        assert receipt['properties']['密度']['value'] == .7219
        assert sum(c['not_detected'] for c in receipt['components']) == 5
        assert receipt['confirmed_targets'] == [target] and not receipt['edited_after_import']
        fill(gas, report)
        assert gas.save() == 'saved'
        assert (gas.current.composition_id, gas.current.version) == identity
        assert sqlite_count(db, 'm1_gas_compositions') == 1
        assert sqlite_count(db, 'm1_gas_pdf_reports') == 1
        workspace = window.session.path
    finally:
        _close(window, app)
    from leak_risk_desktop.m1_aggregate_window import M1AggregateMainWindow
    other = M1AggregateMainWindow()
    try:
        other.session.open(workspace); other.reset_context(); other.navigate(1)
        g = other.m1_data.gas_page; g.refresh_context(force=True); g.list_widget.setCurrentRow(0)
        assert g.current.content_sha256 == first.content_sha256
        assert g.manager.reports(g.current)[0] == receipt
    finally:
        _close(other, app)


def test_cancel_and_failure_leave_original_unchanged(tmp_path, app, report):
    window, _, gas = _window(tmp_path, app)
    try:
        _valid(gas); assert gas.save() == 'saved'
        before = gas._signature(); db = Path(window.session.document.m1_database); raw = db.read_bytes()
        d = GasReportDialog(report, {k: e.text() for k, e in gas.inputs.items()}, [('test', '测试井')], ['test'])
        d.reject(); d.close()
        assert gas._signature() == before and db.read_bytes() == raw
        with pytest.raises(ValueError, match='目标井站'):
            gas.fill_gas_report(report, ['unknown'], confirm_target=True, confirm_nondetect=True, confirm_unsupported=True)
        assert gas._signature() == before and db.read_bytes() == raw
        fill(gas, report); gas.cancel()
        assert gas._signature() == before and db.read_bytes() == raw
    finally:
        _close(window, app)


def test_physical_change_keeps_history_and_changes_current(tmp_path, app, report):
    from common.gas_identity import compare_components
    from common.composition_source import rows_from_percent
    window, _, gas = _window(tmp_path, app)
    try:
        _valid(gas); assert gas.save() == 'saved'
        old = gas.current
        target = fill(gas, report); assert gas.save() == 'saved'
        new = gas.current
        assert new.version == old.version+1
        assert gas.manager.get(old.composition_id, old.version) == old
        assert gas.manager.current(new.region_record_id, new.region_version, target) == new
        assert gas.list_widget.count() == 1
        assert compare_components(rows_from_percent(new.adopted_mol_percent), rows_from_percent(old.adopted_mol_percent)).status == 'mismatch'
    finally:
        _close(window, app)


def test_trace_failure_rolls_back_gas_and_current(tmp_path, app, report, monkeypatch):
    from modules.module1_basic_data import gas_report_trace
    window, _, gas = _window(tmp_path, app)
    try:
        _valid(gas); assert gas.save() == 'saved'
        old = gas.current
        target = fill(gas, report)
        def fail(*args):
            raise ValueError('内部测试：报告依据写入失败')
        monkeypatch.setattr(gas_report_trace, 'store_report', fail)
        assert gas.save() == 'failed'
        assert gas.manager.current(old.region_record_id, old.region_version, target) == old
        assert sqlite_count(Path(window.session.document.m1_database), 'm1_gas_compositions') == 1
        assert gas.dirty
    finally:
        _close(window, app)


def test_target_changed_after_fill_blocks_save(tmp_path, app, report):
    window, _, gas = _window(tmp_path, app)
    try:
        fill(gas, report); gas.station_list.clearSelection()
        assert gas.save() == 'failed' and gas.current is None
    finally:
        _close(window, app)


def test_manual_edit_preserves_original_report_as_history(tmp_path, app, report):
    window, _, gas = _window(tmp_path, app)
    try:
        fill(gas, report)
        gas.inputs['C1'].setText('93.65'); gas.inputs['N2'].setText('1.51')
        assert gas.save() == 'saved'
        receipt = gas.manager.reports(gas.current)[0]
        assert receipt['edited_after_import'] and receipt['saved_values']['N2'] == 1.51
        assert next(x for x in receipt['components'] if x['code'] == 'N2')['value'] == 1.41
    finally:
        _close(window, app)


def test_pdf_save_marks_real_old_result_incompatible_without_recalculation(ctx, report):
    from leak_risk_desktop.gas_compatibility import request_compatibility
    from leak_risk_desktop.jet_fuel import resolve_gas
    from leak_risk_desktop.m1_gas import GasCompositionManager
    w, _, _ = ctx
    p = w.fire_page
    task = prepare_linked(p, w)
    old_request = deepcopy(w.trial_runs().request(task))
    assert request_compatibility(w.session, old_request).status == 'compatible'
    record = resolve_gas(w.session, p.region.currentData(), p.well.currentData())
    manager = GasCompositionManager(w.session)
    adopted = dict.fromkeys(record.adopted_mol_percent, 0.0)
    adopted.update(report.values(confirm_nondetect=True, confirm_unsupported=True))
    before_tasks = len(w.trial_runs().list())
    new = manager.save(region_id=record.region_record_id, region_version=record.region_version,
        name=record.name, sample_period=report.metadata['取样日期'], data_source='PDF测试', notes=None,
        raw_mol_percent=adopted, adopted_mol_percent=adopted, normalized=False,
        c6_plus_molar_mass_g_mol=None, c6_plus_source=None, station_scope=record.station_scope,
        station_ids=record.station_ids, composition_id=record.composition_id,
        version=record.version, expected_etag=record.etag, report_evidence=report.evidence())
    p.refresh_steady_sources()
    assert request_compatibility(w.session, old_request).status == 'mismatch'
    assert '历史结果｜采用旧组分' in p.steady.currentText()
    assert w.trial_runs().request(task) == old_request
    assert len(w.trial_runs().list()) == before_tasks
    assert manager.get(record.composition_id, record.version) == record
    assert new.version == record.version+1
