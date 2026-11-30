import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from leak_risk_desktop.weather_batch import WeatherCombination, prepare_case
from modules.module3_dispersion.degadis.executable_locator import diagnostic_resource_paths
from modules.module3_dispersion.degadis.parser import parse_b9_listing
from modules.module3_dispersion.degadis.project_input import DiagnosticProjectInput
from modules.module3_dispersion.degadis.project_service import (
    ER1_SHA256,
    ER2_SHA256,
    diagnostic_failure,
    run_project_diagnostic_case,
)
from modules.module3_dispersion.degadis.service import NativeCaseFiles, run_prepared_native_case
from modules.module3_dispersion.degadis.workspace import isolated_native_directory


ROOT = Path(__file__).resolve().parents[4]
ORIGINAL_HASH = "314f43db9a04e4bcb430dc484dd881662524eb3d63602731d7bd23271b63749e"
ORIGINAL_TASK = "a130fdf8b48f4899a06405489fcdfb12"


def test_275_degrees_5_ms_keeps_both_original_stations(tmp_path):
    package = ROOT / "05_软件发布版本" / "测试版" / "重气H2S风玫瑰风险验证_V229.wsrproject"
    with ZipFile(package) as archive:
        member, = (name for name in archive.namelist() if name.endswith(f"/{ORIGINAL_TASK}/request.json"))
        request = json.loads(archive.read(member))
    weather = WeatherCombination(
        wind_direction_deg=275, wind_speed_m_s=5, wind_speed_bin="5 m/s",
        stability_class=request["inputs"]["stability_class"], joint_probability=1,
        calm_flag=False, source_id="original",
    )
    project = DiagnosticProjectInput.from_dict(prepare_case(request, weather))
    resources = diagnostic_resource_paths()
    with isolated_native_directory(tmp_path) as work:
        fixed = run_project_diagnostic_case(
            project, native_input_path=tmp_path / "case.inp", artifact_root=tmp_path / "fixed",
            workspace_base=work, **resources,
        )
        initial = Path(fixed.coverage_attempts[0]["input_path"])
        assert hashlib.sha256(initial.read_bytes()).hexdigest() == ORIGINAL_HASH
        official = run_prepared_native_case(
            NativeCaseFiles(
                case_stem="dgdiag1", input_file=initial,
                er1_file=Path(resources["er1_path"]), er2_file=Path(resources["er2_path"]),
                expected_sha256={"inp": ORIGINAL_HASH, "er1": ER1_SHA256, "er2": ER2_SHA256},
            ),
            executable_directory=resources["executable_directory"],
            artifact_root=tmp_path / "official", workspace_base=work,
        )

    assert official.errors[0].code == "degadis_profile_distance_not_increasing"
    assert fixed.status == "succeeded", diagnostic_failure(fixed)
    official_sr3 = Path(official.raw_artifact_paths["dgdiag1.Sr3"]).read_text(encoding="latin1")
    old_rows = [line for line in official_sr3.splitlines() if line[2:11].strip() == "394."]
    assert [(row[13:22].strip(), row[24:33].strip()) for row in old_rows] == [
        ("1.273E-02", "1.525E-02"), ("1.272E-02", "1.524E-02"),
    ]

    # Check the same .inp, before any coverage extension requested by the project.
    first_run = tmp_path / "fixed" / fixed.coverage_attempts[0]["run_id"]
    profile = parse_b9_listing(first_run / "dgdiag1.lis")
    sr3 = parse_b9_listing(first_run / "dgdiag1.Sr3")
    assert [row.raw_line for row in profile.rows] == [row.raw_line for row in sr3.rows]
    assert len(profile.rows) == 22
    original_lines = official_sr3.splitlines()
    for row in sr3.rows:
        assert row.raw_line[26:] == original_lines[row.native_line_number - 1][11:]
    paired = [row for row in profile.rows if 393.5 < row.distance_m < 394.5]
    assert len(paired) == 2
    assert [row.row_index for row in paired] == [20, 21]
    assert [row.native_tokens["distance_m"] for row in paired] == [
        "3.9365380622286619E+002", "3.9383277693342421E+002",
    ]
    assert [(row.distance_m, row.centerline_mole_fraction, row.mass_concentration_kg_m3) for row in paired] == [
        (393.65380622286619, 0.01273, 0.01525),
        (393.83277693342421, 0.01272, 0.01524),
    ]
    assert all(row.native_half_quantum["distance_m"] < 1e-12 for row in paired)
