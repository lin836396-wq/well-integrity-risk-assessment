"""Bounded GIS framework checks; reuse saved artifacts and forbid computation."""
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import os
import gc

import pytest
import numpy as np
from PySide6.QtCore import Qt, QEvent
from PySide6.QtTest import QTest
from shiboken6 import isValid
from PySide6.QtWidgets import QApplication, QScrollArea
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.trial_service import TrialRuns
from leak_risk_desktop.m6_gis_data import M1SpatialReader, source_point
from leak_risk_desktop.m6_spatial import require_same_local_frame
from leak_risk_desktop.m6_view_state import ViewPreferences
from leak_risk_desktop.m6_map_canvas import (
    _contour_label,
    display_contour_levels,
    fixed_contour_specs,
)

ROOT = Path(__file__).resolve().parents[4]
PROJECT = ROOT/'04_计算与测试结果/89_整套内测联动_V0.1/手动内测项目_20261001_121704/内测项目.json'

def hashes(folder):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob('*') if p.is_file()}

@pytest.fixture(scope='session')
def app():
    return QApplication.instance() or QApplication([])


def dispose_test_window(w, app, previous_roots):
    """Dispose only top-level Qt objects created by this test's window.

    Some hidden legacy controls are unparented, so deleting the main window
    alone leaves their signal callbacks holding the Python page/figure graph.
    Keep pre-existing QApplication objects and all live production caches.
    """
    app.processEvents()
    owned = set(app.topLevelWidgets()) - previous_roots
    w.confirm_unsaved = lambda: 'discard'; w.close()
    for widget in owned:
        if isValid(widget): widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(w)
    assert all(not isValid(widget) for widget in owned)

