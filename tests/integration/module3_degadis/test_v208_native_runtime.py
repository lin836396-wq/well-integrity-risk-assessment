"""Exercise the desktop calculation entry and original EPA 12260 listings."""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from leak_risk_desktop.trial_service import DEGADIS, TrialRuns, WorkspaceSession
from modules.module3_dispersion.degadis.comparison import compare_profiles
from modules.module3_dispersion.degadis.executable_locator import diagnostic_resource_paths
from modules.module3_dispersion.degadis.parser import DegadisParseError, parse_b9_listing
from modules.module3_dispersion.degadis.project_input import fixed_v01_heavy_diagnostic_input
from modules.module3_dispersion.degadis.runner import execute_process
from modules.module3_dispersion.degadis.service import NativeCaseFiles, run_prepared_native_case
from modules.module3_dispersion.degadis.workspace import isolated_native_directory


def desktop_run(project, averaging_time_s=10, **options):
    project.mkdir(exist_ok=True)
    workspace = project / 'workspace.json'
    if not workspace.exists():
        session = WorkspaceSession()
        session.create('诊断副本')
        session.save(workspace)
    inputs = fixed_v01_heavy_diagnostic_input().to_dict()
    inputs['averaging_time_s'] = averaging_time_s
    request = dict(kind='m3', model=DEGADIS, inputs=inputs, options=options)
    task = project / str(time.monotonic_ns())
    task.mkdir()
    result, views, extra = TrialRuns(workspace)._compute(request, task)
    assert result['run_status'] == 'succeeded'
    assert not views and not extra
    execution = result['payload']['execution']
    assert not Path(execution['execution_workspace']).exists()
    assert Path(execution['raw_artifact_paths']['dgdiag1.lis']).is_relative_to(task)
    return execution


@pytest.mark.parametrize('folder', ['plain','中文','with space','中文 with space'])
def test_desktop_project_paths_and_isolation(tmp_path, folder):
    project = tmp_path / folder
    previous = desktop_run(project)
    current = desktop_run(project, averaging_time_s=20)
    assert previous['run_id'] != current['run_id']
    assert previous['execution_workspace'] != current['execution_workspace']
    assert previous['parsed_profile']['rows'] != current['parsed_profile']['rows']
    # Run the official executables directly on the same generated input for 20 s.
    paths = diagnostic_resource_paths()
    import shutil
    with isolated_native_directory(project) as scratch:
        for suffix, source in [('inp', current['raw_artifact_paths']['dgdiag1.inp']),
                               ('er1', paths['er1_path']), ('er2', paths['er2_path'])]:
            shutil.copyfile(source, scratch / ('probe.' + suffix))
        for name in ('DEG1.exe', 'DEG2S.exe'):
            subprocess.run([Path(paths['executable_directory']) / name, 'probe'],
                           cwd=scratch, check=True, capture_output=True, timeout=30)
        listing = scratch / 'probe.lis'
        listing.write_bytes((scratch/'probe.scl').read_bytes() + (scratch/'probe.sr3').read_bytes())
        report = compare_profiles(parse_b9_listing(listing),
                                  parse_b9_listing(current['raw_artifact_paths']['dgdiag1.lis']))
        assert (report['profile_rows'], report['numeric_values_compared'], report['max_absolute_error']) == (33,324,0)


@pytest.mark.parametrize(('name','count'), [('ex2',96),('ex3',72)])
def test_isothermal_official_case(tmp_path, name, count):
    defaults = diagnostic_resource_paths()
    controls = Path(defaults['er1_path']).parent
    files = {'inp':controls/(name+'.INP'), 'er1':controls/'EXAMPLE.ER1','er2':controls/'EXAMPLE.ER2'}
    case = NativeCaseFiles(name, *files.values(),
                           {k:hashlib.sha256(v.read_bytes()).hexdigest() for k,v in files.items()})
    with isolated_native_directory(tmp_path) as scratch:
        result = run_prepared_native_case(case, executable_directory=defaults['executable_directory'],
                                          workspace_base=scratch, artifact_root=tmp_path/'官方结果')
    assert result.succeeded, result.errors
    reference = parse_b9_listing(controls / (name+'.lis'))
    actual = result.parsed_profile
    assert len(actual.rows) == count and 'gamma' not in actual.fields
    assert all(row.gamma is None for row in actual.rows)
    assert [r.raw_line for r in actual.rows] == [r.raw_line for r in reference.rows]
    assert compare_profiles(reference, actual)['max_absolute_error'] == 0
    # Independent token-to-column check on this isothermal format.
    for row in actual.rows:
        values = [float(token) for token in row.raw_line.split()]
        assert values == [getattr(row, field) for field in actual.fields if getattr(row, field) is not None]


