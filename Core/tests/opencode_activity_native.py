"""Opt-in Windows integration: local OpenCode V2, synthetic Home and loopback model.

Only native prompt admission is measured. No production account, session or inbox.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from opencode_context_native import (IsolatedHost, LocalModel, SOURCE, ThreadingHTTPServer,
                                     prepare_core, wait_for)


def check(executable, root, provider):
    provider.observed = []
    provider.change_original = False
    provider.stop_during_compaction = provider.model_pause = provider.cat_pause = None
    provider.cat_updates = []
    host = IsolatedHost(root, executable, provider.server_port)
    with host.serve() as version:
        sid = host.session('Activity fixture')['id']
        other = host.session('Unselected fixture')['id']
    installation, original, stop, todo, journal = prepare_core(root, sid, SOURCE)
    (original.parent/'TEAM.md').write_text("## 当前成员\n### S001\n- 成员状态：在队。\n- Harness：OpenCode。\n", 'utf8')
    provider.original = original
    host.settings['plugins'] = [{
        'package': (SOURCE/'adapters/opencode').as_posix(),
        'options': {'installation':str(installation), 'python':sys.executable,
                    'catUrl':f'http://127.0.0.1:{provider.server_port}',
                    'sessions': {sid:{'project':'3002','home':'S001','requiredSources':['input.md']}}},
    }]

    def cli(*args):
        cmd = [sys.executable,'-B','-X','utf8',str(SOURCE/'scripts/paos.py'),
               '--installation-file',str(installation),'--json','task',*args]
        env = {k:v for k,v in os.environ.items() if k not in ('CODEX_THREAD_ID','DSH_SESSION_ID')}
        env['OPENCODE_SESSION_ID'] = sid
        return json.loads(subprocess.check_output(cmd,env=env,timeout=20))

    def read():
        if not journal.exists():
            return []
        return [json.loads(line) for line in journal.read_text('utf8').splitlines()
                if '"work_input"' in line]

    def checked(mid):
        return any(row.get('action')=='request_checked' and row.get('input')==mid
                   for row in map(json.loads,journal.read_text('utf8').splitlines()))

    def focus():
        return cli('activity','--summary','--project','3002')['members'][0]

    with host.serve():
        host.submit(other,'OUTSIDE_FIXTURE')
        assert not read()
        first = time.perf_counter()
        mid = host.admit(sid,'SELECTED_FIXTURE')
        record = wait_for(read,bool,'admitted input')[0]
        elapsed = round((time.perf_counter()-first)*1000,1)
        assert sid not in json.dumps(record) and mid not in json.dumps(record) and 'SELECTED_FIXTURE' not in json.dumps(record)
        wait_for(lambda:host.transcript(sid),lambda rows:rows[0]['type']=='idle','model completed')
        assert cli('activity','--project','3002')['members'][0]['activity']=={'at':record['at'],'task':None}
        assert cli('update','S001','T-002','--focus','--plan','write back')['ok']
        seat = focus()
        assert seat['confirmed_task']=='T-002' and seat['last_input_at']==record['at'],seat
        host.call('POST',f'/api/session/{sid}/prompt',{'id':mid,'text':'SELECTED_FIXTURE'})
        assert len(read())==1
        # Hold a real V2 execution at the loopback provider. The next prompt
        # is admitted independently. The old turn must not claim its task.
        entered, release = threading.Event(), threading.Event()
        provider.model_pause = entered, release
        try:
            current = host.admit(sid,'NEW_ACTIVE_TURN_FIXTURE')
            assert entered.wait(8) and checked(current)
            wait_for(read,lambda rows:len(rows)==2,'second input')
            assert focus()['confirmed_task'] is None
            queued = host.admit(sid,'QUEUED_FIXTURE')
            latest = wait_for(read,lambda rows:len(rows)==3,'busy admission')[-1]
            assert not checked(queued)
            assert cli('update','S001','T-002','--focus','--plan','prior turn')['ok']
            before = focus()
            assert before['confirmed_task'] is None and before['last_input_at']==latest['at']
        finally:
            release.set()
        wait_for(lambda:checked(queued),bool,'model request from queued input')
        wait_for(lambda:host.transcript(sid),lambda rows:rows[0]['type']=='idle','queue drained')
        assert cli('update','S001','T-002','--focus','--plan','new turn')['ok']
        assert focus()['confirmed_task']=='T-002'
        stop.touch()
        host.submit(sid,'STOP_FIXTURE')
        assert len(read())==3
        assert cli('activity','--project','3002')['members'][0]['activity'] is None
    assert len(read())==3
    print(json.dumps(dict(version=version,admitted=3,seen=3,unselected=0,duplicates=0,
                           queued_old_claim=before['confirmed_task'],
                           stopped=0,focus='T-002',next_input_cleared=True,first_observed_ms=elapsed)))


if __name__=='__main__':
    with ThreadingHTTPServer(('127.0.0.1',0),LocalModel) as provider, tempfile.TemporaryDirectory() as tmp:
        threading.Thread(target=provider.serve_forever,daemon=True).start()
        try:
            check(sys.argv[1],Path(tmp),provider)
        finally:
            provider.shutdown()
