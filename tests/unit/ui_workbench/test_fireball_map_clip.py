import numpy as np
import pytest
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from matplotlib.contour import QuadContourSet
from leak_risk_desktop.jet_display import JetAlphaMesh
from leak_risk_desktop.m6_fireball import FireballPage


@pytest.fixture
def page():
    app=QApplication.instance() or QApplication([]);p=FireballPage(SimpleNamespace())
    p.context=SimpleNamespace(frame=SimpleNamespace(extent=(0,100,0,60),xmin=0,xmax=100,ymin=0,ymax=60,
                              pixel_width=200,pixel_height=120),wells=())
    p.raster=np.full((120,200,3),.2)
    x=np.linspace(-30,130,65);y=np.linspace(-50,110,65);xx,yy=np.meshgrid(x,y)
    p.field=dict(x_m=x,y_m=y,values_kw_m2=50*np.exp(-((xx-50)**2+(yy-30)**2)/3500),thresholds_kw_m2=[4,12.5,37.5])
    p.resize(1200,850);p.show();app.processEvents();p.draw(reset=True);p.canvas.draw()
    yield p,app
    p.close();p.deleteLater();app.processEvents()


def test_clips_cloud_contours_labels_without_changing_values_or_scale(page):
    p,app=page;original=p.field['values_kw_m2'].copy()
    for full in (False,True):
        if full:p.fit_map()
        p.canvas.draw()
        mesh=next(c for c in p.ax.collections if isinstance(c,JetAlphaMesh))
        line=next(c for c in p.ax.collections if isinstance(c,QuadContourSet))
        for artist in (mesh,line):
            path=artist.get_clip_path().get_fully_transformed_path()
            local=p.ax.transData.inverted().transform(path.vertices)
            assert np.min(local[:,0])>=-1e-8 and np.max(local[:,0])<=100+1e-8
            assert np.min(local[:,1])>=-1e-8 and np.max(local[:,1])<=60+1e-8
        points=np.array([[10,10],[40,10],[10,40]])
        # Same local coordinates must land on exactly the same display pixels.
        np.testing.assert_allclose(mesh.get_transform().transform(points),p.ax.images[0].get_transform().transform(points))
        for text in line.labelTexts:
            assert text.get_clip_on() and text.get_clip_path() is not None
        np.testing.assert_array_equal(p.field['values_kw_m2'],original)
    assert p.ax.get_xlim()[0]<=0 and p.ax.get_xlim()[1]>=100
    assert p.ax.get_ylim()[0]<=0 and p.ax.get_ylim()[1]>=60
    delta=p.ax.transData.transform([[0,0],[1,0],[0,1]])
    assert np.linalg.norm(delta[1]-delta[0])==pytest.approx(np.linalg.norm(delta[2]-delta[0]))


def test_off_map_pixels_are_unchanged_by_heat_layer_even_when_panned(page):
    p,app=page;p.labels.setChecked(False);p.contours.setChecked(False)
    p.ax.set_xlim(-30,130);p.ax.set_ylim(-50,110);p.canvas.draw()
    on=np.asarray(p.canvas.buffer_rgba()).copy();pixels=p.ax.transData.transform([[50,80],[50,-20],[-10,30],[110,30]])
    mesh=next(c for c in p.ax.collections if isinstance(c,JetAlphaMesh))
    mesh.set_visible(False);p.canvas.draw();off=np.asarray(p.canvas.buffer_rgba()).copy()
    for x,y in pixels:
        i,j=off.shape[0]-1-round(y),round(x)
        np.testing.assert_array_equal(on[i-1:i+2,j-1:j+2],off[i-1:i+2,j-1:j+2])


def test_empty_intersection_hides_cloud(page):
    p,app=page;p.field['x_m']=p.field['x_m']+1000;p.draw(reset=True);p.canvas.draw()
    mesh=next(c for c in p.ax.collections if isinstance(c,JetAlphaMesh))
    assert not mesh.get_visible()


def test_unknown_hole_is_not_filled_by_map_clip(page):
    p,app=page;xx,yy=np.meshgrid(p.field['x_m'],p.field['y_m'])
    p.field['values_kw_m2'][(abs(xx-50)<12)&(abs(yy-30)<12)]=np.nan
    p.labels.setChecked(False);p.contours.setChecked(False);p.draw(reset=True);p.canvas.draw()
    mesh=next(c for c in p.ax.collections if isinstance(c,JetAlphaMesh))
    from matplotlib.backends.backend_agg import RendererAgg
    width,height=p.canvas.get_width_height();layer=RendererAgg(width,height,p.fig.dpi)
    mesh.draw(layer);rgba=np.asarray(layer.buffer_rgba());x,y=p.ax.transData.transform((50,30))
    i,j=rgba.shape[0]-1-round(y),round(x)
    assert not rgba[i-1:i+2,j-1:j+2,3].any()
