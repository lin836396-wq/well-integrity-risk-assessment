"""V0.1 lazy fireball map: static incident flux, not heat dose or animation."""
from __future__ import annotations
from .fireball_field import FireballFieldStore
from .m6_jet_fire import JetFirePage
from modules.module4_fire_explosion.contracts import FireballInputSnapshot, FireballResult


class FireballPage(JetFirePage):
    """Reuse map/worker/settings; keep fireball geometry and labels independent."""
    store_type = FireballFieldStore
    model = 'fireball'
    clip_to_basemap = True
    label = '火球'
    source_label = '事故位置'
    intro = '选择已完成的火球结果；静态球体地面热辐射，不是随时间变化的通量。'
    plane_text = '0 m（平坦地面，非海拔）\n事故源高0 m；球心高度由模型H＝D确定。'
    impact_reference = '事故位置投影'
    impact_attributes = {
        'minor':'minor_injury_horizontal_radius_m',
        'severe':'severe_injury_horizontal_radius_m',
        'fatal':'fatality_horizontal_radius_m',
    }

    def describe(self, snap: FireballInputSnapshot, native: FireballResult) -> str:
        return (f'原计算：{self.request["metadata"].get("name", "火球")}\n'
                f'事故位置：({snap.source_x_m:g}, {snap.source_y_m:g}, 0) m\n'
                f'最大直径：{native.maximum_diameter_m:.6g} m\n'
                f'球心高度：{native.fireball_center_height_m:.6g} m（H＝D）\n'
                f'持续时间：{native.duration_s:.6g} s（信息值，非时间曲线）\n'
                '距离为到球心投影的水平距离；斜距和球面传播路径由原模型内部计算。\n'
                '静态模型接收通量，非热剂量、非瞬态峰值。沿用原视角系数，无独立接收面朝向输入；不能解释为水平地表面通量。\n'
                '地面不与球体相交；事故投影点有效，不作奇点遮罩。\n'
                '内测筛查；无效点保持未知。阈值来自原计算；修改场景后需另行计算。')
