"""V54 uses saved outputs only; expectations never run upstream physics."""
from pathlib import Path
import json,math,csv
import pytest
from modules.module6_visualization import DisplayView,export_view,adapt_m4_publication
from modules.module6_visualization.contracts import Sample
from modules.module6_visualization.display_analysis import boundary_checks,focus_bounds,display_diagnostics,radial_samples,CAPABILITY_LABELS
from modules.module6_visualization.presentation import plane_grid
ROOT=Path(__file__).resolve().parents[4]
SAVED=ROOT/'04_计算与测试结果/53_模块6结果展示第一阶段_V0.1/展示样例_最终'
def load(name):return DisplayView.from_json_file(SAVED/name/'view.json')
def publication(kind):return ROOT/f'04_计算与测试结果/46_D09空间效应发布与真实联调_V0.1/samples/{kind}/publication_m4_effect_field_v1.0.json'

def test_d31_original_boundary_truncation():
    v=load('D31_稳态H2S');before=v.model_dump_json();rows=boundary_checks(v)
    assert rows[0]['status']=='possibly_truncated' and rows[0]['hit_ids']
    assert display_diagnostics(v)['result_state']=='possibly_truncated'
    assert '等值线可能延伸至计算域外' in display_diagnostics(v)['notes']
    assert before==v.model_dump_json()

def test_boundary_each_threshold_inclusive_unknown_and_clear():
    v=load('D31_稳态H2S');t=v.thresholds[0].model_copy(update={'value':2.})
    p=tuple(Sample(point_id=f'{x}-{y}',x_m=float(x),y_m=float(y),z_m=v.height_m,value=2. if (x,y)==(0,1) else 0.,status='test') for y in range(3) for x in range(3))
    v=v.model_copy(update={'samples':p,'thresholds':(t,t.model_copy(update={'threshold_id':'above','value':3.}))})
    a,b=boundary_checks(v)
    assert a['hit_ids']==['0-1'] and a['status']=='possibly_truncated'
    assert b['status']=='sampled_boundaries_clear' and b['boundary_point_count']==8
    q=tuple(x.model_copy(update={'value':None}) if x.point_id=='0-1' else x for x in p)
    assert boundary_checks(v.model_copy(update={'samples':q}))[0]['status']=='boundary_unknown'
    assert boundary_checks(v.model_copy(update={'samples':p[:-1]}))[0]['status']=='boundary_unverified'

def test_dynamic_focus_keeps_all_positive_original_values():
    v=load('D31_动态H2S_z0');old=v.model_dump_json();bounds=focus_bounds(v);grid=plane_grid(v)
    assert bounds is not None and (bounds[1]-bounds[0])<(grid[0][-1]-grid[0][0])
    assert all(bounds[0]<=p.x_m<=bounds[1] and bounds[2]<=p.y_m<=bounds[3] for p in v.samples if p.value is not None and p.value>0)
    assert v.model_dump_json()==old and sum(p.value is None for p in v.samples)==3

def test_d32_exact_saved_first_hit_and_receptor():
    v=load('D32_受体时间曲线');d=display_diagnostics(v)
    assert v.receptor_id=='R-ACTIVE' and v.receptor_xyz_m==(30.,25.,0.)
    assert d['arrivals'][0]['first_sampled_hit_s']==20.
    assert d['arrivals'][0]['previous_sample_s']==10.
    assert '首次采样命中 20 s；前一采样时刻 10 s' in d['notes']
    assert d['arrivals'][0]['method']=='no_temporal_interpolation'

@pytest.mark.parametrize('kind,word',[('jet_fire','泄漏点'),('fireball','地面投影'),('vce','爆炸源中心')])
def test_d4_separate_origin_units_and_effects(kind,word):
    raw=json.loads(publication(kind).read_text(encoding='utf-8'));v=adapt_m4_publication(raw)
    source=json.loads(raw['input_snapshot_json']);x,y,z=(source['source_'+s+'_m'] for s in 'xyz')
    assert v.m4_distance_reference.source_xyz_m==(x,y,z)
    assert all(word in r.meaning for r in v.table)
    if kind!='jet_fire':assert all('喷射火' not in r.meaning for r in v.table)
    rows=radial_samples(v)
    assert len(rows)==2
    for row,p in zip(rows,v.samples):
        assert row['distance_m']==math.sqrt((p.x_m-x)**2+(p.y_m-y)**2)
        assert row['effect_value']==p.value
    assert v.unit==('Pa' if kind=='vce' else 'W/m²')

