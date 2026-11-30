"""Small centre selection dialog using the existing map/frame and interactions."""
from PySide6.QtWidgets import QDialog,QVBoxLayout,QHBoxLayout,QPushButton,QLabel
from .risk_map import RiskMap
from .flammable_projection import cell_geometry


class CenterMap(RiskMap):
    def __init__(self,context,xy,leak,projection,editable):
        self.selected_xy=xy;self.leak=leak;self.projection=projection;self.editable=editable
        super().__init__();self.set_data(context,None)
        for label in self.findChildren(QLabel):label.setText('滚轮缩放 · 中键平移 · 左键选择等效中心' if editable else '候选预览 · 手动模式可点选')

    def draw(self,preserve=True):
        super().draw(preserve)
        if not self.context:return
        ax=self.ax;transform=self.context.frame.local_to_display
        if self.projection:
            from matplotlib.collections import PolyCollection
            polygons,_=cell_geometry(self.projection)
            ax.add_collection(PolyCollection([[transform(x,y) for x,y in poly] for poly in polygons],facecolors='#ef2929',edgecolors='#ed2024',alpha=.25))
        for xy,text,marker,color in ((self.leak,'泄漏点','*','#f97316'),(self.selected_xy,'等效爆炸中心','X','#a855f7')):
            if xy:
                x,y=transform(*xy);ax.plot(x,y,marker=marker,color=color,markersize=10,label=text)
                ax.annotate(text,(x,y),xytext=(5,7),textcoords='offset points',fontproperties=self.font)
        if self.leak or self.selected_xy:ax.legend(prop=self.font)
        from .visual_theme import style_matplotlib_figure
        style_matplotlib_figure(self.fig)
        self.canvas.draw_idle()

    def press(self,event):
        if event.button!=1:return super().press(event)
        if not self.editable or event.inaxes!=self.ax or event.xdata is None:return
        self.selected_xy=self.context.frame.display_to_local(float(event.xdata),float(event.ydata));self.draw()


class CenterMapDialog(QDialog):
    def __init__(self,parent,context,xy,leak,projection,editable):
        super().__init__(parent);self.setWindowTitle('等效爆炸中心 · 地图预览与点选');self.resize(960,680)
        box=QVBoxLayout(self);self.map=CenterMap(context,xy,leak,projection,editable);box.addWidget(self.map,1)
        row=QHBoxLayout();row.addWidget(QLabel('仅用于TNO距离；高度固定0 m，不模拟点火。'),1)
        apply=QPushButton('采用点选位置');apply.setEnabled(editable);apply.clicked.connect(self.accept);row.addWidget(apply)
        close=QPushButton('关闭');close.clicked.connect(self.reject);row.addWidget(close);box.addLayout(row)
