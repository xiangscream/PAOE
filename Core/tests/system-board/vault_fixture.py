"""Portable, offline tests. All registrations and mail recipients are synthetic."""
from pathlib import Path
import base64
import json
import os
import sys

CORE = Path(__file__).resolve().parents[2]
SOURCE = CORE/'code/paoe'
sys.path.insert(0,str(SOURCE/'scripts'))
from paos_installation import write_installation_descriptor
from paos_todo import render_todo, TASK_FIELDS

def board_assets(folder):
    """Read the packaged board, including nested host modules and default skin."""
    files = {f.relative_to(folder).as_posix(): f.read_text(encoding='utf8')
             for f in folder.rglob('*') if f.suffix in ('.js', '.css', '.json', '.svg')}
    files.update({f.relative_to(folder).as_posix(): base64.b64encode(f.read_bytes()).decode()
                  for base,pattern in [('portraits','*.webp'),('bongo','*.png')]
                  for f in (folder/'host'/base).rglob(pattern)})
    return files

def canvas_host(page, files):
    """Apply the real adapter: wire widths and textures come from skin.json, not just CSS."""
    page.evaluate("""files=>{
        window.load=name=>{const mod={};Function('module',files[name])(mod);return mod.exports}
        window.mountForTest=async (root,host,modules)=>{
            const app=load('host/adapter.js')(root,{
                ...host,asset:name=>files[name],
                texture:name=>name.endsWith('.svg')?'data:image/svg+xml,'+encodeURIComponent(files[name]):
                    'data:image/'+name.split('.').pop()+';base64,'+files[name],
                skins:()=>({active:'swiss-light',skins:[JSON.parse(files['skins/swiss-light/skin.json'])]})
            },{...modules,paths:load('host/paths.js'),dock:load('host/dock.js'),pixelCat:load('host/pixels.js'),keyboard:load('host/bongo.js'),icons:load('desktop/icons.js'),rooms:load('desktop/rooms.js'),mount:load('canvas.js')})
            await app.ready
            return app.board
        }
    }""",files)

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
