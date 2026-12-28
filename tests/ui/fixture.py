"""Loopback-only desktop contract fixture. Does not import Core or use an installation."""
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import errno
import json
import mimetypes
import os
import random
import socket
from pathlib import Path
import threading
import tempfile
from urllib.parse import urlsplit, parse_qs, unquote

EXAMPLE = Path(tempfile.gettempdir()) / 'PAOE-Demo'
WORKSPACE = EXAMPLE / 'Workspace'
BOARD = Path(os.environ.get('BOARD_PLUGIN', Path(__file__).resolve().parents[2] / 'Core/obsidian/system-board'))
NOTES = """# 山谷来信 · 外景拍摄计划

第一天从北坡进入，先拍晨雾里的村庄，再顺河走到石桥。下午沿旧公路返回。

## 早晨的三个镜头

| 时间 | 位置 | 镜头 |
| --- | --- | --- |
| 06:10 | 北坡 | 远景，等待第一束光 |
| 06:45 | 村口 | 跟拍进村的邮差 |
| 07:20 | 石桥 | 固定机位，留出环境声 |

## 出发前

- [x] 确认北坡机位
- [ ] 补录桥下的水声

> 雨后石阶湿滑，桥头改用手持。

[查看路线](路线.md#北坡)

^scene-01
"""
STORY = """# 影像方向

## 2026-12-18T09:10:00+08:00 · 初稿

> 不用急着交代人物，先让人听见山里的声音。

开场保留 12 秒环境声。

^m-1
## 2026-12-20T13:00:00+08:00 · 勘景

沿河实走一遍，桥头有一处落差，需要调整脚架。

## 2026-12-21T10:30:00+08:00 · 镜头顺序

> 能不能把石桥挪到清晨？邮差过桥的时间更合适。

已改成第三个镜头。前一段从村口跟到桥边，声音不切断。

^m-2
"""
WORK = 'Works/山谷来信 · 外景拍摄计划.md'
PROJECT = '1101'
REF = PROJECT + '/' + WORK
OTHER = 'Works/声音采集表.md'
LATEST = NOTES.replace('07:20', '07:35').replace('手持。', '手持，等邮车开过再拍。')


def digest(text):
    return sha256(text.encode()).hexdigest()


def demo_people():
    specs = [
        ('S001','项目统筹','确认外景拍摄计划','核对北坡、村口与石桥的机位顺序。','doing',WORK),
        ('S002','摄影','复核清晨光线','等天气预报更新后确认日出时间。','waiting',WORK),
        ('S003','声音设计','录制河谷环境声','补录石桥水声和村口邮车的远近变化。','doing',OTHER),
        ('S004','剪辑','整理第一版粗剪','按镜头顺序同步现场录音。','doing',''),
        ('S005','文字编辑','校对展签与导览文字','核对作品年份和作者署名。','waiting','Works/展签校对清单.md'),
        ('S006','视觉设计','完成展览入口导视','比较两套版式在暗光下的辨识度。','doing',''),
    ]
    people=[]
    for i,(staff,role,title,plan,state,ref) in enumerate(specs):
        pid=PROJECT if i<4 else '1102'
        links=[]
        if i in (0,2,4):
            links.append(dict(home=specs[i+1][0],task='T1',kind='assign' if not i else 'wait'))
        task=dict(id='T1',title=title,state=state,plan=plan,waiting=plan if state=='waiting' else '',
                  present=ref,artifact_ref='',links=links,intent=dict(links=[],stages=[]))
        if ref:
            task['work']=pid+'/'+ref
        people.append(dict(pid=pid,id=staff,staff=staff,role=role,tasks=[task],focus='T1',error='',
                           presence='active' if i in (0,2,5) else 'sleeping'))
    return people


