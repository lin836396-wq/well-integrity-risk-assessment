"""Detached figure export: never changes a project, layer state or result values."""
from common import feature_flags as features
from copy import deepcopy
from pathlib import Path
import re
from . import SYSTEM_NAME

DPI_CHOICES = (150, 300, 600)


def png_size(figure, dpi):
    return tuple(int(float(v)*dpi+1e-7) for v in figure.get_size_inches())


def prepare_png(figure, region_types=()):
    """Clone the rendered plot, never the Qt window or the live view state."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.cbook import CallbackRegistry
    positions=[a.get_position().frozen() for a in figure.axes]
    clone=deepcopy(figure)
    clone.set_layout_engine(None)
    FigureCanvasAgg(clone)
    clone._canvas_callbacks=CallbackRegistry(signals=clone._canvas_callbacks._signals)
    for ax,pos in zip(clone.axes,positions):
        ax.set_position(pos)
        if hasattr(ax,'metric_aspect'):
            ax._export_layout_rect=pos.bounds
        for text in ax.texts:
            if text.get_text().startswith('× 关闭\n'):
                text.set_text(text.get_text().removeprefix('× 关闭\n'))
    if region_types:
        from common.region_types import REGION_TYPES
        from matplotlib.patches import Patch
        from matplotlib.font_manager import FontProperties
        old_height=clone.get_figheight();extra=.68
        clone.set_size_inches(clone.get_figwidth(),old_height+extra)
        for ax,pos in zip(clone.axes,positions):
            rect=(pos.x0,(pos.y0*old_height+extra)/(old_height+extra),pos.width,pos.height*old_height/(old_height+extra))
            ax.set_position(rect)
            if hasattr(ax,'metric_aspect'):ax._export_layout_rect=rect
        handles=[Patch(facecolor=REGION_TYPES[c][1],label=REGION_TYPES[c][0]) for c in region_types if c in REGION_TYPES]
        color=clone.axes[0].xaxis.label.get_color() if clone.axes else '#222222'
        legend=clone.legend(handles=handles,loc='lower center',bbox_to_anchor=(.5,.035),ncols=min(5,len(handles)),
                            prop=FontProperties(family='Microsoft YaHei',size=8),frameon=False,title='区域类型')
        legend.get_title().set_fontproperties(FontProperties(family='Microsoft YaHei',size=8))
        for text in (*legend.get_texts(),legend.get_title()):text.set_color(color)
        clone.text(.5,.012,'半透明面：人口区域；菱形或虚线边界：敏感目标',ha='center',fontfamily='Microsoft YaHei',fontsize=7,color=color)
    _pad_png_edges(clone)
    return clone


def _pad_png_edges(figure):
    """Keep physical plot geometry and image aspect; pad only the export clone."""
    figure.canvas.draw()
    renderer=figure.canvas.get_renderer()
    bounds=figure.get_tightbbox(renderer)
    if bounds is None:return
    width,height=figure.get_size_inches()
    pad_x=max(0.,-bounds.x0,bounds.x1-width)
    pad_y=max(0.,-bounds.y0,bounds.y1-height)
    if pad_x==pad_y==0:return
    scale=max(1+2*(pad_x+.06)/width,1+2*(pad_y+.06)/height)
    offset=(scale-1)/(2*scale)
    positions=[ax.get_position().frozen() for ax in figure.axes]
    anchors=[legend.get_bbox_to_anchor().transformed(figure.transFigure.inverted()).bounds for legend in figure.legends]
    figure.set_size_inches(width*scale,height*scale)
    for ax,pos in zip(figure.axes,positions):
        rect=(offset+pos.x0/scale,offset+pos.y0/scale,pos.width/scale,pos.height/scale)
        ax.set_position(rect)
        if hasattr(ax,'metric_aspect'):ax._export_layout_rect=rect
    for text in figure.texts:
        x,y=text.get_position();text.set_position((offset+x/scale,offset+y/scale))
    for legend,(x,y,w,h) in zip(figure.legends,anchors):
        legend.set_bbox_to_anchor((offset+x/scale,offset+y/scale,w/scale,h/scale),transform=figure.transFigure)


def save_png_snapshot(figure, path, dpi, expected_existing=None):
    """Atomic PNG write; confirmed overwrite never destroys a file on failure."""
    import os
    import tempfile
    path=Path(path)
    if dpi not in DPI_CHOICES:raise ValueError('请选择150、300或600 DPI。')
    width,height=png_size(figure,dpi)
    if width*height>80_000_000:raise ValueError('图片超过8000万像素，请选择较低清晰度或缩小窗口后保存。')
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.wellstation-image-',suffix='.tmp',delete=False) as stream:
            temp=Path(stream.name)
            figure.savefig(stream,format='png',dpi=dpi,facecolor=figure.get_facecolor(),transparent=False)
        if path.exists():
            current=(path.stat().st_size,path.stat().st_mtime_ns)
            if expected_existing!=current:raise ValueError('目标文件已存在或已被更改，请重新选择并确认覆盖。')
        os.replace(temp,path)
    except OSError as exc:
        raise ValueError('无法保存图片，请检查目录写入权限、文件占用及磁盘空间。'+str(exc)) from exc
    finally:
        if temp is not None and temp.exists():temp.unlink()
    return width,height


from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtWidgets import QPushButton, QDialog, QVBoxLayout, QLabel, QComboBox, QDialogButtonBox, QFileDialog, QMessageBox, QProgressDialog


class PngWorker(QThread):
    completed=Signal(str)
    def __init__(self,figure,path,dpi,expected,parent):
        super().__init__(parent);self.figure=figure;self.path=path;self.dpi=dpi;self.expected=expected;self.error=''
    def run(self):
        try:save_png_snapshot(self.figure,self.path,self.dpi,self.expected)
        except Exception as exc:self.error=str(exc)
        finally:self.figure.clear()


class SavePictureButton(QPushButton):
    """Six entrances share one session folder, dialog and detached renderer."""
    last_directory=None
    active=False
    def __init__(self,page,kind,get_figure,available,legend=None):
        super().__init__('保存图片',page)
        self.setObjectName('SaveCurrentPicture')
        self.page=page;self.kind=kind;self.get_figure=get_figure;self.available=available;self.legend=legend
        self.clicked.connect(self.choose)

    def choose(self):
        if SavePictureButton.active:return
        if not self.available():
            QMessageBox.information(self.page,'保存图片','当前没有可保存的图形，请先选择区域或有效结果。');return
        figure=None
        try:
            codes=self.legend.property('regionTypes') if self.legend is not None and not self.legend.isHidden() else ()
            figure=prepare_png(self.get_figure(),codes or ())
            dialog=QDialog(self.page);dialog.setWindowTitle('保存图片');layout=QVBoxLayout(dialog)
            layout.addWidget(QLabel('文件格式：PNG'))
            combo=QComboBox();combo.addItems(['普通：150 DPI','高清：300 DPI','超清：600 DPI']);combo.setCurrentIndex(1);layout.addWidget(combo)
            pixels=QLabel();layout.addWidget(pixels)
            def update():
                width,height=png_size(figure,DPI_CHOICES[combo.currentIndex()]);pixels.setText(f'{width} × {height} 像素')
            combo.currentIndexChanged.connect(update);update()
            note=QLabel('按当前主题和视野保存。底图细节受原图分辨率限制。');note.setWordWrap(True);layout.addWidget(note)
            buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);layout.addWidget(buttons)
            buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject)
            if dialog.exec()!=QDialog.DialogCode.Accepted:return
            from datetime import datetime
            host=self.page.host
            document=host.session.document
            name=image_filename(document.name if document else '项目',self.kind,datetime.now().strftime('%Y%m%d_%H%M%S'))
            path,_=QFileDialog.getSaveFileName(self.page,'保存图片',str((SavePictureButton.last_directory or Path.home())/name),'PNG图片 (*.png)')
            if not path:return
            path=Path(path)
            if path.suffix.lower()!='.png':
                path=Path(str(path)+'.png')
                if path.exists() and QMessageBox.question(self.page,'确认覆盖','文件已存在，是否覆盖？')!=QMessageBox.StandardButton.Yes:return
            expected=(path.stat().st_size,path.stat().st_mtime_ns) if path.exists() else None
            self.start_export(figure,path,DPI_CHOICES[combo.currentIndex()],expected)
            figure=None
        except Exception as exc:QMessageBox.warning(self.page,'保存图片',str(exc))
        finally:
            if figure is not None:figure.clear()

    def start_export(self,figure,path,dpi,expected=None):
        SavePictureButton.active=True;self.setEnabled(False)
        self.progress=QProgressDialog('正在渲染PNG图片，请稍候……',None,0,0,self.page)
        self.progress.setWindowTitle('保存图片');self.progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.progress.setMinimumDuration(0);self.progress.show()
        self.worker=PngWorker(figure,path,dpi,expected,self)
        def finished():
            self.progress.close();self.setEnabled(True);SavePictureButton.active=False
            if self.worker.error:QMessageBox.warning(self.page,'保存图片',self.worker.error)
            else:
                SavePictureButton.last_directory=Path(path).parent
                QMessageBox.information(self.page,'保存图片','图片已保存：\n'+str(path))
            self.worker.deleteLater();self.worker=None
        self.worker.finished.connect(finished);self.worker.start()


def image_filename(project, scene, result_type):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', f'{project}_{scene}_{result_type}').strip('. ')[:160]+'.png'


def export_figure(figure, path, *, dpi=300, project='', scene='', result_type='', map_source=''):
    features.require_enabled('RESULT_IMAGE_EXPORT')
    path=Path(path)
    if dpi not in DPI_CHOICES:
        raise ValueError('分辨率仅支持150、300、600 dpi。')
    if path.suffix.lower() not in ('.png', '.jpg', '.jpeg'):
        raise ValueError('请选择PNG或JPG格式。')
    if path.exists():
        raise ValueError('文件已存在，请选择新的文件名以保留原图。')
    fig=deepcopy(figure)
    from .visual_theme import style_matplotlib_figure
    style_matplotlib_figure(fig, 'light')
    fig.suptitle(f'{project} · {scene} · {result_type}', fontfamily='Microsoft YaHei', fontsize=11, y=1.04)
    fig.text(.5, -.03, SYSTEM_NAME+('　底图来源：'+map_source if map_source else ''),
             ha='center', fontfamily='Microsoft YaHei', fontsize=8, color='#333333')
    # A tight bounding box retains axes, colour bar, object legend and attribution,
    # but excludes widgets and the empty margins of the application window.
    try:
        with path.open('xb') as stream:
            fig.savefig(stream, format='jpeg' if path.suffix.lower() in ('.jpg','.jpeg') else 'png',
                        dpi=dpi, bbox_inches='tight', pad_inches=.15, facecolor='white')
    except OSError as exc:
        raise ValueError(f'图片导出失败：请检查目录权限、磁盘空间及文件占用。{exc}') from exc
    finally:
        fig.clear()
    return path
