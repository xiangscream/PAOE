"""A real Windows directory change -> SSE -> member drawer. Only synthetic Homes.

Run with --hold 90 to keep the old TODO unchanged for 90 seconds before focus.
The app-tools transport and receiver process are replaced at the fixture boundary.
"""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect
from live_desktop import Desktop, ROOT, shot

sys.path.insert(0,str(ROOT/'Core/tests/system-board'))
from test_activity import workspace, prompt, activity, save


def run(browser, folder, count, hold):
    backend = Desktop(ROOT/'Core',folder)
    root = folder/'synthetic'
    target = workspace(root)
    log, stop = activity.paths(target)
    backend.install = root/'.paos/installation.json'
    backend.env.update(PAOS_INSTALLATION_FILE=str(backend.install),CODEX_THREAD_ID='fixture-thread')
    os.environ['CODEX_THREAD_ID']='fixture-thread'
    ui = browser.new_page(viewport=dict(width=1440,height=900),locale='zh-CN')
    issues=[]
    ui.on('pageerror',lambda error:issues.append(str(error)))
    ui.on('console',lambda m:issues.append(m.text) if m.type=='error' else None)
    ui.set_default_timeout(6000)
    with backend.serving(readonly=True) as url:
        ui.route('**/*',lambda r:r.continue_() if r.request.url.startswith(url.split('#')[0]) else r.abort())
        ui.goto(url)
        ui.get_by_role('button',name='成员',exact=True).click()
        def row(who):
            return ui.locator('.member-row[data-member="'+who+'"] .member-activity')
        recent=row('S901')
        expect(recent).to_have_text('最近输入 · 暂无记录')
        expect(row('S902')).to_have_text('最近输入 · 未提供')
        before=(root/'项目 2101/Workstations/S901/TODO.md').read_bytes()
        samples=[]
        for i in range(count):
            start=time.perf_counter()
            assert 'reused' in prompt(str(i))
            at=next(r['at'] for r in activity._recent(log) if r['event']=='work_input')
            expect(recent).to_have_attribute('data-at',at)
            samples.append(round(1000*(time.perf_counter()-start),2))
            expect(recent).to_contain_text('本轮未关联')
        shot(ui,'activity-before')
        requests=[]
        ui.on('request',lambda r:requests.append(r.url.split('?')[0]) if r.resource_type in ('fetch','xhr') else None)
        # This period is the metric (absence of polling while the TODO is untouched).
        if hold:
            ui.wait_for_timeout(hold*1000)
        assert before==(root/'项目 2101/Workstations/S901/TODO.md').read_bytes()
        expect(recent).to_contain_text('本轮未关联')
        print(json.dumps(dict(samples_ms=samples,p95_ms=sorted(samples)[math.ceil(count*.95)-1],
                              untouched_seconds=hold,idle_requests=len(requests))),flush=True)
        assert not requests,requests[:4]
        assert sorted(samples)[math.ceil(count*.95)-1] <= 2000
        backend.cli('task','update','S901','copy','--focus','--plan','写第一段')
        expect(recent).to_contain_text('第四章 · 轻量版')
        data=backend.cli('task','activity','--project','2101')
        print(json.dumps(data,ensure_ascii=False),flush=True)
        for width,height in [(1440,900),(720,480),(390,730),(320,525)]:
            ui.set_viewport_size(dict(width=width,height=height))
            expect(recent).to_be_in_viewport()
            assert ui.locator('.member-list').evaluate('e=>e.scrollWidth<=e.clientWidth')
            shot(ui,'activity-'+str(width))
        # Close the first stream cleanly. A real EventSource reconnects after
        # one missed input. Only the fresh server snapshot can recover it.
        joins=[]
        def gap(route):
            joins.append(True)
            if len(joins)==1:
                route.fulfill(status=200,content_type='text/event-stream',body='retry: 1200\n\n')
            else:
                assert 'reused' in prompt('gap')
                route.continue_()
        ui.route('**/api/events',gap)
        ui.set_viewport_size(dict(width=1440,height=900))
        ui.reload()
        ui.get_by_role('button',name='成员',exact=True).click()
        expect(recent).to_contain_text('第四章 · 轻量版')
        expect(recent).to_contain_text('本轮未关联')
        assert len(joins)==2
        prompt('next')
        latest=next(r['at'] for r in activity._recent(log) if r['event']=='work_input')
        expect(recent).to_have_attribute('data-at',latest)
        expect(recent).to_contain_text('本轮未关联')
        stop.touch()
        expect(recent).to_contain_text('未提供')
        stop.unlink()
        expect(recent).to_contain_text('本轮未关联')
        save(root/'data/contact/native-targets.json',{'S901':dict(target,session_id='rebound')})
        expect(recent).to_contain_text('暂无记录')
        # Brand-new plugin paths: the first append below creates multiple
        # directories and must be visible without a page reload.
        profiles={'S911':dict(runtime='opencode',session_id='ses_demo'),
                  'S912':dict(runtime='dsh',session_id='dsh_demo',stop_file=str(stop))}
        save(root/'项目 2102/TEAM.md','## 当前成员\n### S911\n- Harness：OpenCode。\n- 成员状态：在队。\n- 职责：主笔（OpenCode）\n'
             '### S912\n- Harness：DSH。\n- 成员状态：在队。\n- 职责：校对（DSH）\n')
        save(root/'data/contact/native-targets.json',{
            **profiles,'S901':target, 'S902':dict(runtime='antigravity',session_id='fixture-other')})
        prompt('joint')
        expect(recent).to_contain_text('本轮未关联')
        for seat,profile in profiles.items():
            event=dict(project='2102',home=seat,runtime=profile['runtime'],session=profile['session_id'],input='demo')
            assert activity.context_input(backend.install,event)
            expect(row(seat)).to_contain_text('本轮未关联')
            var='DSH_SESSION_ID' if seat=='S912' else 'OPENCODE_SESSION_ID'
            backend.env.pop('CODEX_THREAD_ID',None)
            backend.env[var]=event['session']
            journal=root/'data/runtime'/(profile['runtime']+'-context')/seat/'events.jsonl'
            ids={'inputIds':['demo']} if seat=='S912' else {'input':'demo'}
            activity._append(journal,'request_checked',session=event['session'],**ids)
            backend.cli('task','update',seat,'copy','--focus','--plan','核对本项')
            del backend.env[var]
            expect(row(seat)).to_contain_text('copy')
        expect(row('S902')).to_contain_text('未提供')
        shot(ui,'activity-hosts')
        assert not list(root.rglob('*.sqlite3'))
        assert not issues,issues
        print('PASS real SSE, explicit focus, reconnect, next input, STOP, rebind, OpenCode/DSH first append; no SQLite files',flush=True)
        ui.close()


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('--count',type=int,default=30)
    args.add_argument('--hold',type=int,default=0)
    options=args.parse_args()
    with tempfile.TemporaryDirectory(prefix='activity-') as folder, sync_playwright() as pw, patch.dict(os.environ):
        browser=pw.chromium.launch()
        try:
            run(browser,Path(folder),options.count,options.hold)
        finally:
            browser.close()