class Demo:
    """A disposable work and test transport. Mutations stay in this instance."""
    def __init__(self):
        self.html={}
        self.plugin_files={}
        self.plugins={}
        self.projects=[]
        self.people=demo_people()
        self.layout={}
        self.active='swiss-light'
        self.cat_rejection=''
        self.connections_by_home={}
        self.comments=[]
        self.messages=[dict(id='a',sender_id='S001',seq=1,body='先拍北坡日出，石桥可以留给第三个镜头。')]
        self.text=NOTES
        self.mutations=[]
        self.checkpoints=[]
        self.log=[]
        self.events=[]
        self.joined=threading.Condition()
        self.closed=False
        self.readonly=False
        self.live=0
        self.connections=0
        self.services=[dict(key=k,title=t,running=r,background=False,detail='') for k,t,r in [
            ('watch','文件观察',True),('mint','Mint 提醒',True),('cat','CAT 圆桌',True),('dot','Dot 云桥',False)]]

    def state(self):
        return dict(ok=True,initialized=bool(self.projects),default_root=str(WORKSPACE),
                    system_root=str(WORKSPACE / 'System'),data_root=str(WORKSPACE / 'Data'),
                    hosts={},projects=self.projects,services=self.services)

    def add(self,p):
        pid=str(1101+len(self.projects))
        self.projects.append(dict(**p,id=pid,homes=[h['id'] for h in self.people if h['pid']==pid]))

    def notify(self,name,body):
        with self.joined:
            self.events.append((name,body))
            self.joined.notify_all()

    def stream(self,handler):
        handler.send_response(200)
        handler.send_header('Content-Type','text/event-stream')
        handler.end_headers()
        with self.joined:
            self.live+=1
            self.connections+=1
            pos=len(self.events)
        try:
            while True:
                with self.joined:
                    self.joined.wait_for(lambda:self.closed or len(self.events)>pos)
                    if self.closed:return
                    name,value=self.events[pos]
                    pos+=1
                if name=='disconnect':return
                handler.wfile.write(('event: '+name+'\ndata: '+json.dumps(value)+'\n\n').encode())
                handler.wfile.flush()
        except (ConnectionError,OSError):
            pass  # The test client deliberately closes the event stream.
        finally:
            with self.joined:self.live-=1

    def rpc(self,op,v):
        if op=='snapshot':
            return dict(people=self.people,roots={p['id']:p['path'] for p in self.projects},layout=self.layout,errors={})
        if op=='presence':return {}
        if op=='place':
            dock=v.get('dock') is True and v['id'].startswith('work:')
            self.layout[v['id']].update(x=v['x'],y=v['y'],fixed=not dock)
        if op=='measure':
            for row in v:
                pos=self.layout.setdefault(row['id'],dict(x=row['x'],y=row['y'],fixed=False))
                pos.update({key:row[key] for key in ('width','height','label','links')})
        if op in ('measure','place','layout'):return self.layout
        if op=='member':return '# 我的待办'
        if op=='preview':
            if v['ref'].startswith('https:'):return dict(kind='url',url=v['ref'])
            ref=unquote(urlsplit(v['ref']).path.rsplit('/', 1)[-1])
            text=self.text
            if ref.endswith('.html'):text='<html lang="zh"><meta charset="utf-8"><title>声音地图</title><h2>沿街听一遍</h2><p>从南门步行到石桥，依次听见路口的车铃、树下的鸟鸣和桥边的流水。</p></html>'
            if ref in self.html:text=self.html[ref]
            if '意图' in ref:text=STORY
            if '路线' in ref:text='# 路线\n\n## 北坡\n\n从南门出发。'
            return dict(pid=v['pid'],kind=ref.rsplit('.',1)[-1].lower(),name='Works/'+ref,path=str(EXAMPLE/'Works'/ref),
                        url=(EXAMPLE/'Works'/ref).as_uri()+('#'+urlsplit(v['ref']).fragment if urlsplit(v['ref']).fragment else ''),text=text,version='v1',sha256=digest(text),mtime_ns=1,
                        active_collaborators=['S001'],anchor=v['ref'].partition('#')[2])
        if op=='intent':
            return [dict(staff=p['staff'],task=t['id'],title=t['title'],stages=[],comments=self.comments,
                         drafts=[dict(pid=PROJECT,name='Works/意图.md',url=(EXAMPLE/'Works/意图.md').as_uri())])
                    for p in self.people for t in p['tasks'] if
                    (v.get('task')==p['id']+'/'+t['id'] if v.get('task') else v['work']==t.get('work'))]
        if op=='history':return self.comments
        if op=='feedback':
            self.comments.append(dict(**v,at='2026-12-26T22:10:00+08:00'))
        if op in ('feedback','receipt','contact'):
            return dict(id=v['id'],deliveries=[dict(home='S001',state='delivered',alert='registered')])
        if op=='cat':
            if v['room']:
                assert v['room']=='r'
                return dict(messages=self.messages)
            return dict(rooms=[dict(id='r',title='拍摄准备',message_count=len(self.messages))])
        if op=='cat_post':
            self.messages.append(dict(id=v['id'],body=v['body'],seq=len(self.messages)+1,sender_id='human',
                                      reply_to=v.get('reply','')))
            return {}
        raise ValueError(op)

    def respond(self,path,query,data):
        self.log.append((path,data))
        if path=='plugins':return dict(plugins=list(self.plugins.values()))
        if path.startswith('plugins/'):
            _,key,route=path.split('/',2)
            if route=='toggle' and not self.readonly:
                self.plugins[key]['enabled']=data['enabled']
                return dict(plugins=list(self.plugins.values()),plugin=self.plugins[key])
            return self.plugin(key,route,query,data)
        if path=='health':return dict(readonly=self.readonly)
        if path=='rpc' and data['op']=='cat_post' and self.cat_rejection:
            return dict(ok=False,error='refused',error_code=self.cat_rejection)
        if path=='skins':
            return dict(active=self.active,skins=[json.loads(f.read_text('utf-8')) for f in (BOARD/'skins').glob('*/skin.json')])
        if path=='skins/active':self.active=data['id'];return dict(active=self.active)
        if path=='setup/state':return self.state()
        if path=='setup/pick':return dict(path=str(EXAMPLE/'山谷来信'))
        if path=='setup/init':
            for p in data['projects']:self.add(p)
            return dict(state=self.state())
        if path=='setup/project':
            self.add(data)
            return dict(project=self.projects[-1],state=self.state())
        if path=='setup/workstation':
            self.projects[0]['homes'].append(data['staff'])
            return dict(home=data['staff'])
        if path=='setup/wake':
            home=data['home']
            driver=data.get('driver','')
            current=self.connections_by_home.get(home,dict(state='unbound',driver='',reason='尚未连接此工位。'))
            if data['action']=='onboard_prompt':
                return dict(prompt=f"{driver} · {data['project_id']}/{home} · 请首次配置后自行维护。")
            repaired=[]
            if data['action']=='repair' and current.get('auto_repairable') and not self.readonly:
                current.update(state='ready',reason='',auto_repairable=False)
                repaired=['已恢复本地配置']
            return dict(items=[dict(project_id=data['project_id'],home=home,**current)],repaired=repaired)
        if path=='services':return dict(items=self.services)
        if path.startswith('services/'):
            _,key,mode=path.split('/')
            item=next(s for s in self.services if s['key']==key)
            if mode in ('start','stop'):item['running']=mode=='start'
            if 'background' in data:item['background']=data['background']
            self.notify('service',dict(items=self.services))
            return item
        if path=='rpc':return dict(value=self.rpc(data['op'],data['value']))
        if path=='highlight':return dict(nodes=[],note='')
        if path=='file/save':
            self.mutations.append(data)
            if data['base_sha256']!=digest(self.text):
                return dict(ok=False,error='conflict',current_text=self.text,current_sha256=digest(self.text))
            self.text=data['content']
            return dict(sha256=digest(self.text),mtime_ns=2)
        if path=='mint/reminders':
            return dict(home=query['home'],bound=False,stopped=False,mint_paused=None,deferred=[],sleep_mail_pending=[],
                        tasks=[dict(id='T1',title='核对镜头',waiting='',checkpoints=self.checkpoints,notify_after=[],source_refs=[])])
        if path=='mint/arm':self.checkpoints.append(dict(**data,armed=True));return {}
        if path=='mint/cancel':self.checkpoints.clear();return {}
        if path=='memory/search':
            if 'q' not in query:return dict(topics=[dict(file='Topics/回看.md',headings=['山谷外拍'])])
            return dict(results=[dict(file='Topics/回看.md',heading='山谷外拍',excerpt='清晨先到石桥')])
        if path=='memory/read':return dict(text='# 山谷外拍\n\n清晨先到石桥')
        if path=='methods':
            if 'id' in query or query['kind']=='registered':return dict(path='skills/test.md',body='拍摄前读分镜。')
            return dict(items=[dict(id='a',title='分镜检查',path='skills/test.md')])
        if path in ('shutdown','open'):return {}
        raise ValueError(path)


