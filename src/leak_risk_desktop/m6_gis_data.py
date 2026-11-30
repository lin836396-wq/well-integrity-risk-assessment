"""M6 read-only spatial adapter. No M1 copies, migrations or solver calls."""
from dataclasses import dataclass
import math

from .m1_aggregate import AggregateRegionManager
from .m1_population import PopulationTargetManager
from .m6_spatial import CoordinateFrame, require_same_local_frame, wind_vector


@dataclass(frozen=True)
class SpatialContext:
    region_id: str
    version: int
    name: str
    crs: dict
    frame: CoordinateFrame
    map_path: object
    wells: tuple
    populations: tuple
    targets: tuple
    monitors: tuple
    quality: str
    map_source: str = ''

    def display_point(self, x, y, result_crs):
        """Identity placement only after the upstream local frame is verified."""
        require_same_local_frame(result_crs, self.crs)
        self.frame.local_to_pixel(x, y)  # finite-value validation in one place
        return x, y

    def read_raster(self):
        """Read the exact M1 image and reject a changed pixel geometry."""
        from matplotlib.image import imread
        raster = imread(self.map_path)
        if raster.ndim not in (2,3) or raster.shape[1] != self.frame.pixel_width or raster.shape[0] != self.frame.pixel_height:
            raise ValueError('底图像素尺寸与模块1标定记录不一致，不能叠加结果。')
        return raster


class M1SpatialReader:
    def __init__(self, session):
        self.session = session
        self.regions = AggregateRegionManager(session)

    def list_regions(self):
        return self.regions.list_regions()

    def load(self, ref):
        data = self.regions.get_region(ref)  # existing asset/hash verification
        aggregate = self.regions.loaded[(self.session.document.workspace_id, data.project.ref)]
        crs = data.coordinate.payload()
        require_same_local_frame(crs, crs)
        if not data.metadata.north_up:
            raise ValueError('区域底图未确认北向上，暂不能定位。')
        m = data.metadata
        frame = CoordinateFrame(m.pixel_width, m.pixel_height, 0., m.east_west_m, 0., m.north_south_m)
        from modules.module1_basic_data.contracts import WellRecord
        wells = tuple(WellRecord.model_validate(r.payload()) for r in aggregate.members if r.ref.kind == 'well_record')
        targets = PopulationTargetManager(self.session)
        from .m1_monitor import MonitorPointManager
        monitors = MonitorPointManager(self.session).list(aggregate.aggregate_id, aggregate.version)
        return SpatialContext(aggregate.aggregate_id, aggregate.version, aggregate.calibration.region_name,
                              crs, frame, data.map_path, wells,
                              targets.list_population(aggregate.aggregate_id, aggregate.version),
                              targets.list_targets(aggregate.aggregate_id, aggregate.version),
                              monitors,
                              aggregate.calibration.quality_origin,
                              ' · '.join(str(data.map_source.payload().get(k) or '') for k in ('title','locator')).strip(' ·'))


def dispersion_region_identity(request):
    """Read the saved map binding, including older tasks with an inline pair."""
    meta = request.get('metadata', {})
    records = meta.get('source_records', ())
    if not isinstance(records, (list, tuple)) or any(not isinstance(r, dict) for r in records):
        raise ValueError('扩散结果区域来源无效。')
    regions = [r for r in records if r.get('source_type') == 'm1_region_selection']
    if len(regions) > 1:
        raise ValueError('扩散结果没有唯一的区域来源。')

    def pair(region_id, version):
        if isinstance(version, str) and version.isascii() and version.isdecimal():
            version = int(version)
        if not isinstance(region_id, str) or not region_id.strip() or type(version) is not int or version < 1:
            raise ValueError('扩散结果区域来源无效。')
        return region_id, version

    explicit = None
    if meta.get('region_id') is not None or meta.get('region_version') is not None:
        explicit = pair(meta.get('region_id'), meta.get('region_version'))
    if regions:
        record = pair(regions[0].get('record_id'), regions[0].get('version'))
        if explicit is not None and explicit != record:
            raise ValueError('扩散任务登记的区域与来源记录不一致。')
        return record
    if explicit is None:
        raise ValueError('扩散结果没有唯一的区域来源。')
    return explicit


def source_point(request, context):
    """Only explicit M3 input source coordinates with a matching M1 reference.

    Other input variants remain unavailable until an explicit adapter is added.
    Wells and risk receptors are never silently substituted for leak sources.
    """
    if request.get('kind') != 'm3':
        return None
    try:
        region = dispersion_region_identity(request)
    except ValueError:
        return None
    if region != (context.region_id, context.version):
        return None
    inputs = request.get('inputs', {})
    x, y = inputs.get('source_x_m'), inputs.get('source_y_m')
    if any(type(v) not in (float, int) or not math.isfinite(v) for v in (x, y)):
        return None
    return context.display_point(x, y, inputs.get('coordinate_system'))


def source_wind(request, context):
    """Read actual local XY wind velocity only from a verified source request."""
    if source_point(request, context) is None:
        return None
    return wind_vector(request.get('inputs'))