def test_d4_missing_geometry_fail_closed():
    v=adapt_m4_publication(publication('fireball')).model_copy(update={'m4_distance_reference':None})
    with pytest.raises(ValueError,match='distance_reference_missing'):radial_samples(v)

def test_sparse_risk_original_nodes_not_formal():
    v=load('D5I_个人风险');d=display_diagnostics(v)
    assert len(v.samples)==9 and d['nonzero_sample_count']==1
    assert any('3×3稀疏采样' in n for n in d['notes'])
    assert any('填色/等值线为显示插值' in n for n in d['notes'])
    assert any('不是正式个人风险空间分布' in n for n in d['notes'])
    bad=v.model_copy(update={'samples':(v.samples[0].model_copy(update={'value':None}),*v.samples[1:])})
    assert math.isnan(plane_grid(bad)[2][0,0])

def test_two_point_risk_is_labelled_discrete_not_interpolated():
    v=load('D5I_个人风险')
    y=v.samples[0].y_m
    points=tuple(p for p in v.samples if p.y_m==y)[:2]
    assert len(points)==2
    d=display_diagnostics(v.model_copy(update={'samples':points}))
    assert any('离散点结果；共2个评价点' in note for note in d['notes'])
    assert any('不足以形成二维个人风险分布' in note for note in d['notes'])
    assert not any('显示插值' in note for note in d['notes'])

def test_fn_positive_filter_is_not_source_deletion():
    v=load('D5S_FN筛查');old=v.model_dump_json();d=display_diagnostics(v)
    assert len(v.fn_points)==1000 and d['fn_zero_count']==999
    assert len(d['positive_fn_points'])==1 and all(n>0 and f>0 for n,f in d['positive_fn_points'])
    assert '当前结果不足以形成连续F–N曲线' in d['notes']
    assert v.trace.quality_status=='SCREENING_ONLY' and old==v.model_dump_json()

def test_fn_all_zero_not_log_zero():
    v=load('D5S_FN筛查').model_copy(update={'fn_points':((1.,0.),(2.,0.)),'fn_controls':()})
    d=display_diagnostics(v);assert d['positive_fn_points']==() and d['fn_zero_count']==2

@pytest.mark.parametrize('status,label',[('available','可展示'),('partial','受限展示'),('unavailable','暂不可展示')])
def test_chinese_capability_labels(status,label):
    assert CAPABILITY_LABELS[status]==label

@pytest.mark.parametrize('name',['D31_稳态H2S','D31_动态H2S_z0','D32_受体时间曲线','D34_可燃云切片','D5I_个人风险','D5S_FN筛查'])
def test_revised_export_preserves_source_and_diagnostics(name,tmp_path):
    from PIL import Image
    v=load(name);folder=export_view(v,tmp_path/name)
    assert DisplayView.from_json_file(folder/'view.json')==v
    assert (folder/'details.html').is_file()
    d=json.loads((folder/'display_diagnostics.json').read_text(encoding='utf-8'))
    with Image.open(folder/'display.png') as image:
        assert json.loads(image.info['DisplayDiagnostics'])==d
        assert DisplayView.model_validate_json(image.info['Description'])==v
    if name=='D5S_FN筛查':
        rows=list(csv.DictReader((folder/'fn.csv').open(encoding='utf-8-sig')))
        assert len(rows)==1000 and sum(float(r['cumulative_frequency_a_inv'])==0 for r in rows)==999
    if name=='D31_稳态H2S':assert d['result_state']=='possibly_truncated'

def test_high_resolution_preview_and_export_are_source_renders(tmp_path):
    from PIL import Image
    from modules.module6_visualization import render_view
    v=load('D5I_个人风险')
    preview=render_view(v,tmp_path/'preview.png',pixel_scale=2,presentation='screen')
    with Image.open(preview) as image:
        assert image.size==(2480,1520)
        assert DisplayView.model_validate_json(image.info['Description'])==v
    folder=export_view(v,tmp_path/'export',render_scale=2)
    with Image.open(folder/'display.png') as image:
        assert image.width==2480 and image.height>=1680

def test_flammable_discrete_legend():
    v=load('D34_可燃云切片');d=display_diagnostics(v)
    assert '0：未进入可燃范围；1：进入可燃范围；灰色：未知' in d['notes']
    assert all(p.value in (0.,1.,None) for p in v.samples)
