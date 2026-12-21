"""System view. Read each registered home once, reload only explicit file changes."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from urllib.parse import unquote, urlsplit
import layout

INSTALL = Path(os.environ.get('PAOS_INSTALLATION_FILE',Path.home()/'.paos/installation.json'))
SCRIPTS = Path(json.loads(INSTALL.read_text('utf-8-sig'))['source_root'])/'scripts'
sys.path.insert(0,str(SCRIPTS))
from paos_agent_numbers import load_numbers, resolve_numbers_path
from paos_contact import _team_role_summaries, load_native_targets
from paos_content import read_changes_db
from paos_installation import effective_data_root, load_installation_descriptor
from paos_presence import read_record
from paos_registry import ProjectRegistry
from paos_task_links import READ_ERRORS, present_target, split_target, waits
from paos_todo import parse_todo, split_present
from feedback import Feedback
from paos_workstation import posix_windows_drive_locator

FORMATS = {'.md','.txt','.html','.htm','.png','.jpg','.jpeg','.webp','.pdf','.mp4','.webm','.mp3','.wav'}
ERRORS = READ_ERRORS + (sqlite3.Error, KeyError, TypeError, subprocess.SubprocessError)
ROOTER = 'rooter-001'
RELOCATED = Path(__file__).with_name('legacy-links.json')


def local(value):
    return Path(posix_windows_drive_locator(str(value))).expanduser()


class Reader:
    def __init__(self, install=INSTALL):
        self.install = install
        self.cfg = load_installation_descriptor(install)
        self.registry = ProjectRegistry(install)
        self.data = effective_data_root(self.cfg)
        self.registration = self.data/'project-registry/projects'
        self.names = load_numbers(resolve_numbers_path(None, install, self.cfg))
        self.roots, self.people, self.files = {}, {}, {}
        self.errors = {}
        self.reads = []
        self.feedback = Feedback(self)

    def catalog(self):
        self.roots.clear()
        self.errors.clear()
        self.people.clear()
        self.files.clear()
        for file in sorted(self.registration.glob('*.json')):
            pid = file.stem
            if not pid.isdigit():
                continue
            try:
                record = self.registry.read_record(pid)
                root = local(record['root_path'])
                self.roots[pid] = root
                if not root.is_dir():
                    self.errors[pid] = '项目目录不可用'
                    continue
                roles = _team_role_summaries(root, set(record['homes']), self.names)
                for who in record['homes']:
                    self.add(pid, who, root/'Workstations'/who, roles.get(who,''))
            except ERRORS as exc:
                self.errors[pid] = str(exc)
        if self.cfg.get('rooter_home'):
            self.add('',ROOTER,local(self.cfg['rooter_home']),'系统统筹')

    def add(self,pid,who,path,role):
        if who in self.people:
            self.people[who]['error']='工位重复登记'
            self.files.pop(who,None)
            return
        self.people[who]=dict(pid=pid,id=who,staff=self.names.get(who,who),role=role,tasks=[])
        self.files[who]=path/'TODO.md'

    def text(self,who):
        path=self.files[who]
        if path.resolve()!=path.absolute():
            raise ValueError('工位路径经过重定向')
        raw=path.read_text('utf-8-sig')
        self.reads.append(who)
        doc=parse_todo(raw)
        kind='rooter' if who==ROOTER else 'project_agent'
        if (doc['home_kind'],doc['home_id'],doc['project_id'])!=(kind,who,self.people[who]['pid']):
            raise ValueError('任务表与登记身份不符')
        return raw,doc

    @staticmethod
    def work_id(pid: str, ref: str) -> str:
        """Keep decoded filenames distinct from URL query and chapter separators."""
        explicit,address=split_present(ref)
        if address.scheme=='https':
            return ref
        path=address.path.replace('%','%25').replace('#','%23').replace('?','%3F')
        return ((explicit or pid)+'/'+path+('?'+address.query if address.query else '')+
                ('#'+address.fragment if address.fragment else ''))

    def refresh(self,who):
        person=self.people[who]
        person.update(tasks=[],error='',focus='')
        try:
            _,doc=self.text(who)
            cur=doc['current']
            focused=[r[5:] for r in cur['context_refs'] if r.startswith('task:')]
            focus=focused[0] if len(focused)==1 else ''
            tasks=[]
            for t in doc['tasks']:
                if t['state'] in ('done','cancelled'):
                    continue
                links=[dict(home=h,task=k,kind='wait') for (h,k),_ in waits(t)]
                for ref in t['source_refs']:
                    if ref.startswith('assign:'):
                        h,k=split_target(ref[7:])
                        links.append(dict(home=h,task=k,kind='assign'))
                item={k:t[k] for k in ('id','title','state','waiting','plan','present','artifact_ref')}
                if focus==t['id']:
                    item['plan']=item['plan'] or cur['next_action']
                    item['waiting']=item['waiting'] or cur['waiting']
                if item['present']:
                    item['work']=self.work_id(person['pid'],item['present'])
                tasks.append(dict(item,links=links))
            person.update(tasks=tasks,focus=focus)
        except ERRORS as exc:
            person['error']=str(exc)

    def snapshot(self, changed: list[str] | None = None) -> dict:
        """Read registered summaries at startup. For later events reload named homes only."""
        self.reads=[]
        if changed is None:
            self.catalog()
            changed=list(self.files)
        for who in dict.fromkeys(changed):
            if who in self.files:
                self.refresh(who)
        targets=load_native_targets(self.data,installation_path=self.install) or {}
        with read_changes_db(self.data) as db:
            for who,person in self.people.items():
                target=targets.get(who) or targets.get(person['staff']) or {}
                state=read_record(db,who,target['session_id']) if target.get('session_id') else None
                person['presence']=state['state'] if state else 'unknown'
        return dict(people=list(self.people.values()),errors=self.errors,
                    roots={pid:str(root) for pid,root in self.roots.items()},
                    watch={who:str(f) for who,f in self.files.items()},
                    registration=str(self.registration),reads=self.reads,layout=layout.layout())

    def resolve(self,pid,ref,base=''):
        """Local documents stay under a registered Works root, including Markdown links."""
        url=urlsplit(ref)
        if url.scheme=='https' and url.hostname and not url.username and not url.password:
            return dict(kind='url',url=ref)
        if url.scheme=='project':
            target=present_target(self.install,pid,ref)
            if target['state']!='local':
                raise ValueError('目标项目或原件暂不可读')
            pid,url=split_present(ref)
            name=url.path
            if target['path']!=Path(name).as_posix():
                raise ValueError('不能读取重定向文件')
            base=''
        elif url.scheme not in ('','file') and not re.match(r'^[a-zA-Z]:[/\\]',ref):
            raise ValueError('不支持此链接类型')
        if url.netloc or ref.startswith(('//',chr(92)*2)):
            raise ValueError('不能打开网络共享路径')
        anchor=url.fragment
        if url.scheme!='project':
            name=unquote(url.path if len(url.scheme)!=1 else ref.partition('#')[0]).replace('\\','/')
        if url.scheme=='file' and os.name=='nt':
            name=name.lstrip('/')
        path=Path(name)
        if name.startswith('//'):
            raise ValueError('外部共享未登记')
        if path.is_absolute():
            matches=[p for p,r in self.roots.items() if path.is_relative_to(r/'Works')]
            if len(matches)!=1:
                raise ValueError('原件未能定位到唯一登记库')
            pid=matches[0]
        else:
            if pid not in self.roots:raise ValueError('缺少目标库登记')
            root=self.roots[pid]
            if base:
                path=(root/base).parent/path if name else root/base
            else:
                path=root/path
        if pid not in self.roots:
            raise ValueError('缺少目标库登记')
        root=self.roots[pid]
        clean=Path(os.path.abspath(path))
        if not clean.is_relative_to(root/'Works') or clean.resolve()!=clean or any(
                part.startswith('.') for part in clean.relative_to(root).parts):
            raise ValueError('原件超出已登记的 Works 范围')
        if clean.suffix.lower() not in FORMATS:
            raise ValueError('此格式暂不支持预览')
        return dict(kind=clean.suffix.lower()[1:],pid=pid,name=clean.relative_to(root).as_posix(),
                    path=str(clean),anchor=unquote(anchor),url=clean.as_uri()+('?'+url.query if url.query else '')+('#'+anchor if anchor else ''))

    def preview(self, req: dict) -> dict:
        """Resolve an explicit click. Never guess which link on a navigation page to follow."""
        doc=self.resolve(req['pid'],req['ref'],req.get('base',''))
        if doc['kind']=='url':
            return doc
        file=Path(doc['path'])
        if not file.is_file():
            # Only an operator-confirmed, exact old Works address can open a moved copy.
            links=json.loads(RELOCATED.read_text('utf-8-sig')) if RELOCATED.exists() else {}
            new=links.get(doc['pid']+'/'+doc['name'])
            if new:
                path=Path(new)
                if (not path.is_absolute() or new.startswith(('//',chr(92)*2))
                        or path.suffix.lower()!=file.suffix.lower() or not path.is_file() or path.resolve()!=path):
                    raise ValueError('迁移原件不可用，请复核旧版去向')
                suffix=doc['url'].removeprefix(file.as_uri())
                return dict(kind='relocated',pid=doc['pid'],name=doc['name'],
                            url=path.as_uri()+suffix,path=str(path))
            raise ValueError('原件暂不可读，请核对来源库及文件位置')
        doc['version']=self.feedback.version(file)
        if doc['kind'] in ('md','txt','html','htm'):
            content=file.read_bytes()
            doc['text']=content.decode('utf-8-sig')
            doc['seen']=hashlib.sha256(content).hexdigest()
        return doc

    def legacy(self,pid):
        # Read old records only on demand, including entries whose task has retired.
        root=self.roots[pid]
        cfg=root/'.obsidian/plugins/paoe-board-readonly/data.json'
        if not cfg.is_file():return []
        dirname=json.loads(cfg.read_text('utf-8-sig')).get('publications')
        if not dirname:return []
        folder=root/dirname
        if not folder.resolve().is_relative_to(root/'Works') or folder.resolve()!=folder or not folder.is_dir():
            raise ValueError('旧展示目录不可用')
        items=[]
        for sub in ('pieces','published'):
            for file in sorted((folder/sub).glob('*.json')):
                if file.resolve()!=file:raise ValueError('不能读取重定向文件')
                pieces=file.stem.split('--',2)
                if len(pieces)<2:continue
                item=json.loads(file.read_text('utf-8-sig'))
                item.update(home=pieces[0],task=pieces[1],piece=pieces[2] if len(pieces)>2 else '')
                items.append(item)
        return items

    def cat(self, room: str, post: dict | None = None) -> dict:
        """Read the existing room or send one explicit reply. Body stays off argv."""
        args=['read',room,'--after','0'] if room else ['list']
        if post:
            if not post['body'].strip() or not room:
                raise ValueError('请填写消息并指定原房间')
            args=['send',room,'--from','human','--body','-','--message-id',post['id'],'--no-notify']
            if post.get('reply'):
                args+=['--reply-to',post['reply']]
        p=subprocess.run([sys.executable,'-B','-X','utf8',str(SCRIPTS/'paos.py'),
                          '--installation-file',str(self.install),'--json','cat',*args],
                         input=post['body'] if post else None,capture_output=True,timeout=12,encoding='utf8')
        if p.returncode:
            raise ValueError(p.stderr.strip() or p.stdout.strip() or 'CAT 暂不可用')
        return json.loads(p.stdout)

    def request(self, op: str, value: object) -> object:
        """Route one UI operation. The worker reports failures with the same request ID."""
        if op=='snapshot':return self.snapshot(value)
        if op=='member':return self.text(value)[0]
        if op=='preview':return self.preview(value)
        if op=='contact':return self.feedback.contact(value)
        if op=='contact_status':return self.feedback.status(value['pid'],value)
        if op in ('contact_repair','contact_remind'):
            return self.feedback.repair(value['pid'],self.feedback.contact_row(value),op=='contact_remind')
        if op in ('feedback','history','receipt','resend','remind'):
            return self.feedback.handle(op,value)
        if op=='legacy':return self.legacy(value)
        if op=='cat':return self.cat(value)
        if op=='cat_post':return self.cat(value['room'],value)
        if op=='windows':
            folder=Path(__file__).with_name('legacy-windows')
            return [dict(name=f.stem,**json.loads(f.read_text('utf-8-sig')))
                    for f in sorted(folder.glob('*.json')) if f.resolve()==f]
        if op=='place':return layout.patch(move=(value['id'],value['x'],value['y']))
        if op=='measure':return layout.patch(measured=value)
        if op=='layout':return layout.layout()
        raise ValueError('未知画板操作')


if __name__=='__main__':
    reader=Reader()
    for line in sys.stdin:
        request=json.loads(line)
        try:
            result={'value':reader.request(request['op'],request.get('who'))}
        except ERRORS as exc:
            result={'error':str(exc)}
        print(json.dumps(dict(id=request['id'],**result),ensure_ascii=False),flush=True)
