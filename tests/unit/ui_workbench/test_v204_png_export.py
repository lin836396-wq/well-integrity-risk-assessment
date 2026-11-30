from pathlib import Path
import numpy as np
import pytest
from PIL import Image
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg
from leak_risk_desktop.result_image import prepare_png,save_png_snapshot,png_size,image_filename,SavePictureButton
from test_v201_map_hover import case,app,show_vce,motion
from test_v202_retained_readings import click


@pytest.mark.parametrize('dpi',[150,300,600])
def test_vce_actual_plot_and_fixed_reading_export(case,app,tmp_path,dpi):
    w,fw,p,f=show_vce(case,app)
    motion(p,float(f['x_m'][2]),float(f['y_m'][2]));click(p.map_hover);app.processEvents();p.canvas.draw()
    p.cloud.setChecked(False);p.canvas.draw()
    state=(*p.ax.get_xlim(),*p.ax.get_ylim(),*p.ax.bbox.bounds)
    original=np.asarray(p.canvas.buffer_rgba()).copy();records=list(p.map_hover.records)
    clone=prepare_png(p.fig)
    assert len(clone.axes)==1
    assert not any('× 关闭' in t.get_text() for a in clone.axes for t in a.texts)
    assert any('超压：' in t.get_text() for a in clone.axes for t in a.texts)
    expected=png_size(clone,dpi);path=tmp_path/'vce.png'
    assert save_png_snapshot(clone,path,dpi)==expected
    with Image.open(path) as im:
        assert im.size==expected;im.verify()
    p.canvas.draw();np.testing.assert_array_equal(np.asarray(p.canvas.buffer_rgba()),original)
    assert (*p.ax.get_xlim(),*p.ax.get_ylim(),*p.ax.bbox.bounds)==state
    assert p.map_hover.records==records
    clone.clear()


@pytest.mark.parametrize('kind',['ir','fn'])
@pytest.mark.parametrize('dpi',[150,300,600])
def test_real_risk_and_fn_preserve_axes_and_external_legend(app,tmp_path,kind,dpi):
    from test_v197_risk_result_display import _fixture,_page
    q,r,c=_fixture();p=_page(q,r,c);p.resize(1000,700);p.show();p.draw_ir();p.draw_fn()
    p.tabs.setCurrentIndex(0 if kind=='ir' else 1);app.processEvents();p.canvas.draw()
    figure=p.map.fig if kind=='ir' else p.save_fn.get_figure();figure.canvas.draw()
    if kind=='fn':
        assert p.save_fn.text()=='保存本图'
        assert p.fn_title.text()==p.selection_title()
        assert p.save_fn.geometry().bottom()<p.canvas.geometry().top()
        assert p.fn_title.geometry().right()<p.save_fn.geometry().left()
    before=[(a.get_xlim(),a.get_ylim(),a.get_xscale(),a.get_yscale()) for a in figure.axes]
    clone=prepare_png(figure,('other',) if kind=='ir' else ())
    assert clone.axes[0].get_title()==f'所选场景汇总｜共{len(q.base.scenarios)}个场景'
    path=tmp_path/(kind+'.png');save_png_snapshot(clone,path,dpi)
    with Image.open(path) as im:assert im.size==png_size(clone,dpi)
    assert [(a.get_xlim(),a.get_ylim(),a.get_xscale(),a.get_yscale()) for a in clone.axes]==before
    assert [(a.get_xlim(),a.get_ylim(),a.get_xscale(),a.get_yscale()) for a in figure.axes]==before
    if kind=='ir':assert clone.legends and clone.legends[0].get_title().get_text()=='区域类型'
    else:assert clone.axes[0].get_xscale()==clone.axes[0].get_yscale()=='log'
    clone.clear();p.close();p.deleteLater();app.processEvents()


def test_safe_write_cancel_equivalent_and_failure(tmp_path):
    f=Figure(figsize=(3,2));FigureCanvasAgg(f);f.add_subplot().plot([1,2],[1,2]);f.canvas.draw()
    clone=prepare_png(f);path=tmp_path/'existing.png';path.write_bytes(b'protected')
    with pytest.raises(ValueError,match='确认覆盖'):save_png_snapshot(clone,path,150)
    assert path.read_bytes()==b'protected'
    expected=(path.stat().st_size,path.stat().st_mtime_ns)
    save_png_snapshot(clone,path,150,expected)
    # Export-only safety margins can enlarge the image; reported pixels must
    # match the rendered size, while the original figure remains untouched.
    with Image.open(path) as im:assert im.size==png_size(clone,150)
    assert tuple(f.get_size_inches())==(3,2)
    assert clone.get_figwidth()/clone.get_figheight()==pytest.approx(1.5)
    with pytest.raises(ValueError,match='无法保存'):save_png_snapshot(clone,tmp_path/'missing'/'x.png',150)
    assert not list(tmp_path.glob('.wellstation-image-*'))
    assert image_filename('a:b','x/y','date')=='a_b_x_y_date.png'


def test_six_entries_share_service(case,app):
    case.w.show();case.w.navigate(6);fw=case.w.results_framework
    fw.tabs.setCurrentIndex(2);app.processEvents()
    for i in (0,1,2):fw.fire_tabs.setCurrentIndex(i);app.processEvents()
    fw.tabs.setCurrentIndex(3);app.processEvents()
    buttons=[fw.overview.save_picture,fw.jet_page.save_picture,fw.fireball_page.save_picture,fw.vce_page.save_picture,
             fw.risk_results_page.save_ir,fw.risk_results_page.save_fn]
    assert all(isinstance(b,SavePictureButton) for b in buttons)
    assert [b.text() for b in buttons]==['保存图片']*5+['保存本图']