@pytest.fixture(autouse=True)
def no_compute(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('GIS checks must not submit or execute a calculation')
    for name in ('submit', 'submit_scenario', 'execute', '_compute'):
        monkeypatch.setattr(TrialRuns, name, forbidden)

@pytest.fixture
def window(app, tmp_path):
    before = hashes(PROJECT.parent)
    previous_roots = set(app.topLevelWidgets())
    w = TrialMainWindow(); w.resize(1600, 1000); w.open_project(PROJECT); w.navigate(6)
    page = w.results_framework.overview
    assert page.context is not None
    # The real display sidecar may remember any region chosen by a user. Locate
    # the bounded software-test region without rewriting that preference.
    for index in range(page.regions.count()):
        page.regions.setCurrentIndex(index)
        if page.context and page.context.frame.extent == (0., 1000., 0., 500.):
            break
    assert page.context and page.context.frame.extent == (0., 1000., 0., 500.)
    # UI persistence checks may write only to isolated test output, never V89.
    page.preferences.path = tmp_path/'display.m6-view.json'
    # Complete constructor singleShot/draw callbacks while widgets are alive.
    app.processEvents()
    yield w
    dispose_test_window(w, app, previous_roots)
    del page, w
    gc.collect()
    assert hashes(PROJECT.parent) == before

def capture(window, name, app):
    folder = os.environ.get('M6_CAPTURE_DIR')
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        window.show(); app.processEvents()
        assert window.grab().save(str(Path(folder)/name))


def assert_original_raster_and_current_clouds(page):
    """V97 overlays and V104 smooth scalar fields may also be AxesImages.

    Verify identities, original raster pixels/extent and native result scales,
    not the obsolete assumption that every image must be a satellite raster.
    """
    clouds = tuple(page.result_artists.values())
    rasters = [image for image in page.ax.images
               if not any(image is cloud for cloud in clouds)]
    settings = page.values()
    base = settings['base_map']
    assert len(rasters) == int(base['visible'] and base['transparency'] < 100)
    if rasters:
        raster = rasters[0]
        np.testing.assert_array_equal(np.asarray(raster.get_array()), page.raster)
        assert tuple(raster.get_extent()) == page.context.frame.raster_extent
        assert raster.get_alpha() == pytest.approx((100-base['transparency'])/100)
        assert raster.get_zorder() == 0
    expected = set()
    if page.static_result:
        for key, layer in page.static_result.layers.items():
            if (settings[key]['visible'] and settings[key]['transparency'] < 100
                    and np.any(np.isfinite(layer.values) & (layer.values > 0))):
                expected.add(key)
    assert set(page.result_artists) == expected
    for key, artist in page.result_artists.items():
        assert any(artist is a for a in (*page.ax.images, *page.ax.collections))
        assert artist.get_zorder() == 1
        assert artist.norm.vmin == 0
        from leak_risk_desktop.gas_contours import cloud_data
        assert artist.norm.vmax == float(np.nanmax(cloud_data(page.static_result.layers[key])[0]))

def test_overview_reads_m1_and_auto_selects_latest_matching_result(window, app):
    page = window.results_framework.overview
    assert window.trial_results.current_task is None
    assert page.context.wells and page.context.populations
    assert page.context.frame.extent == (0., 1000., 0., 500.)
    assert page.layer_controls['base_map'].isEnabled()
    assert page.layer_controls['wells'].isEnabled()
    assert page.layer_controls['population'].isEnabled()
    assert not page.layer_controls['population'].isChecked()
    assert_original_raster_and_current_clouds(page)
    assert '已加载' in page.load_status.text()
    for key in ('h2s', 'gas', 'contours', 'contour_labels'):
        assert page.layer_controls[key].isEnabled() == (key != 'contour_labels' or page.layer_controls['contours'].isChecked())
        assert page.layer_status[key].text() == '可显示'
    for key in ('dynamic', 'thermal', 'overpressure', 'risk'):
        assert not page.layer_controls[key].isEnabled()
        assert page.layer_status[key].text() == '暂无结果'
    assert page.sources.count() >= 2
    assert page.sources.currentIndex() > 0
    assert page.static_result is not None
    assert page.source == (500., 250.)
    assert page.layer_controls['source'].isEnabled()
    window.show();app.processEvents()
    assert page.main_splitter.sizes()[0] > page.main_splitter.sizes()[1] * 2
    assert page.summary.text().count('\n') == 0
    assert '范围：1000×500 m' in page.summary.text()
    assert page.opacity_controls.isHidden()
    assert page.layer_controls['population'].parentWidget().title() == '目标对象'
    assert page.layer_controls['targets'].parentWidget().title() == '目标对象'
    assert page.layer_controls['h2s'].text() == 'H₂S浓度云图'
    assert page.layer_controls['thermal'].text() == '热辐射'
    assert page.layer_controls['overpressure'].text() == '超压'
    capture(window, '01_综合态势_已有软件测试资料.png', app)

@pytest.mark.parametrize('new_colors', [False, True])
def test_visibility_transparency_and_per_region_state(window, tmp_path, app, monkeypatch, new_colors):
    from common import feature_flags
    # V199 classification uses region_type regardless of the unrelated V190
    # object-category colour flag. Keep both cases to guard that independence.
    monkeypatch.setattr(feature_flags, 'NEW_OBJECT_COLORS', new_colors)
    page = window.results_framework.overview
    page.layer_controls['base_map'].setChecked(False)
    assert_original_raster_and_current_clouds(page)
    # Hiding the raster must not hide an independently enabled concentration.
    assert page.result_artists
    page.layer_controls['base_map'].setChecked(True)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('base_map'))
    assert not page.opacity_controls.isHidden()
    page.opacity.setValue(35)
    assert page.ax.images[0].get_alpha() == pytest.approx(.65)
    page.layer_controls['population'].setChecked(True)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('population'))
    page.opacity.setValue(55)
    # V199 requested 30% base fill; saved transparency remains 55%, so the
    # displayed fill is .30 * .45 and the same-type outline remains .45.
    fill_opacity = .3*.45
    assert any(patch.get_facecolor()[3]==pytest.approx(fill_opacity) and patch.get_edgecolor()[3]==pytest.approx(.45) for patch in page.ax.patches)
    capture(window, '11_人口区域透明度55.png', app)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('targets'))
    page.opacity.setValue(70)
    assert page.opacity_label.text() == '70%'
    capture(window, '12_敏感目标透明度70_无资料.png', app)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('h2s'))
    assert not page.opacity_controls.isHidden()
    page.opacity.setValue(60)
    assert page.layer_controls['h2s'].isEnabled()
    saved = json.loads((tmp_path/'display.m6-view.json').read_text(encoding='utf-8'))
    assert saved['regions'][page.region_key]['base_map']['transparency'] == 35
    assert saved['regions'][page.region_key]['population']['transparency'] == 55
    assert saved['regions'][page.region_key]['targets']['transparency'] == 70
    assert saved['regions'][page.region_key]['h2s']['transparency'] == 60
    original = page.region_key
    other = next(index for index in range(page.regions.count())
                 if f'{page.regions.itemData(index).record_id}:{page.regions.itemData(index).version}' != original)
    page.regions.setCurrentIndex(other)
    assert page.region_key != original
    assert page.values()['h2s']['transparency'] == 40
    original_index = next(index for index in range(page.regions.count())
                          if f'{page.regions.itemData(index).record_id}:{page.regions.itemData(index).version}' == original)
    page.regions.setCurrentIndex(original_index)
    assert page.values()['h2s']['transparency'] == 60
    # Load the test-only sidecar through its real reader, without changing V89.
    from types import SimpleNamespace
    reopened = ViewPreferences(SimpleNamespace(path=tmp_path/'display.json', document=window.session.document))
    assert reopened.layers(original)['population']['transparency'] == 55
    assert reopened.layers(original)['h2s']['transparency'] == 60
    from leak_risk_desktop.visual_theme import apply_application_theme, current_theme
    original_theme = current_theme()
    try:
        for theme in ('light', 'dark'):
            apply_application_theme(theme)
            page.redraw()
            counts=(len(page.ax.patches),len(page.ax.collections),len(page.ax.images))
            for _ in range(3):
                page.redraw()
                assert (len(page.ax.patches),len(page.ax.collections),len(page.ax.images))==counts
                assert any(p.get_facecolor()[3]==pytest.approx(fill_opacity) and p.get_edgecolor()[3]==pytest.approx(.45) for p in page.ax.patches)
            window.navigate(5);window.navigate(6);app.processEvents()
            assert page.values()['population']=={'visible':True,'transparency':55}
            assert_original_raster_and_current_clouds(page)
    finally:
        apply_application_theme(original_theme)