class FixtureServer(ThreadingHTTPServer):
    # Chromium can open six parallel connections while booting. Python
    # 3.11's default backlog of five can drop a script load during that burst.
    request_queue_size=socket.SOMAXCONN


def browser_server(handler):
    """Bind a loopback test origin in the RFC 6335 dynamic range.

    Port 0 can yield 6697 on this host. Fetch blocks that origin before
    any test runs. Bind directly so concurrent fixtures cannot race a probe.
    """
    ports = range(49152, 65536)
    first = random.randrange(len(ports))
    for offset in range(len(ports)):
        port = ports[(first + offset) % len(ports)]
        try:
            return FixtureServer(('127.0.0.1', port), handler)
        except OSError as exc:
            # Windows also returns WSAEACCES for individual reserved ports.
            # Keep the last OS error if no local port can be bound.
            unavailable = exc.errno == errno.EADDRINUSE or getattr(exc, 'winerror', None) == 10013
            if not unavailable or offset == len(ports)-1:
                raise


@contextmanager
def serve(demo):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass

        def result(self,value,status=200):
            body=json.dumps(value,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type','application/json; charset=utf-8')
            if self.path=='/api/auth/session' and status==200:
                self.send_header('Set-Cookie','demo=on; Path=/; HttpOnly; SameSite=Strict')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            url=urlsplit(self.path)
            if not url.path.startswith('/api/'):
                name=url.path.lstrip('/') or 'desktop/index.html'
                if name in demo.plugin_files and demo.plugins[name.split('/')[1]]['enabled']:
                    data=demo.plugin_files[name]
                elif name in RUNTIME and name.endswith(('.js','.mjs','.css','.html','.svg','.webp','.png')):
                    data=(BOARD/name).read_bytes()
                else:
                    return self.send_error(404)
                self.send_response(200)
                self.send_header('Content-Type',mimetypes.guess_type(name)[0])
                self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; object-src 'none'; frame-src 'self' blob:")
                self.send_header('Content-Length',str(len(data)))
                self.end_headers()
                return self.wfile.write(data)
            path=url.path[5:]
            data=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
            if path=='auth/session':
                if data['token']!='fixture':return self.result({'error':'unauthorized'},401)
                return self.result({'ok':True})
            if path!='health' and self.headers.get('Cookie')!='demo=on':
                return self.result({'error':'unauthorized'},401)
            if path=='events':return demo.stream(self)
            if path=='preview/html':
                query=dict(parse_qs(url.query))
                demo.log.append((path,query))
                note=demo.rpc('preview',dict(pid=query['pid'][0],ref=query['ref'][0]))
                if note['kind'] not in ('html','htm') or [note['version']]!=query.get('version'):
                    return self.send_error(404)
                raw=note['text'].encode('utf8')
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Security-Policy',"sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'")
                self.send_header('Content-Length',str(len(raw)))
                self.end_headers()
                return self.wfile.write(raw)
            try:
                result=demo.respond(path,dict(parse_qs(url.query)),data)
            except ValueError as e:
                return self.result(dict(ok=False,error=str(e)),400)
            self.result({'ok':True,**result},409 if result.get('error')=='conflict' else 200)
        do_POST=do_DELETE=do_GET

    manifest=BOARD/'runtime.txt'
    if not manifest.exists():manifest=Path(__file__).resolve().parents[2]/'Core/obsidian/system-board/runtime.txt'
    RUNTIME=set(manifest.read_text('utf-8').splitlines())
    with browser_server(Handler) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:'+str(server.server_port)
        finally:
            with demo.joined:
                demo.closed=True
                demo.joined.notify_all()
            server.shutdown()
            thread.join()
