"""Read-only local-metre polygons. No repair, buffering or CRS guessing."""
from functools import lru_cache
import math
from .contracts import Contract, Real


class PopulationPolygon(Contract):
    exterior: tuple[tuple[Real, Real], ...]
    holes: tuple[tuple[tuple[Real, Real], ...], ...] = ()


@lru_cache(maxsize=64)
def _geometry(parts):
    from shapely.geometry import Polygon, MultiPolygon
    try:
        polygons = [Polygon(shell, holes) for shell, holes in parts]
        geom = MultiPolygon(polygons)
    except (ValueError, TypeError) as exc:
        raise ValueError('人口区域边界无效：顶点或孔洞不构成多边形，请到基础数据管理核对。') from exc
    if geom.is_empty or not geom.is_valid or not math.isfinite(geom.area) or geom.area <= 0:
        from shapely import is_valid_reason
        import re
        reason=is_valid_reason(geom);point=re.search(r'\[([^\]]+)\]',reason)
        location=''
        if point:
            try:location='（局部X/Y：'+', '.join(f'{float(v):.3f}' for v in point.group(1).split())+' m 附近）'
            except ValueError:pass
        raise ValueError('人口区域边界无效'+location+'：存在自交、重叠边、孔洞越界或零面积，请到基础数据管理核对；未自动修补。')
    return geom


def geometry(obj):
    if not obj.polygons:
        raise ValueError('缺少人口区域边界，无法按面积自动分配；可明确范围内目标人口后手动录入。')
    return _geometry(tuple((p.exterior, p.holes) for p in obj.polygons))


def coverage(grid, obj):
    from shapely.geometry import box
    geom = geometry(obj)
    area = geom.area
    covered = geom.intersection(box(grid.xmin, grid.ymin, grid.xmax, grid.ymax)).area
    # Only roundoff at the full-area boundary is clamped, never rescale cells.
    covered = min(area, max(0., covered))
    target = obj.total * covered / area
    return dict(area_m2=area, covered_area_m2=covered, target_people=target,
                outside_people=obj.total-target)


def area_cells(grid, obj):
    import numpy as np
    from shapely import box, intersection, area
    geom = geometry(obj)
    cells = grid.cells()
    coords = np.array([c[1:] for c in cells], dtype=float)
    areas = area(intersection(geom, box(coords[:,0], coords[:,2], coords[:,1], coords[:,3])))
    # Boundary-only intersections have area exactly zero, not a selected centre.
    return {c[0]:obj.total * float(a) / geom.area for c,a in zip(cells,areas) if a > 0}


def clear_geometry_cache():
    _geometry.cache_clear()