def test_wheel_zoom_middle_pan_and_left_query(window):
    page=window.results_framework.overview
    x0,y0=page.ax.get_xlim(),page.ax.get_ylim()
    page.zoom_map(SimpleNamespace(inaxes=page.ax,xdata=500.,ydata=250.,step=1))
    x1,y1=page.ax.get_xlim(),page.ax.get_ylim()
    assert x1[1]-x1[0] < x0[1]-x0[0]
    assert y1[1]-y1[0] < y0[1]-y0[0]
    page.map_press(SimpleNamespace(inaxes=page.ax,xdata=500.,ydata=250.,button=2))
    page.map_move(SimpleNamespace(inaxes=page.ax,xdata=520.,ydata=260.))
    page.map_release(SimpleNamespace())
    assert page.ax.get_xlim()[0] == pytest.approx(x1[0]-20.)
    assert page.ax.get_ylim()[0] == pytest.approx(y1[0]-10.)
    well=page.context.wells[0]
    page.map_press(SimpleNamespace(inaxes=page.ax,xdata=well.x_m,ydata=well.y_m,button=1))
    assert well.well_name in page.cursor.text()
    kept=(page.ax.get_xlim(),page.ax.get_ylim())
    page.layer_controls['boundary'].setChecked(False)
    assert page.ax.get_xlim()==pytest.approx(kept[0]) and page.ax.get_ylim()==pytest.approx(kept[1])

def test_map_dominates_after_window_resize(window, app):
    page=window.results_framework.overview
    window.show();window.resize(1280,720);app.processEvents()
    small_canvas=(page.canvas.width(),page.canvas.height());small_sizes=page.main_splitter.sizes()
    assert small_sizes[0]/sum(small_sizes) >= .70
    assert small_canvas[0] > page.main_splitter.widget(1).width()*2
    capture(window,'09_窗口1280x720.png',app)
    window.resize(1800,1100);app.processEvents()
    large_canvas=(page.canvas.width(),page.canvas.height());large_sizes=page.main_splitter.sizes()
    assert large_sizes[0]/sum(large_sizes) >= .70
    assert large_canvas[0] > small_canvas[0] and large_canvas[1] > small_canvas[1]
    capture(window,'10_窗口1800x1100.png',app)


