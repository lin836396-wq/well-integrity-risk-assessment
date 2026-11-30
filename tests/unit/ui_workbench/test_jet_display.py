"""Display-only checks; no evaluator, task submission or generated result."""
from types import SimpleNamespace
import json
import numpy as np
import pytest
from contourpy import contour_generator
from matplotlib.colors import LogNorm, to_rgb
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from leak_risk_desktop.jet_display import colour_map, contour_envelope, display_colour_map
from leak_risk_desktop.m6_view_state import ViewPreferences


@pytest.mark.parametrize('name,low', [('red_blue','#1761d1'),('red_light','#ffe5e5')])
def test_colour_and_alpha_do_not_change_scale(name,low):
    cmap=colour_map(name)
    assert cmap(0.)[:3]==pytest.approx(to_rgb(low))
    assert cmap(1.)[:3]==pytest.approx(to_rgb('#e31a1c'))
    norm=LogNorm(1,5000)
    faded=display_colour_map(name,norm,4,.55)
    np.testing.assert_allclose(faded(np.linspace(0,1,256))[:,:3],cmap(np.linspace(0,1,256))[:,:3])
    assert 0 < faded(norm(4.))[3] < faded(1.)[3]
    assert faded(1.)[3]==pytest.approx(.55)
    assert (norm.vmin,norm.vmax)==(1,5000)
    assert display_colour_map(name,norm,4,0)(.5)[3]==0


def sample():
    # Geometric fixture only, not an engineering result or acceptance image.
    x=np.linspace(11,31,81);y=np.linspace(102,122,81)
    xx,yy=np.meshgrid(x,y)
    z=100-((xx-21)**2+(yy-112)**2)
    z[40,40]=np.nan
    return x,y,z


def test_envelope_uses_exact_raw_contour_and_unknown_hole():
    x,y,z=sample();before=z.copy();floor=49.
    envelope=contour_envelope(x,y,z,floor)
    lines=contour_generator(x=x,y=y,z=np.ma.masked_invalid(z),corner_mask=False).lines(floor)
    for points in lines:
        for point in points:
            assert np.min(np.linalg.norm(envelope.vertices-point,axis=1))<1e-10
    # Rasterize just the clip in data coordinates, checking actual alpha rather
    # than Path.contains_point (which does not respect compound-path holes).
    fig=Figure(figsize=(4,4),dpi=100);canvas=FigureCanvasAgg(fig);fig.patch.set_alpha(0)
    ax=fig.add_axes([0,0,1,1]);ax.set_axis_off()
    from leak_risk_desktop.jet_display import JetAlphaMesh
    xx,yy=np.meshgrid(x,y);norm=LogNorm(1,100)
    image=JetAlphaMesh(np.stack((xx,yy),axis=-1),array=np.ma.masked_invalid(z),
                      shading='gouraud',norm=norm,cmap=display_colour_map('red_blue',norm,floor,1.))
    ax.add_collection(image);ax.set_xlim(x[0],x[-1]);ax.set_ylim(y[0],y[-1])
    image.set_clip_path(envelope,ax.transData);canvas.draw()
    rgba=np.asarray(canvas.buffer_rgba())
    assert rgba[200,200,3]==0  # source singularity is still a hole
    assert rgba[5,5,3]==0      # exterior remains transparent
    assert rgba[200,260,3]==255
    np.testing.assert_equal(z,before)


def test_truncated_contour_stays_within_saved_domain():
    x,y,z=sample();x=x[30:51];z=z[:,30:51]
    envelope=contour_envelope(x,y,z,49.)
    assert envelope.vertices[:,0].min()==pytest.approx(x[0],abs=1e-12)
    assert envelope.vertices[:,0].max()==pytest.approx(x[-1],abs=1e-12)
    assert envelope.vertices[:,1].min()>=y[0] and envelope.vertices[:,1].max()<=y[-1]
    from leak_risk_desktop.jet_field import boundary_info
    assert boundary_info(z,(49.,))['status']=='possibly_truncated'


@pytest.mark.parametrize('data', [np.zeros((3,3)),np.full((3,3),np.nan),np.ones((3,3))])
def test_no_envelope_for_no_valid_above_threshold_data(data):
    assert contour_envelope(np.arange(3),np.arange(3),data,4) is None


def test_valid_plateau_at_threshold_is_not_hidden():
    assert contour_envelope(np.arange(3),np.arange(3),np.full((3,3),4.),4) is not None


def test_opacity_is_composited_once_without_triangle_seams():
    from leak_risk_desktop.jet_display import JetAlphaMesh
    x,y=np.meshgrid(np.arange(8.),np.arange(8.))
    values=np.full_like(x,100.)
    cmap=display_colour_map('red_blue',LogNorm(1,100),4,.55)
    fig=Figure(figsize=(3,3),dpi=100);fig.patch.set_alpha(0)
    canvas=FigureCanvasAgg(fig);ax=fig.add_axes([0,0,1,1]);ax.set_axis_off()
    ax.set_xlim(0,7);ax.set_ylim(0,7)
    mesh=JetAlphaMesh(np.stack((x,y),axis=-1),array=values,shading='gouraud',
                      cmap=cmap,norm=LogNorm(1,100))
    ax.add_collection(mesh);canvas.draw()
    alpha=np.asarray(canvas.buffer_rgba())[10:-10,10:-10,3]
    assert alpha.max()-alpha.min()<=1
    assert float(alpha.mean())==pytest.approx(255*.55,abs=1)
    assert mesh.cmap is cmap


def test_palette_preferences_roundtrip_and_project_guards(tmp_path):
    path=tmp_path/'工程.json';path.write_text('{}')
    doc=SimpleNamespace(workspace_id='project-a')
    session=SimpleNamespace(document=doc,saved=doc,path=path,readonly=False)
    prefs=ViewPreferences(session)
    prefs.tasks['region:1']='previous-dispersion-task'
    prefs.jet_palettes['region:1:task-a']='red_light'
    assert prefs.save()=='显示设置已保存。'
    again=ViewPreferences(session)
    assert again.jet_palettes==prefs.jet_palettes
    assert again.tasks==prefs.tasks  # saving a jet colour must retain M3 selection
    before=prefs.path.read_bytes()
    for readonly,dirty in ((True,False),(False,True)):
        session.readonly=readonly;session.saved=None if dirty else doc
        prefs.jet_palettes['region:1:task-a']='red_blue'
        assert '暂存' in prefs.save()
        assert prefs.path.read_bytes()==before
    session.readonly=False;session.saved=doc
    session.document=SimpleNamespace(workspace_id='project-b')
    assert ViewPreferences(session).jet_palettes=={}
    session.document=doc
    old=json.loads(before);old.pop('jet_palettes')
    prefs.path.write_text(json.dumps(old))
    assert ViewPreferences(session).jet_palettes=={}  # legacy default red-blue
