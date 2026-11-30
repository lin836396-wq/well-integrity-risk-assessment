"""Result-picker reuse must still notice changed or missing checked artifacts."""
from collections import OrderedDict
import os

from leak_risk_desktop.trial_service import TrialRuns, LANE, put, raw, sha


def test_result_list_reuses_unchanged_rows_and_rechecks_changes(tmp_path):
    runs=TrialRuns.__new__(TrialRuns)
    runs.root=tmp_path
    runs.owner='project-one'
    runs._list_row_cache=OrderedDict()
    task='a'*32
    folder=tmp_path/task
    folder.mkdir()
    payload={'kind':'m4','model':'vce','inputs':{},'options':{},'metadata':{}}
    request=dict(version=LANE,workspace_id=runs.owner,task_id=task,
                 created_at='2026-10-19T00:00:00+00:00',
                 content_sha256=sha(raw(payload)),**payload)
    put(folder/'request.json',request)
    put(folder/'binding.json',{'request_sha256':sha((folder/'request.json').read_bytes())})
    artifact=folder/'result.json'
    artifact.write_bytes(b'first result')
    put(folder/'state.json',{'status':'succeeded','files':{'result.json':sha(artifact.read_bytes())}})

    verified=[]
    original=runs.read
    def counted(name):
        verified.append(name)
        return original(name)
    runs.read=counted

    assert runs.list()[0][2]['status']=='succeeded'
    assert runs.list()[0][2]['status']=='succeeded'
    assert verified==[task]

    # A changed artifact invalidates the catalogue entry. Direct reads retain
    # the original full SHA-256 verification even after a cached list hit.
    old=artifact.stat().st_mtime_ns
    artifact.write_bytes(b'changed result')
    os.utime(artifact,ns=(old+1_000_000_000,old+1_000_000_000))
    assert runs.list()[0][2]['status']=='unavailable'
    assert len(verified)==2
    assert runs.read(task)[1]['status']=='unavailable'
    artifact.unlink()
    assert runs.list()[0][2]['status']=='unavailable'