def test_m1_and_m6_keep_original_raster_ratio_and_opaque_pixels(window, app):
    page=window.results_framework.overview
    mismatch=None
    for index in range(page.regions.count()):
        page.regions.setCurrentIndex(index)
        frame=page.context.frame
        if frame.pixel_width/frame.pixel_height != pytest.approx((frame.xmax-frame.xmin)/(frame.ymax-frame.ymin)):
            mismatch=index
            break
    assert mismatch is not None
    frame=page.context.frame; selected_ref=page.regions.currentData()
    assert frame.pixel_width/frame.pixel_height == pytest.approx(1856/839)
    assert (frame.xmax-frame.xmin)/(frame.ymax-frame.ymin) == pytest.approx(2440/1250)
    assert page.values()['base_map']['transparency'] == 0
    image=page.ax.images[0]
    assert image.get_alpha() == 1.0
    assert tuple(image.get_array().shape[:2]) == (frame.pixel_height,frame.pixel_width)
    assert tuple(image.get_extent()) == frame.raster_extent
    window.show();window.resize(1600,1000);app.processEvents()
    bbox=page.ax.get_window_extent()
    # Stable axes with equal geographic metre scale, not fixed raster aspect.
    from leak_risk_desktop.map_layout import MAP_RECT
    assert page.ax.get_position().bounds == pytest.approx(MAP_RECT)
    points=page.ax.transData.transform([[0,0],[frame.pixel_width/(frame.xmax-frame.xmin),0],[0,frame.pixel_height/(frame.ymax-frame.ymin)]])
    assert np.linalg.norm(points[1]-points[0])==pytest.approx(np.linalg.norm(points[2]-points[0]))
    capture(window,'14_模块6原比例卫星底图.png',app)

    window.navigate(1);m1=window.m1_data
    row=next(i for i in range(m1.region_list.count())
             if m1.region_list.item(i).data(Qt.ItemDataRole.UserRole)==selected_ref)
    m1.region_list.setCurrentRow(row);app.processEvents()
    pixmap=m1.region_map._pixmap.pixmap()
    assert (pixmap.width(),pixmap.height())==(frame.pixel_width,frame.pixel_height)
    assert m1.region_map.sceneRect().width()/m1.region_map.sceneRect().height()==pytest.approx(frame.pixel_width/frame.pixel_height)
    capture(window,'13_模块1原始卫星底图.png',app)
    window.navigate(6);page.regions.setCurrentIndex(mismatch);app.processEvents()

def test_dynamic_slot_keeps_state_without_rendering(window, tmp_path, app):
    page = window.results_framework.overview
    assert page.layer_controls['dynamic'].text() == '动态高斯扩散'
    assert not page.layer_controls['dynamic'].isChecked()
    assert page.result_provider is not None
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('dynamic'))
    assert not page.opacity_controls.isHidden()
    page.opacity.setValue(65)
    saved = json.loads((tmp_path/'display.m6-view.json').read_text(encoding='utf-8'))
    assert saved['regions'][page.region_key]['dynamic'] == dict(visible=False, transparency=65)
    assert not page.layer_controls['dynamic'].isEnabled()
    assert page.layer_status['dynamic'].text() == '暂无结果'
    assert_original_raster_and_current_clouds(page)
    window.show(); app.processEvents()
    page.findChildren(QScrollArea)[0].ensureWidgetVisible(page.layer_controls['dynamic'])
    capture(window, '07_动态扩散占位与透明度.png', app)

def test_verified_wind_switch_and_clear(window, app):
    page = window.results_framework.overview
    assert page.wind == (0., -2.5, 2.5) and page.layer_controls['wind'].isEnabled()
    page.sources.setCurrentIndex(0)
    assert page.wind is None and not page.layer_controls['wind'].isEnabled()
    page.sources.setCurrentIndex(1)
    assert page.wind == (0., -2.5, 2.5)
    page.layer_controls['wind'].setChecked(True)
    assert any(t.get_text().startswith('风吹向') for t in page.ax.texts)
    capture(window, '08_已有输入风向.png', app)
    page.layer_controls['wind'].setChecked(False)
    assert not any(t.get_text().startswith('风吹向') for t in page.ax.texts)
    page.sources.setCurrentIndex(0)
    assert page.wind is None and not page.layer_controls['wind'].isEnabled()

def test_legacy_preferences_keep_contours_and_default_new_layers(tmp_path):
    path = tmp_path/'legacy.json'; path.write_text('{}', encoding='utf-8')
    doc = SimpleNamespace(workspace_id='legacy')
    session = SimpleNamespace(path=path, document=doc, saved=doc)
    state = ViewPreferences(session)
    values = state.layers('region:1')
    values['contours'] = dict(visible=True, transparency=43)
    del values['dynamic']; del values['wind']
    assert state.save() == '显示设置已保存。'
    loaded = ViewPreferences(session)
    assert loaded.layers('region:1')['contours'] == dict(visible=True, transparency=43)
    assert loaded.layers('region:1')['dynamic'] == dict(visible=False, transparency=0)
    assert loaded.layers('region:1')['wind'] == dict(visible=False, transparency=0)
    assert loaded.layers('region:2')['h2s'] == dict(visible=False, transparency=40)
    assert loaded.layers('region:2')['gas'] == dict(visible=False, transparency=40)


