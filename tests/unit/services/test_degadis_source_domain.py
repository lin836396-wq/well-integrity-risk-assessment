import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from services.degadis_source_domain import SourceHistory, load_source_history


ROOT = Path(__file__).resolve().parents[4]
CASE = ROOT / "04_计算与测试结果/192_重气站点距离精度验收/重庆48工况重气验收回读.wsrproject"


def test_srcpnt_branch_and_inclusive_geometry():
    src = SourceHistory(((2.5, 0.1), (35.4, 1.24), (33.48, 0.39)), "test")
    assert src.proves_absence(-60, 0, 1.5)
    assert src.proves_absence(10, 55, 1.5)
    assert not src.proves_absence(-35.4, 0, 1.24)  # equality counts as contact
    assert not src.proves_absence(0, 34, 1.2)  # the earlier, larger blanket reached this point
    assert not src.proves_absence(33.48, 60, 1.5)  # downwind query at this boundary
    assert not src.proves_absence(-60, 0, -1)


@pytest.fixture
def archived_case(tmp_path):
    with ZipFile(CASE) as z:
        req = next(n for n in z.namelist() if n.endswith("/e32d818bd7894357baad5ac797e0b25f/risk_request.json"))
        task = json.loads(z.read(req))["source_tasks"][0]
        prefix = req.rsplit("/", 2)[0] + "/" + task + "/"
        execution = json.loads(z.read(prefix + "result.json"))["payload"]["execution"]
        relative = "diagnostic_output/" + execution["run_id"] + "/"
        folder = tmp_path / relative
        folder.mkdir(parents=True)
        for ext in ("inp", "scl", "lis", "tr2"):
            name = "dgdiag1." + ext
            (folder / name).write_bytes(z.read(prefix + relative + name))
    return tmp_path, folder, execution


def test_saved_scl_geometry_and_tr2_agree(archived_case):
    root, _, execution = archived_case
    history = load_source_history(root, execution)
    assert history is not None
    assert len(history.radius_height_m) == 23
    assert max(r for r, _ in history.radius_height_m) == 35.3857
    assert max(h for _, h in history.radius_height_m) == 1.24198


@pytest.mark.parametrize("damage", ["missing", "transfer", "truncated", "different_input", "another_run"])
def test_missing_or_mismatched_evidence_never_supplies_zero(archived_case, damage):
    root, folder, execution = archived_case
    scl = folder / "dgdiag1.scl"
    if damage == "missing":
        scl.unlink()
    elif damage == "transfer":
        tr = folder / "dgdiag1.tr2"
        tr.write_bytes(tr.read_bytes().replace(b"35.38569", b"17.34569"))
    elif damage == "truncated":
        # Even if SCL and its listing agree, the independent TR2 count catches a removed row.
        blob = scl.read_bytes()
        line = next(l for l in blob.splitlines(keepends=True) if b"35.3857" in l)
        for p in (scl, folder / "dgdiag1.lis"):
            p.write_bytes(p.read_bytes().replace(line, b""))
    elif damage == "different_input":
        (folder / "dgdiag1.inp").write_bytes(b"other input")
    else:
        execution["run_id"] = "dgrun_" + "0" * 32
    assert load_source_history(root, execution) is None