@pytest.mark.parametrize('dpi',[150,300,600])
def test_overview_export_has_visible_types_and_same_scale(case,app,tmp_path,dpi):
    w,fw,v,f=show_vce(case,app);fw.tabs.setCurrentIndex(0);app.processEvents();p=fw.overview;p.canvas.draw()
    clone=prepare_png(p.fig,p.type_legend.property('regionTypes') or ())
    before=(*p.ax.get_xlim(),*p.ax.get_ylim());path=tmp_path/'overview.png';save_png_snapshot(clone,path,dpi)
    assert (*clone.axes[0].get_xlim(),*clone.axes[0].get_ylim())==pytest.approx(before)
    with Image.open(path) as im:assert im.size==png_size(clone,dpi)
    clone.clear()


from test_jet_field_map import case as jet_case,settings as jet_settings
from test_fireball_field_map import case as fireball_case,settings as fireball_settings

@pytest.mark.parametrize('model',['jet','fireball'])
@pytest.mark.parametrize('dpi',[150,300,600])
def test_actual_fire_maps(request,app,tmp_path,model,dpi):
    c=request.getfixturevalue(model+'_case');w=c.w;w.show();w.resize(1300,800);w.navigate(6)
    fw=w.results_framework;fw.tabs.setCurrentIndex(2);fw.fire_tabs.setCurrentIndex(0 if model=='jet' else 1);app.processEvents()
    p=fw.jet_page if model=='jet' else fw.fireball_page
    p.field=c.store.generate(c.task,c.context,jet_settings() if model=='jet' else fireball_settings());p.draw();p.canvas.draw()
    values=p.field[p.values_key].copy();original=(*p.ax.get_xlim(),*p.ax.get_ylim());axes=len(p.fig.axes)
    clone=prepare_png(p.fig);path=tmp_path/(model+'.png');save_png_snapshot(clone,path,dpi)
    with Image.open(path) as im:assert im.size==png_size(clone,dpi)
    assert (*p.ax.get_xlim(),*p.ax.get_ylim())==original and len(p.fig.axes)==axes
    np.testing.assert_equal(p.field[p.values_key],values);clone.clear()


def test_cancel_settings_leaves_no_file_or_changes(case,app,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QDialog,QFileDialog
    w,fw,p,f=show_vce(case,app);old=(*p.ax.get_xlim(),*p.ax.get_ylim());records=list(p.map_hover.records)
    monkeypatch.setattr(QDialog,'exec',lambda self:QDialog.DialogCode.Rejected)
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *a:pytest.fail('cancel must not open file picker'))
    before_files=set(tmp_path.glob('*.png'))
    p.save_picture.choose()
    assert (*p.ax.get_xlim(),*p.ax.get_ylim())==old and p.map_hover.records==records
    assert set(tmp_path.glob('*.png'))==before_files


def test_worker_renders_without_gui_mutation(case,app,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtCore import QEventLoop,QTimer
    w,fw,p,f=show_vce(case,app);path=tmp_path/'thread.png';old=(*p.ax.get_xlim(),*p.ax.get_ylim())
    seen=[];monkeypatch.setattr(QMessageBox,'information',lambda *a:seen.append(a[-1]))
    monkeypatch.setattr(QMessageBox,'warning',lambda *a:pytest.fail(str(a)))
    button=p.save_picture;button.start_export(prepare_png(p.fig),path,150)
    loop=QEventLoop();button.worker.finished.connect(loop.quit);QTimer.singleShot(30000,loop.quit);loop.exec();app.processEvents()
    assert path.exists() and seen and button.isEnabled() and not SavePictureButton.active
    assert SavePictureButton.last_directory==tmp_path
    assert (*p.ax.get_xlim(),*p.ax.get_ylim())==old


@pytest.mark.parametrize('dpi',[150,300,600])
def test_export_padding_preserves_plot_and_contains_axis_titles(tmp_path,dpi):
    f=Figure(figsize=(8,3.34),dpi=100);FigureCanvasAgg(f)
    from leak_risk_desktop.map_layout import map_axes,metric
    ax=map_axes(f);metric(ax);ax.set_xlim(0,2500);ax.set_ylim(0,1250)
    ax.set_xlabel('Local X (m)',fontsize=14);ax.set_ylabel('Local Y (m)',fontsize=14)
    f.canvas.draw();before=(*ax.get_xlim(),*ax.get_ylim());physical=ax.bbox.size/f.dpi
    clone=prepare_png(f);clone.set_dpi(dpi);clone.canvas.draw()
    bbox=clone.get_tightbbox(clone.canvas.get_renderer());w,h=clone.get_size_inches()
    assert bbox.x0>=0 and bbox.y0>=0 and bbox.x1<=w and bbox.y1<=h
    assert w/h==pytest.approx(8/3.34)
    assert clone.axes[0].bbox.size/dpi==pytest.approx(physical)
    assert (*clone.axes[0].get_xlim(),*clone.axes[0].get_ylim())==pytest.approx(before)
    assert (*ax.get_xlim(),*ax.get_ylim())==before
    path=tmp_path/'padded.png';save_png_snapshot(clone,path,dpi)
    with Image.open(path) as im:assert im.size==png_size(clone,dpi)
