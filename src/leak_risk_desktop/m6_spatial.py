"""Read-only spatial helpers for the Module 6 desktop presentation.

This module does not alter frozen M6 result contracts and never interpolates,
fills, or recalculates an upstream consequence value.  It only validates the
local engineering coordinate frame used to place already-existing results on
an M1 raster map.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
from typing import Any, Iterable, Mapping


_AXES = {
    "east": "east", "easting": "east", "正东": "east", "正东方向": "east",
    "north": "north", "northing": "north", "正北": "north", "正北方向": "north",
}


def _mapping(value: Any) -> Mapping[str, Any] | None:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, Mapping) else None


def _axis(value: Any) -> str | None:
    return _AXES.get(str(value).strip().lower()) if value is not None else None


def crs_signature(value: Any) -> tuple[str | None, str | None, str | None, str | None, int | None] | None:
    """Return the comparable, non-inferred part of a coordinate definition."""
    data = _mapping(value)
    if data is None:
        return None
    epsg = data.get("epsg_code")
    if epsg is not None:
        if isinstance(epsg, bool) or not isinstance(epsg, int):
            raise ValueError("坐标系EPSG编号格式无效。")
    return (
        str(data.get("coordinate_system_id")) if data.get("coordinate_system_id") else None,
        str(data.get("length_unit")) if data.get("length_unit") else None,
        _axis(data.get("x_axis_direction")),
        _axis(data.get("y_axis_direction")),
        epsg,
    )


def require_compatible_crs(view_definition: Any, region_definition: Any | None) -> None:
    """Fail closed when a result cannot be placed in the registered M1 frame."""
    view = crs_signature(view_definition)
    region = crs_signature(region_definition) if region_definition is not None else None
    if view is None:
        if region_definition is None:
            return
        if str(view_definition).strip() != str(region_definition).strip():
            raise ValueError("结果坐标系不是可核验的结构化定义，不能与区域底图叠加。")
        return
    if view[1] != "m" or view[2] != "east" or view[3] != "north":
        raise ValueError("结果坐标系不是东向X、北向Y的米制局部平面，不能叠加。")
    if region is None:
        return
    if region[1] != "m" or region[2] != "east" or region[3] != "north":
        raise ValueError("区域底图坐标系不是东向X、北向Y的米制局部平面。")
    if view[0] and region[0] and view[0] != region[0]:
        raise ValueError("结果与区域底图的坐标系标识不一致，拒绝叠加。")
    if view[4] is not None and region[4] is not None and view[4] != region[4]:
        raise ValueError("结果与区域底图的EPSG编号不一致，拒绝叠加。")
    a, b = _mapping(view_definition), _mapping(region_definition)
    if a.get('origin_description') != b.get('origin_description'):
        raise ValueError('结果与区域底图的原点定义不一致，拒绝叠加。')


def require_same_local_frame(result_definition: Any, region_definition: Any) -> None:
    """Strict entry gate for new GIS layers; never infer a geographic origin."""
    a, b = _mapping(result_definition), _mapping(region_definition)
    if a is None or b is None:
        raise ValueError('缺少可核验的局部坐标定义，暂不能定位。')
    if not a.get('coordinate_system_id') or not b.get('coordinate_system_id'):
        raise ValueError('缺少局部坐标标识，暂不能定位。')
    if not a.get('origin_description') or not b.get('origin_description'):
        raise ValueError('缺少局部坐标原点说明，暂不能定位。')
    require_compatible_crs(a, b)
    if a.get('epsg_code') != b.get('epsg_code'):
        raise ValueError('坐标参考信息不一致，暂不能定位。')
    for definition in (a, b):
        if definition.get('north_azimuth_deg', 0.) != 0.:
            raise ValueError('局部坐标方向与北向上底图不一致。')


@dataclass(frozen=True)
class CoordinateFrame:
    """North-up raster bound to a local engineering metre frame."""
    pixel_width: int
    pixel_height: int
    xmin: float
    xmax: float
    ymin: float
    ymax: float

    def __post_init__(self) -> None:
        values = (self.xmin, self.xmax, self.ymin, self.ymax)
        if type(self.pixel_width) is not int or type(self.pixel_height) is not int or self.pixel_width <= 0 or self.pixel_height <= 0:
            raise ValueError("底图像素尺寸必须为正整数。")
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            raise ValueError("底图工程范围必须为有限数值。")
        if self.xmin >= self.xmax or self.ymin >= self.ymax:
            raise ValueError("底图工程范围无效。")

    @property
    def extent(self) -> tuple[float, float, float, float]:
        return self.xmin, self.xmax, self.ymin, self.ymax

    @property
    def raster_extent(self) -> tuple[float, float, float, float]:
        """Bottom-up plotting extent that preserves the original raster ratio."""
        return 0.0, float(self.pixel_width), 0.0, float(self.pixel_height)

    def local_to_pixel(self, x_m: float, y_m: float) -> tuple[float, float]:
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (x_m, y_m)):
            raise ValueError("局部坐标必须为有限数值。")
        tolerance = 1e-9 * max(self.xmax-self.xmin, self.ymax-self.ymin, 1.0)
        if not (self.xmin-tolerance <= x_m <= self.xmax+tolerance and
                self.ymin-tolerance <= y_m <= self.ymax+tolerance):
            raise ValueError("空间坐标超出当前底图标定范围，不能强行叠加。")
        u = (x_m - self.xmin) / (self.xmax - self.xmin) * self.pixel_width
        v = (self.ymax - y_m) / (self.ymax - self.ymin) * self.pixel_height
        return u, v

    def pixel_to_local(self, u: float, v: float) -> tuple[float, float]:
        if not all(type(value) in (int, float) and math.isfinite(value) for value in (u, v)):
            raise ValueError("像素坐标必须为有限数值。")
        x_m = self.xmin + u / self.pixel_width * (self.xmax - self.xmin)
        y_m = self.ymax - v / self.pixel_height * (self.ymax - self.ymin)
        return x_m, y_m

    def local_to_display(self, x_m: float, y_m: float) -> tuple[float, float]:
        """Map local metres to the bottom-up raster coordinates used by M6."""
        u, v = self.local_to_pixel(x_m, y_m)
        return u, self.pixel_height - v

    def display_to_local(self, u: float, y: float) -> tuple[float, float]:
        """Map the M6 bottom-up raster coordinates back to local metres."""
        return self.pixel_to_local(u, self.pixel_height - y)

    def local_grid_to_display(self, x_m: Any, y_m: Any):
        """Apply the one authoritative result-grid to raster display transform."""
        import numpy as np
        x = np.asarray(x_m, dtype=float); y = np.asarray(y_m, dtype=float)
        if x.shape != y.shape or x.ndim != 2 or not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
            raise ValueError('结果坐标网格形状不一致或包含无效值。')
        tolerance = 1e-9 * max(self.xmax-self.xmin, self.ymax-self.ymin, 1.0)
        if (float(np.min(x)) < self.xmin-tolerance or float(np.max(x)) > self.xmax+tolerance or
                float(np.min(y)) < self.ymin-tolerance or float(np.max(y)) > self.ymax+tolerance):
            raise ValueError('结果网格超出当前底图标定范围，不能强行叠加。')
        display_x = (x-self.xmin)/(self.xmax-self.xmin)*self.pixel_width
        display_y = (y-self.ymin)/(self.ymax-self.ymin)*self.pixel_height
        # Verify three independent anchors through the inverse transform.  This
        # catches omitted/doubled Y flips and scale/origin changes before draw.
        anchors = ((0,0),(x.shape[0]//2,x.shape[1]//2),(x.shape[0]-1,x.shape[1]-1))
        for row,col in anchors:
            xr,yr=self.display_to_local(float(display_x[row,col]),float(display_y[row,col]))
            if not (math.isclose(xr,float(x[row,col]),rel_tol=0.,abs_tol=tolerance) and
                    math.isclose(yr,float(y[row,col]),rel_tol=0.,abs_tol=tolerance)):
                raise ValueError('结果网格与底图坐标变换回读不一致，不能叠加。')
        return display_x, display_y


def frame_from_binding(binding: Mapping[str, Any], *, view_crs: Any, region_crs: Any | None = None) -> CoordinateFrame:
    require_compatible_crs(view_crs, region_crs)
    required = ("pixel_width", "pixel_height", "xmin", "xmax", "ymin", "ymax")
    missing = [name for name in required if name not in binding]
    if missing:
        raise ValueError("底图绑定缺少字段：" + "、".join(missing))
    return CoordinateFrame(
        pixel_width=binding["pixel_width"], pixel_height=binding["pixel_height"],
        xmin=binding["xmin"], xmax=binding["xmax"], ymin=binding["ymin"], ymax=binding["ymax"],
    )


def wind_vector(inputs: Any) -> tuple[float, float, float] | None:
    data = _mapping(inputs)
    if data is None:
        return None
    x, y = data.get("wind_x_m_s"), data.get("wind_y_m_s")
    if type(x) not in (int, float) or type(y) not in (int, float) or not math.isfinite(x) or not math.isfinite(y):
        return None
    speed = math.hypot(x, y)
    return None if speed == 0 else (float(x), float(y), speed)


def historical_weather_text(inputs: Any) -> str:
    """Describe the immutable result input, never the latest Module-1 weather."""
    data = _mapping(inputs)
    vector = wind_vector(inputs)
    if data is None or vector is None:
        return "计算采用气象：记录不完整"
    x, y, speed = vector
    downwind_deg = math.degrees(math.atan2(x, y)) % 360.0
    from_deg = (downwind_deg + 180.0) % 360.0
    stability = data.get("stability_class")
    suffix = f"，稳定度{stability}" if stability else ""
    return f"计算采用气象：来风方向 {from_deg:g}°，风速 {speed:g} m/s{suffix}"


def nearest_sample(samples: Iterable[Any], x_m: float, y_m: float) -> tuple[Any, float] | None:
    if not all(type(value) in (int, float) and math.isfinite(value) for value in (x_m, y_m)):
        return None
    rows = tuple(samples)
    if not rows:
        return None
    sample = min(rows, key=lambda item: math.hypot(item.x_m - x_m, item.y_m - y_m))
    return sample, math.hypot(sample.x_m - x_m, sample.y_m - y_m)


def result_layer(display_id: str, metric: str) -> tuple[str, str]:
    if display_id == "D31": return "H₂S浓度采样", "plasma"
    if display_id == "D34": return "可燃范围识别", "Reds"
    if display_id == "D5I": return "个人风险采样", "viridis"
    if display_id == "D4" and metric in ("jet_fire", "fireball"): return "热辐射采样", "inferno"
    if display_id == "D4" and metric == "vce": return "爆炸超压采样", "magma"
    return "结果采样", "viridis"


__all__ = [
    "CoordinateFrame", "crs_signature", "require_compatible_crs", "frame_from_binding",
    "wind_vector", "historical_weather_text", "nearest_sample", "result_layer",
]