def test_static_m3_h2s_gas_contours_and_coordinate_alignment(window, app):
    page = window.results_framework.overview
    assert page.static_result is not None
    page.sources.setCurrentIndex(1)
    result = page.static_result
    assert result is not None
    assert result.source_xy_m == (500., 250.)
    assert set(result.layers) == {'h2s', 'gas'}
    assert require_same_local_frame(result.crs_definition, page.context.crs) is None

    h2s = result.layers['h2s']; gas = result.layers['gas']
    assert h2s.unit == 'mg/m³' and gas.unit == 'kg/m³'
    assert h2s.values.shape == gas.values.shape == (21, 41)
    assert not h2s.values.flags.writeable and not gas.values.flags.writeable
    assert (h2s.x_m.min(), h2s.x_m.max(), h2s.y_m.min(), h2s.y_m.max()) == (0., 1000., 0., 500.)
    assert h2s.values.max() == pytest.approx(8265.85971805702)
    assert gas.values.max() == pytest.approx(.04328377265319295)
    peak = np.unravel_index(np.argmax(h2s.values), h2s.values.shape)
    assert (h2s.x_m[peak], h2s.y_m[peak]) == (500., 225.)
    assert page.context.frame.local_to_display(*result.source_xy_m) == (500., 250.)
    assert all(page.layer_controls[key].isEnabled() for key in ('h2s', 'gas', 'contours'))
    assert not page.layer_controls['dynamic'].isEnabled()

    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('h2s'))
    initial_h2s_transparency = page.values()['h2s']['transparency']
    assert page.opacity.value() == initial_h2s_transparency
    page.layer_controls['gas'].setChecked(False)
    page.layer_controls['h2s'].setChecked(True)
    assert set(page.result_artists) == {'h2s'}
    assert page.result_opacity['h2s'] == pytest.approx((100-initial_h2s_transparency)/100)
    assert page.result_artists['h2s'].get_cmap()(1.)[3] == pytest.approx((100-initial_h2s_transparency)/100)
    assert 'H$_2$S浓度云图（mg/m³）' in [axis.get_ylabel() for axis in page.fig.axes]
    capture(window, '16_H2S浓度云图.png', app)

    page.opacity.setValue(55)
    assert page.result_opacity['h2s'] == pytest.approx(.45)
    assert page.result_artists['h2s'].get_cmap()(1.)[3] == pytest.approx(.45)
    page.layer_controls['contours'].setChecked(True)
    assert set(page.result_contours) == {'h2s'}
    capture(window, '18_H2S浓度等值线.png', app)

    page.layer_controls['contours'].setChecked(False)
    page.layer_controls['h2s'].setChecked(False)
    page.layer_controls['gas'].setChecked(True)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('gas'))
    initial_gas_transparency = page.values()['gas']['transparency']
    assert set(page.result_artists) == {'gas'}
    assert not page.result_contours
    assert page.result_opacity['gas'] == pytest.approx((100-initial_gas_transparency)/100)
    assert page.result_artists['gas'].get_cmap()(1.)[3] == pytest.approx((100-initial_gas_transparency)/100)
    assert '天然气浓度云图（kg/m³）' in [axis.get_ylabel() for axis in page.fig.axes]
    cloud_before=np.ma.filled(page.result_artists['gas'].get_array(),np.nan).copy()
    scale_before=(page.result_artists['gas'].norm.vmin,page.result_artists['gas'].norm.vmax)
    capture(window, '17_天然气浓度云图.png', app)
    page.layer_controls['contours'].setChecked(True)
    assert set(page.result_contours) == {'gas'}
    from leak_risk_desktop.gas_contours import gas_levels
    shown=page.result_contour_fields['gas'][2]*gas.volume_percent_factor
    expected=gas_levels(shown,page.contour_count_for('gas')).tolist()
    if shown.min()<gas.lfl_vol_percent<shown.max():expected.append(gas.lfl_vol_percent)
    assert page.result_contours['gas'].levels == pytest.approx(sorted(set(expected)))
    # Contour and label controls may rebuild line/text artists only.  They must
    # not alter the native-unit cloud data, norm or colourbar range.
    page.layer_controls['contour_labels'].setChecked(False)
    np.testing.assert_equal(np.ma.filled(page.result_artists['gas'].get_array(),np.nan),cloud_before)
    assert (page.result_artists['gas'].norm.vmin,page.result_artists['gas'].norm.vmax)==scale_before
    page.layer_controls['contour_labels'].setChecked(True)
    page.layer_controls['contours'].setChecked(False)
    np.testing.assert_equal(np.ma.filled(page.result_artists['gas'].get_array(),np.nan),cloud_before)
    assert (page.result_artists['gas'].norm.vmin,page.result_artists['gas'].norm.vmax)==scale_before
    page.sources.setCurrentIndex(0)
    assert page.static_result is None
    assert all(not page.layer_controls[key].isEnabled() for key in ('h2s', 'gas', 'contours'))
    assert not page.result_artists and not page.result_contours


