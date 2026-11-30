"""Run one existing steady and dynamic snapshot through the real UI worker."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from leak_risk_desktop.scenario_workspace import APP, STEADY, TRANSIENT
from leak_risk_desktop.trial_service import plain
from leak_risk_desktop.trial_workspace import TrialScenarioWorkspace
from leak_risk_desktop.trial_window import TrialMainWindow
from leak_risk_desktop.workspace import WorkspaceSession


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "04_计算与测试结果" / "110_计算进度与模块4紧凑表单_V0.1"


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def project_path(project, value):
    path=Path(value)
    return path if path.is_absolute() else project.parent/path


def protected(source):
    document=json.loads(source.read_text(encoding="utf-8"))
    files=[source,project_path(source,document["m1_database"])]
    for folder in (project_path(source,document["asset_root"]),source.with_suffix(".scenarios"),source.with_suffix(".internal_runs")):
        files.extend(item for item in folder.rglob("*") if item.is_file())
    return {str(item):digest(item) for item in files}


def clone(source, target_dir):
    target_dir.mkdir(parents=True,exist_ok=False)
    document=json.loads(source.read_text(encoding="utf-8"))
    shutil.copy2(project_path(source,document["m1_database"]),target_dir/source.with_suffix(".m1.sqlite").name)
    shutil.copytree(project_path(source,document["asset_root"]),target_dir/source.with_suffix(".assets").name)
    shutil.copytree(source.with_suffix(".scenarios"),target_dir/source.with_suffix(".scenarios").name)
    # Results deliberately stay out of this isolated calculation copy.  The
    # immutable source project remains the comparison baseline.
    document["result_refs"]=[]
    target=target_dir/source.name
    target.write_text(json.dumps(document,ensure_ascii=False,indent=2),encoding="utf-8")
    return target


def prepare_small_snapshot(project, model):
    """Use the existing scenario service to save a real, small test revision."""
    session=WorkspaceSession();session.open(project);api=TrialScenarioWorkspace(session)
    candidates=[item for _ref,item,error in api.items()
                if item and not error and item.kind=="scenario" and item.document.scenario.calculation_mode==model]
    source=max(candidates,key=lambda item:item.document.scenario.scenario_version)
    doc=api.copy(source.document);values=dict(doc.scenario.model_parameters.values)
    sx=float(values["source_x_m"]);sy=float(values["source_y_m"])
    values.update(
        domain_x_min_m=max(0.0,sx-100.0),domain_x_max_m=sx+100.0,
        domain_y_min_m=max(0.0,sy-100.0),domain_y_max_m=sy+100.0,
        grid_dx_m=20.0,grid_dy_m=20.0,
    )
    if model==TRANSIENT:
        values.update(release_start_time_s=0.0,release_end_time_s=45.0,
                      calculation_end_time_s=60.0,output_interval_s=10.0)
    doc=api.edit(doc,parameters=values,name=("进度验收小算例-"+("稳态" if model==STEADY else "动态")))
    report=APP.validate(doc.scenario).as_dict()
    for warning in report["warnings"]:
        if warning.get("requires_confirmation"):
            doc=api.confirm(doc,warning["code"],True)
    saved=api.persist(doc)
    snapshot=api.persist(doc,snapshot=True)
    return snapshot


def run_case(app, source, model, label):
    target=clone(source,OUTPUT/("run_"+label))
    prepared=prepare_small_snapshot(target,model)
    artifact=prepared.artifact_id
    window=TrialMainWindow();window.resize(1500,900)
    assert window.open_project(str(target));window.show();window.navigate(3);app.processEvents()
    page=window.trial_tasks
    index=-1
    for candidate in range(page.choice.count()):
        ref=page.choice.itemData(candidate)
        if getattr(ref,"artifact_id",None)==artifact:index=candidate;break
    assert index>=0
    page.choice.setCurrentIndex(index);app.processEvents()
    value_events=[]
    page.progress.valueChanged.connect(value_events.append)
    page.run_selected()
    assert not page.start.isEnabled()
    initial=page.progress.format()
    assert "正在准备输入" in initial
    page.grab().save(str(OUTPUT/f"06_{label}_启动后立即进度.png"))
    formats=[initial];states=[];switched=False;deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        app.processEvents()
        text=page.progress.format()
        if not formats or formats[-1]!=text:formats.append(text)
        rows=window.trial_runs().list()
        if rows:states.append(rows[0][2].get("status"))
        if not switched and 8<page.progress.value()<100:
            window.navigate(0);app.processEvents();window.navigate(3);app.processEvents();switched=True
        if rows and rows[0][2].get("status") not in ("queued","running"):
            app.processEvents();break
        time.sleep(.03)
    else:raise AssertionError(f"{label} 计算超时")
    if not switched:
        window.navigate(0);app.processEvents();window.navigate(3);app.processEvents();switched=True
    page.poll();app.processEvents()
    rows=window.trial_runs().list();task,request,state=rows[0]
    assert state["status"]=="succeeded",state
    assert page.progress.value()==100 and page.progress.format()=="100% · 计算完成"
    observed=[value for value in value_events if value>0]
    assert observed==sorted(observed),observed
    assert observed[-1]==100 and len(set(observed))>=8,observed
    expected=["正在准备输入","正在启动模型","正在执行计算","正在保存结果","正在核对结果完整性","已完成"]
    assert state["stage_history"]==expected
    new_payload=json.loads((window.trial_runs().root/task/"result.json").read_text(encoding="utf-8"))["payload"]
    # Independent direct call with exactly the immutable request verifies the
    # UI progress plumbing did not alter any physical input or result value.
    from modules.module2_scenario.model_adapters import build_execution_options
    from modules.module3_dispersion.router import route_module3
    if model==STEADY:
        from contracts.m3_input import M3InputSnapshot
        snapshot=M3InputSnapshot.model_validate(request["inputs"])
    else:
        from contracts.gaussian_transient_plume_input import GaussianTransientPlumeInputSnapshot
        snapshot=GaussianTransientPlumeInputSnapshot.model_validate(request["inputs"])
    direct=route_module3(model,snapshot,execution_options=build_execution_options(model,request["options"]))
    assert direct.run_status=="succeeded"
    old_payload=plain(direct.payload)
    volatile={"run_id","collection_id","started_at","finished_at","created_at","generated_at"}
    def physical(value):
        if isinstance(value,dict):return {key:physical(item) for key,item in value.items() if key not in volatile}
        if isinstance(value,list):return [physical(item) for item in value]
        return value
    payload_hash=lambda value:sha256(json.dumps(physical(value),ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()
    assert payload_hash(new_payload)==payload_hash(old_payload)
    page.grab().save(str(OUTPUT/f"07_{label}_完成进度.png"))
    result={
        "source":str(source),"copy":str(target),"model":model,"task":task,
        "progress_formats":formats,"polled_states":sorted(set(states)),
        "progress_values":observed,
        "stage_history":state["stage_history"],"result_progress":state.get("progress"),
        "payload_sha256":payload_hash(new_payload),"page_switch_checked":switched,
        "workspace_path_messages":[{"code":m.code,"text":m.text} for m in window.session.messages if "missing" in m.code.lower()],
    }
    window.confirm_unsaved=lambda:"discard";window.close();app.processEvents()
    return result


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    sources={
        "稳态":ROOT/"案例测试"/"测试稳态扩散-1.json",
        "动态":ROOT/"案例测试"/"测试动态扩散-1.json",
    }
    before={key:protected(path) for key,path in sources.items()}
    for old in (OUTPUT/"run_稳态",OUTPUT/"run_动态"):
        assert old.resolve().is_relative_to(OUTPUT.resolve())
        if old.exists():shutil.rmtree(old)
    os.environ["WELLSTATIONRISK_SETTINGS_DIR"]=str(OUTPUT/"run_settings")
    app=QApplication.instance() or QApplication([])
    report={
        "稳态":run_case(app,sources["稳态"],STEADY,"稳态"),
        "动态":run_case(app,sources["动态"],TRANSIENT,"动态"),
    }
    after={key:protected(path) for key,path in sources.items()}
    report["source_files_unchanged"]=before==after
    assert report["source_files_unchanged"]
    (OUTPUT/"真实计算进度验收.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":main()
