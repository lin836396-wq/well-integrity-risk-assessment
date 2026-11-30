import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from types import SimpleNamespace
from leak_risk_desktop.m6_fireball import FireballPage
from leak_risk_desktop.m6_jet_fire import JetFirePage


@pytest.mark.parametrize('page_type',[FireballPage,JetFirePage])
def test_full_map_encloses_field_and_survives_reentry(page_type):
    app=QApplication.instance() or QApplication([])
    p=page_type(SimpleNamespace())
    p.context=SimpleNamespace(frame=SimpleNamespace(extent=(0,1390,0,686),xmin=0,xmax=1390,ymin=0,ymax=686,
                              pixel_width=1390,pixel_height=686),wells=())
    p.raster=np.zeros((68,139,3));x=np.linspace(190,1210,31);y=np.linspace(-140,880,31)
    xx,yy=np.meshgrid(x,y);values=50*np.exp(-((xx-700)**2+(yy-370)**2)/160000)
    p.field=dict(x_m=x,y_m=y,values_kw_m2=values,thresholds_kw_m2=[4,12.5,37.5]);original=values.copy()
    p.resize(1200,850);p.show();app.processEvents();p.draw(reset=True);p.canvas.draw()
    p.fit_map();p.canvas.draw();limits=(p.ax.get_xlim(),p.ax.get_ylim())
    if p.clip_to_basemap:
        assert limits==((0,1390),(0,686))
    else:
        assert limits[0][0]<0 and limits[0][1]>1390 and limits[1][0]<-140 and limits[1][1]>880
    p.hide();app.processEvents();p.show();app.processEvents();p.canvas.draw()
    assert (p.ax.get_xlim(),p.ax.get_ylim())==limits
    p.opacity.setValue(60);app.processEvents();assert (p.ax.get_xlim(),p.ax.get_ylim())==limits
    np.testing.assert_array_equal(values,original)
    # Hidden selection changes still reset the viewport when next shown.
    p.hide();p.draw(reset=True);p.show();app.processEvents();p.canvas.draw()
    assert p.ax.get_xlim()==pytest.approx((190,1210))
    assert p.ax.get_ylim()==pytest.approx((-140,880))
    p.close();p.deleteLater()