def test_contour_level_count_fixed_thresholds_and_uniform_values():
    values = np.arange(1., 101.).reshape(10, 10)
    levels = display_contour_levels(values, 5, (20., 70.))
    assert 20. in levels and 70. in levels
    assert len(levels) == 7  # five auxiliary levels plus two fixed thresholds
    assert len(display_contour_levels(values, 3)) == 3
    assert len(display_contour_levels(values, 12)) == 12
    assert not len(display_contour_levels(np.full((3, 3), 4.), 5))
    assert not len(display_contour_levels(np.array([[np.nan, 0.], [0., np.nan]]), 5))


def test_contour_threshold_names_and_unit_labels_preserve_level_values():
    specs = fixed_contour_specs((('重伤', 12.5), {'name': '死亡', 'value': 49.0}))
    assert specs == ((12.5, '重伤'), (49.0, '死亡'))
    levels = display_contour_levels(np.arange(1., 101.).reshape(10, 10), 3, specs)
    assert 12.5 in levels and 49.0 in levels
    assert _contour_label(12.5, 'kPa', False, '重伤') == '重伤 12.5 kPa'
    # Formatting is display-only: the exact float level remains in ``levels``.
    assert levels[np.where(levels == 12.5)[0][0]] == 12.5
    assert _contour_label(2.0e-6, '次/年', True) == '2.00e-06 次/年'


def test_contour_count_controls_are_per_layer_bounded_and_debounced(window, app, monkeypatch):
    page = window.results_framework.overview
    assert page._layer_scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    page.sources.setCurrentIndex(1)
    page.layer_controls['h2s'].setChecked(True)
    page.layer_controls['gas'].setChecked(False)
    page.layer_controls['contours'].setChecked(True)
    page.layer_controls['contour_labels'].setChecked(True)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('h2s'))
    assert page.contour_count_value.text() == '5'
    assert page.contour_minus.isEnabled() and page.contour_plus.isEnabled()

    redraws = []
    monkeypatch.setattr(page, 'redraw', lambda *args, **kwargs: redraws.append(1))
    for _ in range(3):
        page.contour_plus.click()
    assert page.contour_count_value.text() == '8'
    QTest.qWait(130); app.processEvents()
    assert len(redraws) == 1
    assert page.preferences.contour_count(page.palette_key, 'h2s') == 8

    for _ in range(8):
        page.contour_minus.click()
    QTest.qWait(130); app.processEvents()
    assert page.contour_count_value.text() == '3'
    assert not page.contour_minus.isEnabled() and page.contour_plus.isEnabled()
    assert len(redraws) == 2

    page.layer_controls['gas'].setChecked(True)
    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('gas'))
    assert page.contour_count_value.text() == '4'
    for _ in range(8):
        page.contour_plus.click()
    QTest.qWait(130); app.processEvents()
    assert page.contour_count_value.text() == '12'
    assert page.contour_minus.isEnabled() and not page.contour_plus.isEnabled()
    assert page.preferences.contour_count(page.palette_key, 'gas') == 12

    page.opacity_layer.setCurrentIndex(page.opacity_layer.findData('h2s'))
    assert page.contour_count_value.text() == '3'
    page.layer_controls['contours'].setChecked(False)
    assert not page.contour_minus.isEnabled() and not page.contour_plus.isEnabled()
    assert page.layer_controls['contour_labels'].isChecked()
    assert not page.layer_controls['contour_labels'].isEnabled()
    assert page.contour_count_value.text() == '3'
    page.layer_controls['contours'].setChecked(True)
    assert page.layer_controls['contour_labels'].isChecked()
    assert page.layer_controls['contour_labels'].isEnabled()
    assert not page.contour_minus.isEnabled() and page.contour_plus.isEnabled()


def test_contour_lines_survive_value_labels_and_labels_toggle_independently(window, app):
    page = window.results_framework.overview
    page.sources.setCurrentIndex(1)
    page.layer_controls['gas'].setChecked(False)
    page.layer_controls['h2s'].setChecked(True)
    page.layer_controls['contours'].setChecked(True)
    page.layer_controls['contour_labels'].setChecked(True)
    contour = page.result_contours['h2s']
    labelled_vertices = sum(len(path.vertices) for path in contour.get_paths())
    assert labelled_vertices > 0
    assert len(page.result_contour_labels['h2s']) == len(contour.levels)

    page.layer_controls['contour_labels'].setChecked(False)
    contour_without_labels = page.result_contours['h2s']
    unlabelled_vertices = sum(len(path.vertices) for path in contour_without_labels.get_paths())
    assert unlabelled_vertices == labelled_vertices
    assert page.result_contour_labels['h2s'] == ()

    page.layer_controls['contour_labels'].setChecked(True)
    page.layer_controls['contours'].setChecked(False)
    assert not page.result_contours and not page.result_contour_labels
    assert page.layer_controls['contour_labels'].isChecked()
    assert not page.layer_controls['contour_labels'].isEnabled()
    page.layer_controls['contours'].setChecked(True)
    assert page.result_contours['h2s'].get_paths()
    assert page.result_contour_labels['h2s']


