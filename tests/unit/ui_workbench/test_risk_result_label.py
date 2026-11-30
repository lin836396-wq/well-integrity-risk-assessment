from leak_risk_desktop.risk_result_label import risk_result_label


def request():
    return dict(metadata={'name':'风险筛查 · 高石009-H18'},created_at='2020-01-01T00:00:00+00:00',
        inputs={'base':{'selected_scenario_ids':['f'],'scenarios':[
            {'scenario_id':'f','consequence_type':'fireball'},
            {'scenario_id':'j','consequence_type':'jet_fire'}]}})


def test_saved_time_not_created_time_and_selected_types_only():
    q=request()
    assert risk_result_label(q,{'finished_at':'2026-10-27T17:47:59+00:00'})=='高石009-H18-火球风险.2026-10-28-01:47'
    q['inputs']['base']['selected_scenario_ids'].append('j')
    assert '-喷射火+火球风险.' in risk_result_label(q,{'finished_at':'2026-10-28T01:47:00+08:00'})


def test_missing_time_is_not_fabricated():
    assert risk_result_label(request(),{'status':'succeeded'}).endswith('保存时间未记录')
    assert risk_result_label(request(),{'status':'running'}).endswith('尚未保存结果')
    assert risk_result_label(request(),{'finished_at':'bad'}).endswith('保存时间未记录')
