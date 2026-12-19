"""Portable, offline tests. All registrations and mail recipients are synthetic."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CORE = HERE.parents[1]
PLUGIN = CORE/'obsidian/paoe-board-readonly'
SOURCE = CORE/'code/personal-agent-os'
sys.path.insert(0,str(SOURCE/'scripts'))
from paos_installation import write_installation_descriptor
from paos_todo import render_todo, TASK_FIELDS

def save(file, content):
    file.parent.mkdir(parents=True,exist_ok=True)
    file.write_text(content if isinstance(content,str) else json.dumps(content),encoding='utf8')

def member(vault,pid,who,lead,other,title):
    task=dict(id='copy',title=title,state='doing',artifact_ref='Works/shot.png',
              source_refs=['assign:'+other+'/copy'] if lead else [])
    if 'present' in TASK_FIELDS:
        task.update(plan='检查原稿' if lead else '检查标点',present='Works/topic.md' if lead else '')
    todo=render_todo(home_kind='project_agent',home_id=who,project_id=pid,
                     objective='当前目标',next_action='只看本章',doing='阅读',
                     context_refs=['task:copy' if lead else 'task:other'],
                     tasks=[task,dict(id='other',title='第二项',state='doing')])
    save(vault/'Workstations'/who/'TODO.md',todo)

def fixture(root):
    root=root.resolve()
    data=root/'data'
    install=root/'.paos/installation.json'
    numbers=root/'numbers.json'
    save(numbers,{})
    write_installation_descriptor(install,source_root=str(SOURCE),data_root=str(data),
        library_roots_config=str(root/'lib.json'),rooter_home=str(root/'operator'),
        agent_numbers_config=str(numbers))
    os.environ.update(HOME=str(root),USERPROFILE=str(root),PAOS_INSTALLATION_FILE=str(install))
    for i in range(6):
        pid=str(2101+i)
        vault=root/('项目 '+pid)
        a,b='S9'+str(i)+'1','S9'+str(i)+'2'
        save(data/'project-registry/projects'/(pid+'.json'),dict(
            schema='paos-project-registry/v1',id=pid,root_path=str(vault),homes=[a,b],coordinator_home_id=a))
        save(vault/'TEAM.md','## 当前成员\n### '+a+'\n- 职责：主笔\n### '+b+'\n- 职责：校对\n')
        save(vault/'INDEX.md','# 测试课程\n## 当前主线\n- **'+a+'/copy** · 第四章\n')
        save(vault/'Works/topic.md','# 第四章\n\n轻量版\n')
        save(vault/'Works/shot.png','fixture')
        member(vault,pid,a,True,b,'第四章 · 轻量版')
        member(vault,pid,b,False,a,'校对目录')
        save(vault/'Works/show/pieces'/(a+'--copy--chapter.json'),dict(label='第四章',review=True,
             blocks=[dict(kind='link',text='看稿',ref='Works/topic.md')]))
        save(vault/'Works/show/pieces'/(b+'--other--side.json'),dict(label='范围待核',
             blocks=[dict(kind='text',text='仅作参考')]))
    return root

def verify(root):
    sys.path.insert(0,str(PLUGIN))
    from board_scope import resolve,link
    from read import snapshot,member as read_member
    from action import Action
    from review import publications,handle
    for i in range(6):
        pid=str(2101+i)
        vault=root/('项目 '+pid)
        data=snapshot(*resolve(vault))
        lines=data['report']['lines']
        assert data['report']['project']==pid and len(lines)==1, data
        lead=lines[0]
        peer=lead['links'][0]['member']
        assert lead['task']['id']==peer['id']=='copy'
        assert not peer['doing'] and lead['task']['doing']
        if 'present' in TASK_FIELDS:
            assert peer['plan']=='检查标点' and not peer['objective']
            assert lead['task']['plan']=='检查原稿' and lead['task']['objective']=='当前目标'
            assert lead['task']['present'].endswith('/topic.md')
            assert lead['task']['artifact'].endswith('/shot.png')
        else:
            assert not peer['plan']
        assert not link('Works/%2e%2e/TEAM.md',vault,present=True)
        assert link('Works/topic.md#第四章',vault,present=True)
        assert link('https://example.org/doc',vault,present=True)
        for ref in ['Works/../TEAM.md','javascript:void(0)','file:///tmp/x','../outside','Works/missing.md']:
            assert not link(ref,vault,present=True)
        action=Action(vault,pid)
        get=lambda:publications(action,'Works/show')
        chapter=get()['items'][0]
        assert chapter['task']=='copy' and chapter['review']
        # A title edit is harmless. A same-length change to the draft invalidates the old request.
        member(vault,pid,lead['owner'],True,lead['links'][0]['home'],'改名 '+pid)
        assert get()['items'][0]['reviewId']==chapter['reviewId']
        draft=vault/'Works/topic.md'
        stamp=draft.stat().st_mtime_ns
        save(draft,'# 第四章\n\n全量版\n')
        os.utime(draft,ns=(stamp,stamp))
        assert get()['items'][0]['reviewId']!=chapter['reviewId']
        # Only current-project registered authors are eligible. A foreign draft must never reach send.
        recipients,body=action.prepare(dict(op='send',kind='start',lead=lead['staff'],
                                            members=[lead['links'][0]['staff']],text='校对'))
        assert recipients==[lead['owner'],lead['links'][0]['home']] and body['project_id']==pid
        assert body['sender_kind']=='human'
        assert action.title.fullmatch(body['subject'])
        action.cli=lambda *a,**kw:sys.exit('unexpected CLI dispatch')
        request=dict(op='submit',id=chapter['reviewId'],decision='通过',note='',key=lead['staff']+'/copy/chapter')
        for reject in [lambda:handle(request,action,get),
                       lambda:action.prepare(dict(op='send',kind='start',lead=lead['staff'],
                                      members=[],text='invalid',sender_id='other')),
                       lambda:action.handle(dict(op='send-rooter',id='board-'+'0'*32)),
                       lambda:action.prepare(dict(op='send',kind='start',lead='S912' if i==0 else 'S901',members=[],text='other project')),
                       lambda:Action(vault,'2999'),lambda:resolve(root/'unregistered'),
                       lambda:read_member(action.project,vault,'S999'),
                       lambda:action.prepare(dict(op='send',kind='start',lead='S999',members=[],text='invalid')),
                       lambda:publications(action,'Works/../../other')]:
            try:
                reject()
            except (ValueError, FileNotFoundError):
                continue
            raise AssertionError('expected rejection')
    print('Fields:', 'per-task plan / present' if 'present' in TASK_FIELDS else 'legacy')
    print('PASS six isolated projects, same task IDs, folder/member/recipient isolation, stale approval')

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        verify(fixture(Path(tmp)))