def test_region_mismatch_is_explicit_and_can_switch_to_bound_map(window, app):
    page = window.results_framework.overview
    satellite = next(index for index in range(page.regions.count())
                     if page.reader.load(page.regions.itemData(index)).frame.extent == (0., 2440., 0., 1250.))
    page.regions.setCurrentIndex(satellite); app.processEvents()
    assert page.static_result is None
    assert page.result_state == '区域不匹配'
    assert all(page.layer_status[key].text() == '区域不匹配'
               for key in ('h2s', 'gas', 'contours', 'contour_labels'))
    assert '当前地图' in page.result_notice.text() and '重新计算' in page.result_notice.text()
    other = next(index for index in range(1, page.sources.count())
                 if (page.sources.itemData(index, Qt.ItemDataRole.UserRole+3) or {}).get('region_index') is not None)
    page.sources.setCurrentIndex(other); app.processEvents()
    assert not page.switch_result_map.isHidden()
    assert '不能叠加' in page.result_notice.text()
    page.switch_result_map.click(); app.processEvents()
    assert page.context.frame.extent == (0., 1000., 0., 500.)
    assert page.static_result is not None
    assert page.result_state == '可显示'

def test_future_reference_validates_origin_region_and_original_times(window):
    from dataclasses import replace
    from leak_risk_desktop.m6_result_layers import SpatialResultReference
    c = window.results_framework.overview.context
    ref = SpatialResultReference('dynamic', c.region_id, c.version, c.crs,
                                 'h2s_concentration', 'mg/m3', 'test-metadata-only', (0., 10., 30.))
    assert ref.validate_for(c) is None
    assert ref.time_values_s == (0., 10., 30.)
    for bad in (replace(ref, time_values_s=()), replace(ref, time_values_s=(10., 0.)),
                replace(ref, time_values_s=(0., float('nan'))), replace(ref, region_version=c.version+1),
                replace(ref, crs_definition={**c.crs, 'origin_description': 'different'}),
                replace(ref, source_reference=''), replace(ref, unit='')):
        with pytest.raises(ValueError):
            bad.validate_for(c)

def test_existing_images_tables_fn_and_export(window, tmp_path, app):
    framework = window.results_framework; browser = window.trial_results
    assert [framework.tabs.tabText(i) for i in range(5)] == list(framework.TITLES)
    framework.tabs.setCurrentIndex(1); app.processEvents()
    assert framework.gas_tabs.tabText(0) == '稳态监测点浓度'
    assert not browser.isVisible()
    assert framework.steady_page.overview.static_result is not None
    # Dedicated fire pages already replaced the old browser before V144.
    # V1.4 risk now has its own page as well; legacy artifacts remain in Data Output.
    framework.tabs.setCurrentIndex(2);app.processEvents()
    assert framework.jet_page is not None and not browser.isVisible()
    framework.tabs.setCurrentIndex(3);app.processEvents()
    assert framework.risk_results_page is not None
    assert framework.risk_results_page.records.count()==0  # V89 has no V1.4 result.
    framework.tabs.setCurrentIndex(4);app.processEvents()
    assert browser.list.count()>=3
    for index, kind in ((2, 'm4'), (3, 'm5')):
        row=next(i for i,r in enumerate(browser.rows) if r[1]['kind']==kind)
        browser.list.setCurrentRow(row);app.processEvents()
        assert browser.rows[row][1]['kind'] == kind
        assert browser.current_task and not browser.image.pixmap().isNull()
        assert browser.data.rowCount() > 0
        assert browser._map_state is not None
        assert '空间叠加不可用' not in browser.note.text()
        capture(window, f'0{index+1}_{framework.TITLES[index]}.png', app)
    assert browser.views.count() == 2
    browser.views.setCurrentIndex(1)
    assert browser.views.currentData().fn_points
    assert not browser.image.pixmap().isNull() and browser.data.rowCount() > 0
    capture(window, '05_原有FN曲线.png', app)
    framework.tabs.setCurrentIndex(4)
    assert browser.list.count() >= 3
    output = browser.export_to(tmp_path/'export')
    assert any(output.rglob('*.png')) and any(output.rglob('*.csv'))
    framework.tabs.setCurrentIndex(0)
    assert framework.overview.context is not None

