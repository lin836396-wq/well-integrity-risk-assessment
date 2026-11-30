"""V146: volume moments and unchanged frozen TNO physics under centre movement."""
from dataclasses import asdict,replace
import pytest
from services.vce_center import volume_center,validate_center
from services.optimized_vce_link import run_optimized_vce_link,reuse_cloud,ColumnQueries
from test_optimized_vce_link import h


def projection(xs,ys,cells,**extra):
    return dict(x_edges_m=xs,y_edges_m=ys,
        positive_cells=[dict(cell_i=i,cell_j=j,thickness_m=t) for i,j,t in cells],
        total_flammable_volume_m3=sum((xs[j+1]-xs[j])*(ys[i+1]-ys[i])*t for i,j,t in cells),**extra)


@pytest.mark.parametrize('p,expected',[
    (projection([-2,0,2],[-1,1],[(0,0,1),(0,1,1)]),(0,0)),
    (projection([10,12,14],[20,22],[(0,0,1),(0,1,1)]),(12,21)),
    (projection([0,2,6],[0,2],[(0,0,1),(0,1,3)]),(25/7,1)),
])
def test_true_volume_weights_not_area_or_outline(p,expected):
    c=volume_center(p)
    assert (c['x_m'],c['y_m'])==pytest.approx(expected)
    assert c['z_m']==0 and c['volume_m3']==p['total_flammable_volume_m3']


def test_disjoint_gap_truncation_no_snapping_and_zero():
    p=projection([0,1,2,3],[0,1],[(0,0,1),(0,2,1)],boundary_completeness_status='possibly_truncated')
    c=volume_center(p);assert c['x_m']==1.5 and not c['inside_projection'] and len(c['warnings'])==2
    with pytest.raises(ValueError,match='未检出'):volume_center(projection([0,1],[0,1],[]))
    p['total_flammable_volume_m3']+=1
    with pytest.raises(ValueError,match='Vs'):volume_center(p)


def test_cloud_only_and_reuse_never_run_integral_twice(monkeypatch):
    s=h.linked_snapshot();m3=h.run_dispersion(s);opts=h.options()
    original,p=run_optimized_vce_link(s,opts,module3_result=m3)
    import services.optimized_vce_link as implementation
    route=implementation.old.route_module4
    monkeypatch.setattr(implementation.old,'route_module4',lambda *a,**k:pytest.fail('preview must not call TNO'))
    preview,q=run_optimized_vce_link(s,opts,module3_result=m3,cloud_only=True)
    assert preview.summary==original.summary and preview.downstream_vce_result is None
    monkeypatch.setattr(implementation.old,'route_module4',route)
    monkeypatch.setattr(ColumnQueries,'column',lambda *a,**k:pytest.fail('centre-only must not reintegrate'))
    moved=replace(opts,explosion_source_x_m=opts.explosion_source_x_m+5)
    rebuilt=reuse_cloud(asdict(preview),s,moved)
    a,b=original.downstream_vce_result.payload,rebuilt.downstream_vce_result.payload
    assert rebuilt.summary.total_flammable_volume_m3==original.summary.total_flammable_volume_m3
    for key in ('minor_injury_radius_m','severe_injury_radius_m','fatality_radius_m','sachs_length_scale_m'):
        assert getattr(a,key)==getattr(b,key)
    assert b.source_x_m==a.source_x_m+5
    assert rebuilt.cell_details==original.cell_details


def test_ground_height_and_metadata_checked():
    validate_center(None,12.,34.,0.)
    with pytest.raises(ValueError,match='高度'):validate_center(None,12.,34.,2.)
    with pytest.raises(ValueError,match='快照'):validate_center(dict(version=1,mode='manual',xyz_m=[1,2,0]),3,2,0)