def test_missing_control_is_actionable_then_retry(tmp_path):
    with pytest.raises(ValueError, match='缺少.*ER2.*不存在'):
        desktop_run(tmp_path, er2_path=str(tmp_path/'不存在.ER2'))
    assert desktop_run(tmp_path)['execution_status'] == 'succeeded'


@pytest.mark.parametrize('mode', ['timeout','cancel'])
def test_stop_live_process_and_retry(tmp_path, mode):
    started = time.monotonic()
    args = dict(cwd=tmp_path, stdout_path=tmp_path/'out', stderr_path=tmp_path/'err')
    child = [sys.executable, '-c', 'import time;time.sleep(15)']
    if mode == 'timeout':
        assert execute_process(child, timeout_seconds=0.4, **args)[1]
    else:
        with pytest.raises(InterruptedError):
            execute_process(child, timeout_seconds=10, cancel_check=lambda:time.monotonic()-started>0.35, **args)
    assert time.monotonic()-started < 10
    assert desktop_run(tmp_path)['execution_status'] == 'succeeded'


def test_malformed_and_repeated_native_headings(tmp_path):
    reference = Path(diagnostic_resource_paths()['er1_path']).with_name('ex2.lis')
    lines = reference.read_text(encoding='latin1').splitlines()
    index = next(i for i,line in enumerate(lines) if 'Distance' in line and 'Mole' in line)
    first = parse_b9_listing(reference).rows[0].raw_line
    start = lines.index(first)
    target = tmp_path/'result.lis'
    def write(content):
        target.write_text(chr(10).join(content), encoding='latin1')
    write(lines[:start+1]+lines[index:start]+lines[start+1:])
    assert len(parse_b9_listing(target).rows) == 96
    for changed in (lines[:start+3], [x.replace('(kg/m**3)','(g/m**3)') for x in lines],
                    lines[:start]+[first[:30]]+lines[start+1:]):
        write(changed)
        with pytest.raises(DegadisParseError):
            parse_b9_listing(target)


def test_reopening_project_keeps_native_result_bound_to_successful_task(tmp_path):
    project = tmp_path / '重气 归档核对'
    project.mkdir()
    workspace = project / 'workspace.json'
    session = WorkspaceSession()
    session.create('诊断结果重开')
    session.save(workspace)
    runs = TrialRuns(workspace)
    inputs = fixed_v01_heavy_diagnostic_input().to_dict()

    success = runs.submit('m3', DEGADIS, inputs, options={})
    runs.execute(success)
    _, state = runs.read(success)
    assert state['status'] == 'succeeded', state
    saved = runs.root / success / 'result.json'
    original = saved.read_bytes()
    execution = json.loads(original)['payload']['execution']
    listing = Path(execution['raw_artifact_paths']['dgdiag1.lis'])
    assert listing.resolve().is_relative_to(saved.parent.resolve())
    raw_profile = listing.read_bytes()

    # A later failure must not inherit the preceding successful listing.
    failed = runs.submit('m3', DEGADIS, inputs,
                         options={'er1_path': str(project / 'missing.er1')})
    runs.execute(failed)
    session.save(workspace)
    reopened = TrialRuns(workspace)
    tasks = {task: (request, state) for task, request, state in reopened.list()}
    assert set(tasks) == {success, failed}
    assert tasks[success][0]['task_id'] == success
    assert tasks[success][1]['status'] == 'succeeded'
    assert tasks[failed][0]['task_id'] == failed
    assert tasks[failed][1]['status'] == 'failed'
    assert not (reopened.root / failed / 'result.json').exists()
    assert not list((reopened.root / failed).rglob('*.lis'))
    assert saved.read_bytes() == original
    assert listing.read_bytes() == raw_profile