def test_empty_project_clears_old_results(window, tmp_path, app):
    window.session.create('GIS空项目测试')
    window.session.save(tmp_path/'empty.json'); window.reset_context(); window.navigate(6)
    page = window.results_framework.overview
    assert page.context is None and page.source is None
    assert not page.ax.images and not page.ax.collections
    assert all(not c.isEnabled() for c in page.layer_controls.values())
    capture(window, '06_空项目不显示假结果.png', app)
    for index in range(1, 5):
        window.results_framework.tabs.setCurrentIndex(index)
        assert window.trial_results.list.count() == 0
        assert window.trial_results._map_state is None
        assert window.trial_results.image.pixmap().isNull()

def test_preferences_reopen_and_bad_file(tmp_path):
    path = tmp_path/'project.json'; path.write_text('{}', encoding='utf-8')
    document = SimpleNamespace(workspace_id='one')
    session = SimpleNamespace(path=path, document=document, saved=document)
    state = ViewPreferences(session); state.selected = 'region:1'
    state.layers('region:1')['base_map'] = dict(visible=False, transparency=100)
    assert state.smoothing('region:1', 'h2s') is True
    state.set_smoothing('region:1', 'h2s', False)
    state.set_smoothing('region:1', 'gas', True)
    state.set_contour_count('region:1', 'h2s', 8)
    state.set_contour_count('region:1', 'gas', 3)
    state.set_contour_count('region:1', 'thermal', 12)
    state.layers('region:1')['contour_labels']['visible'] = False
    assert state.save() == '显示设置已保存。'
    loaded = ViewPreferences(session)
    assert loaded.selected == 'region:1'
    assert loaded.layers('region:1')['base_map'] == dict(visible=False, transparency=100)
    assert loaded.smoothing('region:1', 'h2s') is False
    assert loaded.smoothing('region:1', 'gas') is True
    assert loaded.contour_count('region:1', 'h2s') == 8
    assert loaded.contour_count('region:1', 'gas') == 3
    assert loaded.contour_count('region:1', 'thermal') == 12
    assert loaded.layers('region:1')['contour_labels']['visible'] is False
    assert loaded.contour_count('region:2', 'risk') == 5
    assert loaded.layers('region:2')['base_map'] == dict(visible=True, transparency=0)
    session.document = SimpleNamespace(workspace_id='other')
    assert ViewPreferences(session).warning
    before = state.path.read_bytes()
    assert '切换' in state.save()
    assert state.path.read_bytes() == before
    session.document = document
    loaded.path.write_text('not valid', encoding='utf-8')
    assert ViewPreferences(session).warning

def test_readonly_preference_warning(tmp_path, monkeypatch):
    document = SimpleNamespace(workspace_id='one')
    state = ViewPreferences(SimpleNamespace(path=tmp_path/'project.json', document=document, saved=document))
    monkeypatch.setattr('leak_risk_desktop.m6_view_state.read_only', lambda path: True)
    assert '只读' in state.save()
    assert not state.path.exists()

def test_coordinate_origin_axes_units_and_no_fabricated_source(window):
    page = window.results_framework.overview; c = page.context
    assert c.frame.local_to_pixel(0., 0.) == (0., c.frame.pixel_height)
    assert c.frame.pixel_to_local(c.frame.pixel_width, 0.) == (1000., 500.)
    assert c.display_point(100., 200., c.crs) == (100., 200.)
    for field, value in (('origin_description', 'different'), ('length_unit', 'ft'),
                         ('x_axis_direction', 'west'), ('y_axis_direction', 'south'),
                         ('coordinate_system_id', 'other')):
        with pytest.raises(ValueError):
            require_same_local_frame({**c.crs, field: value}, c.crs)
    assert source_point({'kind': 'm4', 'inputs': {'source_x_m': 0, 'source_y_m': 0}}, c) is None
    assert source_point({'kind': 'm3', 'inputs': {'source_x_m': 0, 'source_y_m': 0}}, c) is None

def test_unavailable_region_does_not_keep_old_map(window, monkeypatch):
    page = window.results_framework.overview
    def missing(ref):
        raise ValueError('test-only unavailable source')
    monkeypatch.setattr(page.reader, 'load', missing)
    page.load_region()
    assert page.context is None and page.source is None
    assert not page.ax.images and not page.ax.collections
    assert all(not check.isEnabled() for check in page.layer_controls.values())

def test_m1_map_remains_available_without_any_tasks(window, monkeypatch):
    monkeypatch.setattr(TrialRuns, 'list', lambda self: [])
    page = window.results_framework.overview
    page.reload()
    assert page.context is not None and page.context.wells
    assert len(page.ax.images) == 1
    assert page.sources.count() == 1 and page.source is None
    assert not page.layer_controls['h2s'].isEnabled()
