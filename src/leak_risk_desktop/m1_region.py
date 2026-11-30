"""Additive UI adapter for Module 1 regions, raster maps and station drafts.

All business records are written through the frozen Module1Service into the
workspace's M1 SQLite repository.  Map calibration metadata lives in a
versioned ``source_record``; this module does not create a parallel JSON store.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import tempfile
from . import SYSTEM_NAME
from typing import Iterator, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr, model_validator
from PySide6.QtGui import QImageReader

from modules.module1_basic_data import Module1Service, SQLiteRepository
from modules.module1_basic_data.contracts import (
    CoordinateSystem,
    ProjectRecord,
    RecordRef,
    RecordVersion,
    SourceRecord,
    WellRecord,
    canonical,
)
from modules.module1_basic_data.repositories import M1Error
from .workspace import WorkspaceError, WorkspaceSession


MAP_SCHEMA = "ui_region_map_v0.1"
CONTROL_WELL_NAME = "定位基准井站"
CoordinateType = Literal["CGCS2000", "WGS84", "GCJ-02", "other_uncertain"]


class M1UiError(ValueError):
    def __init__(self, code: str, field: str, message: str, action: str):
        self.code, self.field, self.message, self.suggested_action = code, field, message, action
        super().__init__(message)


class StrictModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, allow_inf_nan=False)


class MapMetadata(StrictModel):
    schema_version: Literal["ui_region_map_v0.1"] = MAP_SCHEMA
    asset_relative_path: StrictStr
    asset_sha256: StrictStr = Field(pattern=r"^[0-9a-f]{64}$")
    image_format: StrictStr
    pixel_width: StrictInt = Field(gt=0)
    pixel_height: StrictInt = Field(gt=0)
    east_west_m: StrictFloat = Field(gt=0)
    north_south_m: StrictFloat = Field(gt=0)
    north_up: Literal[True]
    coordinate_type: CoordinateType
    control_pixel_u: StrictFloat = Field(ge=0)
    control_pixel_v: StrictFloat = Field(ge=0)
    control_x_m: StrictFloat = Field(ge=0)
    control_y_m: StrictFloat = Field(ge=0)
    control_longitude_deg: StrictFloat = Field(ge=-180, le=180)
    control_latitude_deg: StrictFloat = Field(ge=-90, le=90)
    control_well_id: StrictStr | None = None
    view_scale: StrictFloat = Field(gt=0, default=1.0)
    view_center_u: StrictFloat | None = None
    view_center_v: StrictFloat | None = None

    @model_validator(mode="after")
    def bounds(self):
        if self.control_pixel_u > self.pixel_width or self.control_pixel_v > self.pixel_height:
            raise ValueError("control pixel outside image")
        x, y = pixel_to_local(
            self.control_pixel_u,
            self.control_pixel_v,
            self.pixel_width,
            self.pixel_height,
            self.east_west_m,
            self.north_south_m,
        )
        if abs(x - self.control_x_m) > 1e-9 or abs(y - self.control_y_m) > 1e-9:
            raise ValueError("control local coordinate mismatch")
        return self


class RegionInput(StrictModel):
    region_name: StrictStr
    image_path: StrictStr
    east_west_m: StrictFloat = Field(gt=0)
    north_south_m: StrictFloat = Field(gt=0)
    north_up: Literal[True]
    coordinate_type: CoordinateType
    control_pixel_u: StrictFloat = Field(ge=0)
    control_pixel_v: StrictFloat = Field(ge=0)
    control_longitude_deg: StrictFloat = Field(ge=-180, le=180)
    control_latitude_deg: StrictFloat = Field(ge=-90, le=90)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.region_name.strip() or not self.image_path.strip():
            raise ValueError("区块名称和底图路径不能为空")
        return self


class WellInput(StrictModel):
    well_name: StrictStr
    x_m: StrictFloat = Field(ge=0)
    y_m: StrictFloat = Field(ge=0)
    longitude_deg: StrictFloat | None = Field(default=None, ge=-180, le=180)
    latitude_deg: StrictFloat | None = Field(default=None, ge=-90, le=90)
    ground_elevation_m: StrictFloat | None = None
    location_accuracy_m: StrictFloat | None = Field(default=None, ge=0)
    surface_category_default: Literal["open_country", "urban"] | None = None

    @model_validator(mode="after")
    def pairs(self):
        if not self.well_name.strip():
            raise ValueError("井站名称不能为空")
        if (self.longitude_deg is None) != (self.latitude_deg is None):
            raise ValueError("经度和纬度必须同时填写或同时留空")
        return self


@dataclass(frozen=True)
class RegionData:
    project: RecordVersion
    coordinate: RecordVersion
    map_source: RecordVersion
    metadata: MapMetadata
    map_path: Path


@dataclass(frozen=True)
class ImageInfo:
    path: Path
    image_format: str
    width: int
    height: int
    sha256: str


def pixel_to_local(
    u: float,
    v: float,
    pixel_width: int,
    pixel_height: int,
    east_west_m: float,
    north_south_m: float,
) -> tuple[float, float]:
    values = (u, v, east_west_m, north_south_m)
    if any(type(value) not in (int, float) or isinstance(value, bool) for value in values):
        raise M1UiError("coordinate_type_error", "map", "像素和覆盖距离必须为有限数值", "检查标定数值。")
    if pixel_width <= 0 or pixel_height <= 0 or east_west_m <= 0 or north_south_m <= 0:
        raise M1UiError("calibration_invalid", "map", "图像尺寸和覆盖距离必须大于0", "重新输入东西、南北覆盖距离。")
    if not (0 <= u <= pixel_width and 0 <= v <= pixel_height):
        raise M1UiError("point_outside_image", "map", "点位不在原始图像范围内", "请在底图内点选。")
    return (float(u) / pixel_width * east_west_m, (pixel_height - float(v)) / pixel_height * north_south_m)


def local_to_pixel(
    x_m: float,
    y_m: float,
    pixel_width: int,
    pixel_height: int,
    east_west_m: float,
    north_south_m: float,
) -> tuple[float, float]:
    if not (0 <= x_m <= east_west_m and 0 <= y_m <= north_south_m):
        raise M1UiError("point_outside_region", "well.location", "井站超出当前区块覆盖范围", "在底图范围内重新点选。")
    return (x_m / east_west_m * pixel_width, pixel_height - y_m / north_south_m * pixel_height)


def inspect_image(path: str | Path) -> ImageInfo:
    source = Path(path).resolve()
    if not source.is_file():
        raise M1UiError("map_missing", "map.image", "底图文件不存在", "重新选择未移动的原始图片。")
    extension = source.suffix.lower().lstrip(".")
    if extension == "jpeg":
        extension = "jpg"
    allowed = {"png", "jpg", "bmp", "tif", "tiff"}
    supported = {bytes(value).decode("ascii").lower() for value in QImageReader.supportedImageFormats()}
    if extension not in allowed or extension not in supported:
        raise M1UiError("map_format_unsupported", "map.image", f"当前Qt环境不支持该底图格式：{source.suffix}", "优先使用PNG，或改用当前Qt支持的JPG/BMP/TIFF。")
    reader = QImageReader(str(source))
    reader.setDecideFormatFromContent(True)
    image = reader.read()
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        raise M1UiError("map_corrupt", "map.image", "底图无法解码或已损坏", "换用可正常打开的原始图片。")
    raw = source.read_bytes()
    return ImageInfo(source, extension, image.width(), image.height(), hashlib.sha256(raw).hexdigest())


def _metadata_notes(metadata: MapMetadata) -> str:
    return MAP_SCHEMA + "\n" + metadata.model_dump_json()


def _parse_metadata(notes: str | None) -> MapMetadata | None:
    if not notes or not notes.startswith(MAP_SCHEMA + "\n"):
        return None
    try:
        return MapMetadata.model_validate_json(notes.split("\n", 1)[1])
    except ValueError:
        return None


class M1RegionManager:
    """Thin UI adapter; the frozen service remains the only write authority."""

    def __init__(self, session: WorkspaceSession):
        self.session = session

    def ensure_storage(self) -> tuple[Path, Path]:
        document = self.session.document
        if document is None or self.session.path is None or self.session.saved is None:
            raise M1UiError("workspace_unsaved", "workspace", "请先保存项目工作区", "使用项目工作台的“保存工作区”。")
        database = Path(document.m1_database) if document.m1_database else self.session.path.with_suffix(".m1.sqlite")
        assets = Path(document.asset_root) if document.asset_root else self.session.path.with_name(self.session.path.stem + ".assets")
        database, assets = database.resolve(), assets.resolve()
        if document.m1_database is None or document.asset_root is None:
            self.session.revise(m1_database=str(database), asset_root=str(assets))
            try:
                self.session.save()
            except WorkspaceError as error:
                raise M1UiError(error.code, "workspace", error.message, "解决工作区写入问题后重试。") from error
        try:
            assets.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise M1UiError("asset_write_failed", "map.image", str(error), "选择可写的项目资产目录。") from error
        return database, assets

    @contextmanager
    def _service(self) -> Iterator[Module1Service]:
        database, assets = self.ensure_storage()
        try:
            service = Module1Service(SQLiteRepository(database), asset_root=assets)
        except M1Error as error:
            raise M1UiError(error.code, error.field, str(error), "检查项目基础资料存储和版本。") from error
        try:
            yield service
        finally:
            service.repository.close()

    @staticmethod
    def _records(service: Module1Service, kind: str) -> tuple[RecordVersion, ...]:
        rows = service.repository.db.execute(
            "SELECT document FROM records WHERE kind=? ORDER BY id,version DESC", (kind,)
        ).fetchall()
        latest: dict[str, RecordVersion] = {}
        for (document,) in rows:
            record = RecordVersion.model_validate_json(document)
            latest.setdefault(record.ref.record_id, record)
        return tuple(sorted(latest.values(), key=lambda item: item.ref.record_id))

    @staticmethod
    def _record(service: Module1Service, ref: RecordRef) -> RecordVersion:
        try:
            return service.get_version(ref)
        except M1Error as error:
            raise M1UiError(error.code, error.field, str(error), "重新选择未撤回的精确资料版本。") from error

    @staticmethod
    def _dependency(record: RecordVersion, kind: str) -> RecordRef:
        matches = [ref for ref in record.selected_record_versions if ref.kind == kind]
        if len(matches) != 1:
            raise M1UiError("region_binding_invalid", kind, "区块资料绑定不完整或不唯一", "在资料状态/高级信息中核对版本绑定。")
        return matches[0]

    def list_regions(self) -> tuple[tuple[RecordRef, str, str], ...]:
        with self._service() as service:
            result = []
            for record in self._records(service, "project_record"):
                try:
                    project = ProjectRecord.model_validate(record.payload())
                except ValueError:
                    continue
                result.append((record.ref, project.project_name, record.lifecycle_status))
            return tuple(result)

    def get_region(self, ref: RecordRef) -> RegionData:
        with self._service() as service:
            project_record = self._record(service, RecordRef.model_validate(ref))
            project = ProjectRecord.model_validate(project_record.payload())
            coordinate_record = self._record(service, self._dependency(project_record, "coordinate_system"))
            coordinate = CoordinateSystem.model_validate(coordinate_record.payload())
            if project.primary_coordinate_system_id != coordinate.coordinate_system_id:
                raise M1UiError("coordinate_mismatch", "region.coordinate", "区块与局部坐标系不匹配", "核对已绑定版本。")
            sources = [
                self._record(service, source_ref)
                for source_ref in project_record.selected_record_versions
                if source_ref.kind == "source_record"
            ]
            candidates = [(source, _parse_metadata(SourceRecord.model_validate(source.payload()).notes)) for source in sources]
            mapped = [(source, metadata) for source, metadata in candidates if metadata is not None]
            if len(mapped) != 1:
                raise M1UiError("region_map_missing", "map", "区块没有唯一可回读的底图标定", "为该区块导入底图并完成单控制点标定。")
            source_record, metadata = mapped[0]
            assert metadata is not None
            _, assets = self.ensure_storage()
            path = (assets / metadata.asset_relative_path).resolve()
            if assets not in path.parents or not path.is_file():
                raise M1UiError("map_missing", "map.image", "项目内的底图资产缺失", "恢复原资产，不要用空白图代替。")
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != metadata.asset_sha256:
                raise M1UiError("map_changed", "map.image", "项目底图内容已变化", "恢复登记的原图或明确建立新版本。")
            return RegionData(project_record, coordinate_record, source_record, metadata, path)

    def list_wells(self, project_id: str) -> tuple[RecordVersion, ...]:
        with self._service() as service:
            rows = []
            for record in self._records(service, "well_record"):
                try:
                    well = WellRecord.model_validate(record.payload())
                except ValueError:
                    continue
                if well.project_id == project_id:
                    rows.append(record)
            return tuple(sorted(rows, key=lambda item: WellRecord.model_validate(item.payload()).well_name))

    @staticmethod
    def _copy_asset(source: Path, assets: Path, extension: str) -> tuple[str, str]:
        raw = source.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        folder = assets / "maps"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            destination = folder / f"{uuid4().hex}.{extension}"
            temp: Path | None = None
            with tempfile.NamedTemporaryFile(dir=folder, prefix=".map-", suffix=".tmp", delete=False) as handle:
                temp = Path(handle.name)
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            if temp.read_bytes() != raw:
                raise OSError("底图写入回读不一致")
            os.replace(temp, destination)
            temp = None
            if source.read_bytes() != raw or destination.read_bytes() != raw:
                raise OSError("原图或项目副本在导入期间变化")
            return destination.relative_to(assets).as_posix(), digest
        except OSError as error:
            raise M1UiError("asset_write_failed", "map.image", str(error), "检查项目资产目录的可写性和可用空间。") from error
        finally:
            if "temp" in locals() and temp is not None and temp.exists():
                temp.unlink()

    def create_region(self, value: RegionInput, *, actor: str = "ui-engineer") -> RegionData:
        value = RegionInput.model_validate(value)
        # The frozen repository permits a record to bind only exact, currently
        # published dependencies.  A new map source, coordinate system, project
        # and control station are all drafts at this point, while the UI is not
        # authorized to review/publish them.  Fail before copying an asset or
        # writing any partial record; do not create an unbound parallel graph.
        raise M1UiError(
            "draft_dependency_workflow_required",
            "region",
            "当前冻结模块1不能把同一批新建草稿绑定成区块、底图、坐标系和定位基准井站资料链",
            "需先批准模块1的草稿依赖/批量事务工作流；本页不会自动审核发布，也不会保存孤立记录。",
        )
        info = inspect_image(value.image_path)
        if not value.north_up:
            raise M1UiError("north_up_required", "map.north_up", "当前仅支持正北朝上的无旋转底图", "请换用已矫正为正北朝上的图片。")
        x_m, y_m = pixel_to_local(value.control_pixel_u, value.control_pixel_v, info.width, info.height, value.east_west_m, value.north_south_m)
        database, assets = self.ensure_storage()
        relative, asset_sha = self._copy_asset(info.path, assets, info.image_format)
        if asset_sha != info.sha256:
            raise M1UiError("map_changed", "map.image", "底图导入期间变化", "重新选择原始图片。")
        with self._service() as service:
            try:
                asset_id, registered_sha = service.register_source_asset(relative)
                if registered_sha != asset_sha:
                    raise M1UiError("asset_readback_failed", "map.image", "底图登记指纹不一致", "停止使用该副本并重试。")
                metadata = MapMetadata(
                    asset_relative_path=relative,
                    asset_sha256=asset_sha,
                    image_format=info.image_format,
                    pixel_width=info.width,
                    pixel_height=info.height,
                    east_west_m=value.east_west_m,
                    north_south_m=value.north_south_m,
                    north_up=True,
                    coordinate_type=value.coordinate_type,
                    control_pixel_u=value.control_pixel_u,
                    control_pixel_v=value.control_pixel_v,
                    control_x_m=x_m,
                    control_y_m=y_m,
                    control_longitude_deg=value.control_longitude_deg,
                    control_latitude_deg=value.control_latitude_deg,
                )
                source = service.create_draft(
                    "source_record",
                    {
                        "source_type": "map",
                        "title": f"{value.region_name}平面定位底图",
                        "locator": relative,
                        "file_asset_id": asset_id,
                        "sha256": asset_sha,
                        "approval_status": "draft",
                        "quality_origin": "engineering_observed",
                        "notes": _metadata_notes(metadata),
                    },
                    actor=actor,
                    change_reason="新建区块底图标定草稿",
                )
                coordinate = service.create_draft(
                    "coordinate_system",
                    {
                        "coordinate_system_name": f"{value.region_name}局部XY",
                        "crs_type": "local_cartesian",
                        "length_unit": "m",
                        "origin_description": "底图左下角(0,0)，X向东，Y向北",
                        "x_axis_direction": "正东",
                        "y_axis_direction": "正北",
                        "north_azimuth_deg": 0.0,
                        "transform_method": "single_control_point_visual_calibration",
                        "transform_version": MAP_SCHEMA,
                    },
                    actor=actor,
                    change_reason="建立局部米制坐标草稿",
                    dependencies=(source.ref,),
                )
                project = service.create_draft(
                    "project_record",
                    {
                        "project_name": value.region_name,
                        "project_description": SYSTEM_NAME+"评价区块",
                        "primary_coordinate_system_id": coordinate.ref.record_id,
                        "source_record_ids": [source.ref.record_id],
                    },
                    actor=actor,
                    change_reason="新建评价区域草稿",
                    dependencies=(source.ref, coordinate.ref),
                )
                control = service.create_draft(
                    "well_record",
                    {
                        "project_id": project.ref.record_id,
                        "well_name": CONTROL_WELL_NAME,
                        "coordinate_system_id": coordinate.ref.record_id,
                        "coordinate_system_version": str(coordinate.ref.version),
                        "x_m": x_m,
                        "y_m": y_m,
                        "longitude_deg": value.control_longitude_deg,
                        "latitude_deg": value.control_latitude_deg,
                        "source_record_ids": [source.ref.record_id],
                    },
                    actor=actor,
                    change_reason="建立定位基准井站草稿",
                    dependencies=(source.ref, coordinate.ref, project.ref),
                )
                metadata = metadata.model_copy(update={"control_well_id": control.ref.record_id})
                source = service.update_draft(
                    source.ref,
                    {"notes": _metadata_notes(metadata)},
                    expected_etag=source.etag,
                    actor=actor,
                    change_reason="绑定唯一定位基准井站",
                )
            except (M1Error, ValueError) as error:
                if isinstance(error, M1UiError):
                    raise
                raise M1UiError(getattr(error, "code", "m1_write_failed"), getattr(error, "field", "region"), str(error), "修正对应字段后重试；不会改写已发布版本。") from error
        return self.get_region(project.ref)

    def update_region(self, ref: RecordRef, value: RegionInput, *, actor: str = "ui-engineer") -> RegionData:
        value = RegionInput.model_validate(value)
        region = self.get_region(ref)
        info = inspect_image(value.image_path)
        if any(record.lifecycle_status != "draft" for record in (region.map_source, region.coordinate, region.project)):
            raise M1UiError(
                "immutable_version",
                "region",
                "已发布或已进入版本链的区块不能在本页原地修改",
                "使用模块1审核/版本流程建立新版本；本页不绕过冻结生命周期。",
            )
        if not value.north_up:
            raise M1UiError("north_up_required", "map.north_up", "当前仅支持正北朝上的无旋转底图", "请换用正北朝上的图片。")
        x_m, y_m = pixel_to_local(value.control_pixel_u, value.control_pixel_v, info.width, info.height, value.east_west_m, value.north_south_m)
        _, assets = self.ensure_storage()
        source_payload = SourceRecord.model_validate(region.map_source.payload())
        relative = region.metadata.asset_relative_path
        asset_sha = region.metadata.asset_sha256
        file_asset_id = source_payload.file_asset_id
        if info.sha256 != asset_sha or info.path != region.map_path:
            relative, asset_sha = self._copy_asset(info.path, assets, info.image_format)
            with self._service() as service:
                file_asset_id, registered_sha = service.register_source_asset(relative)
            if registered_sha != asset_sha:
                raise M1UiError("asset_readback_failed", "map.image", "新底图登记指纹不一致", "重新导入原始图片。")
        metadata = MapMetadata(
            asset_relative_path=relative,
            asset_sha256=asset_sha,
            image_format=info.image_format,
            pixel_width=info.width,
            pixel_height=info.height,
            east_west_m=value.east_west_m,
            north_south_m=value.north_south_m,
            north_up=True,
            coordinate_type=value.coordinate_type,
            control_pixel_u=value.control_pixel_u,
            control_pixel_v=value.control_pixel_v,
            control_x_m=x_m,
            control_y_m=y_m,
            control_longitude_deg=value.control_longitude_deg,
            control_latitude_deg=value.control_latitude_deg,
            control_well_id=region.metadata.control_well_id,
            view_scale=region.metadata.view_scale,
            view_center_u=region.metadata.view_center_u,
            view_center_v=region.metadata.view_center_v,
        )
        with self._service() as service:
            control = None
            if metadata.control_well_id:
                candidates = [record for record in self._records(service, "well_record") if record.ref.record_id == metadata.control_well_id]
                control = candidates[0] if candidates else None
            if control is None or control.lifecycle_status != "draft":
                raise M1UiError("immutable_version", "control_well", "定位基准井站不是可编辑草稿", "通过模块1版本流程修订，不得原地改写历史。")
            try:
                service.update_draft(
                    region.map_source.ref,
                    {
                        "title": f"{value.region_name}平面定位底图",
                        "locator": relative,
                        "file_asset_id": file_asset_id,
                        "sha256": asset_sha,
                        "notes": _metadata_notes(metadata),
                    },
                    expected_etag=region.map_source.etag,
                    actor=actor,
                    change_reason="修订区块底图标定草稿",
                )
                service.update_draft(
                    region.coordinate.ref,
                    {"coordinate_system_name": f"{value.region_name}局部XY"},
                    expected_etag=region.coordinate.etag,
                    actor=actor,
                    change_reason="同步区块名称",
                )
                service.update_draft(
                    region.project.ref,
                    {"project_name": value.region_name},
                    expected_etag=region.project.etag,
                    actor=actor,
                    change_reason="修订评价区域草稿",
                )
                service.update_draft(
                    control.ref,
                    {
                        "well_name": CONTROL_WELL_NAME,
                        "x_m": x_m,
                        "y_m": y_m,
                        "longitude_deg": value.control_longitude_deg,
                        "latitude_deg": value.control_latitude_deg,
                    },
                    expected_etag=control.etag,
                    actor=actor,
                    change_reason="同步定位基准井站点位",
                )
            except M1Error as error:
                raise M1UiError(error.code, error.field, str(error), "重新读取最新草稿后再保存。") from error
        return self.get_region(region.project.ref)

    def add_well(self, region_ref: RecordRef, value: WellInput, *, actor: str = "ui-engineer") -> RecordVersion:
        value = WellInput.model_validate(value)
        region = self.get_region(region_ref)
        if value.x_m > region.metadata.east_west_m or value.y_m > region.metadata.north_south_m:
            raise M1UiError("point_outside_region", "well.location", "井站超出当前区块覆盖范围", "请在底图范围内重新点选。")
        coordinate = CoordinateSystem.model_validate(region.coordinate.payload())
        project = ProjectRecord.model_validate(region.project.payload())
        data = value.model_dump(exclude_none=True)
        data.update(
            project_id=project.project_id,
            coordinate_system_id=coordinate.coordinate_system_id,
            coordinate_system_version=str(region.coordinate.ref.version),
            source_record_ids=[region.map_source.ref.record_id],
        )
        with self._service() as service:
            try:
                return service.create_draft(
                    "well_record",
                    data,
                    actor=actor,
                    change_reason="在区块底图中新增井站草稿",
                    dependencies=(region.map_source.ref, region.coordinate.ref, region.project.ref),
                )
            except (M1Error, ValueError) as error:
                raise M1UiError(getattr(error, "code", "m1_write_failed"), getattr(error, "field", "well"), str(error), "核对井站名称、点位、单位和当前区块。") from error

    def update_well(self, ref: RecordRef, value: WellInput, *, actor: str = "ui-engineer") -> RecordVersion:
        value = WellInput.model_validate(value)
        with self._service() as service:
            current = self._record(service, RecordRef.model_validate(ref))
            existing = WellRecord.model_validate(current.payload())
            regions = [item for item in self._records(service, "project_record") if item.ref.record_id == existing.project_id]
            if not regions:
                raise M1UiError("region_missing", "well.project_id", "井站对应区块不存在", "恢复原区块记录。")
            region = self.get_region(regions[0].ref)
            if value.x_m > region.metadata.east_west_m or value.y_m > region.metadata.north_south_m:
                raise M1UiError("point_outside_region", "well.location", "井站超出当前区块覆盖范围", "在底图范围内重新点选。")
            editable = current
            if current.lifecycle_status != "draft":
                editable = service.create_next_version(current.ref, actor=actor, change_reason="修订井站工程资料")
            updates = value.model_dump(exclude_none=False)
            try:
                return service.update_draft(
                    editable.ref,
                    updates,
                    expected_etag=editable.etag,
                    actor=actor,
                    change_reason="修订井站位置或工程属性",
                )
            except M1Error as error:
                raise M1UiError(error.code, error.field, str(error), "重新读取最新版本后再编辑。") from error

    def delete_well(self, ref: RecordRef) -> None:
        with self._service() as service:
            record = self._record(service, RecordRef.model_validate(ref))
            references = service.list_downstream_references(record.ref)
        suffix = f"；已有{len(references)}个下游引用" if references else ""
        raise M1UiError(
            "well_delete_not_supported",
            "well.delete",
            "当前冻结模块1生命周期没有草稿删除公开接口" + suffix,
            "未保存的新井站可取消编辑；已持久化记录需待后续版本废止/归档合同。",
        )
