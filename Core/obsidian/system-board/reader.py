"""System view. Read each registered home once, reload only explicit file changes."""
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from urllib.parse import unquote, urlsplit
# Embedded Python's ._pth omits the directory of the launched script.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout
from board_signals import BoardSignals

# The stdio worker gets one installation from Obsidian. An embedded desktop
# passes its own path to Reader; importing this module must not read a profile.
INSTALL = Path(os.environ['PAOS_INSTALLATION_FILE']) if __name__ == '__main__' else None
if INSTALL:
    sys.path.insert(0, str(Path(json.loads(INSTALL.read_text('utf-8-sig'))['source_root'])/'scripts'))
import paos_activity
import paos_work_guard
SCRIPTS = Path(paos_work_guard.__file__).resolve().parent
from paos_agent_numbers import load_numbers, resolve_numbers_path
from paos_contact import _team_role_summaries, load_native_targets
from paos_content import db_path, read_changes_db
from paos_cli_io import CliError
from paos_data_paths import contact_store_path
from paos_installation import effective_data_root, load_installation_descriptor
from paos_presence import read_record, session_states
from paos_registry import ProjectRegistry
from paos_task_links import READ_ERRORS, present_target, split_target, waits
from paos_todo import parse_todo, split_present
from feedback import Feedback
from paos_workstation import posix_windows_drive_locator

FORMATS = {'.md','.txt','.html','.htm','.png','.jpg','.jpeg','.webp','.pdf','.mp4','.webm','.mp3','.wav'}
ERRORS = READ_ERRORS + (sqlite3.Error, KeyError, TypeError, subprocess.SubprocessError, CliError)
ROOTER = 'rooter-001'
RELOCATED = Path(__file__).with_name('legacy-links.json')


def local(value):
    return Path(posix_windows_drive_locator(str(value))).expanduser()


class Reader:
    def __init__(self, install=None, *, readonly=False):
        install = install or Path(os.environ['PAOS_INSTALLATION_FILE'])
        self.install = install
        self.readonly = readonly
        self.cfg = load_installation_descriptor(install)
        self.registry = ProjectRegistry(install)
        self.data = effective_data_root(self.cfg)
        folder = self.data/'runtime/system-board' if readonly else layout.state_dir(self.data)
        self.layout_file = folder / 'layout.json'
        self.registration = self.data/'project-registry/projects'
        self.names = load_numbers(resolve_numbers_path(None, install, self.cfg))
        self.roots, self.people, self.files = {}, {}, {}
        self.errors = {}
        self.reads = []
        self.sessions = {}
        self.targets = {}
        self.signals = BoardSignals(self.data)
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
    def intent_entry(task: dict) -> dict:
        """Pure entry references only; no file read or stage database lookup."""
        links = [match[1].strip('<>') for match in re.finditer(
            r'\[意图稿\]\((<[^>]+>|[^)]+)\)', task.get('body') or '')]
        stages = [ref for ref in task.get('source_refs') or [] if str(ref).startswith('stage:')]
        return dict(links=links, stages=stages)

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
                item['intent']=self.intent_entry(t)
                if focus==t['id']:
                    item['plan']=item['plan'] or cur['next_action']
                    item['waiting']=item['waiting'] or cur['waiting']
                if item['present']:
                    item['work']=self.work_id(person['pid'],item['present'])
                tasks.append(dict(item,links=links))
            person.update(tasks=tasks,focus=focus)
        except ERRORS as exc:
            person['error']=str(exc)

    def bound_sessions(self) -> dict[str, str | None]:
        targets = load_native_targets(self.data, installation_path=self.install) or {}
        self.targets = {who: targets.get(who) or targets.get(p['staff']) or {}
                        for who, p in self.people.items()}
        return {who: target.get('session_id') for who, target in self.targets.items()}

    def presence_changes(self, rebound: bool) -> dict[str, str]:
        """Host events change visibility without editing the task, layout or activity history."""
        if rebound:
            self.sessions = self.bound_sessions()
        with read_changes_db(self.data) as db:
            latest = session_states(db, self.sessions)
        delta = {}
        for who, person in self.people.items():
            state = latest.get(who, 'unknown')
            if state != person.get('presence'):
                person['presence'] = delta[who] = state
        return delta

    def snapshot(self, changed: list[str] | None = None) -> dict:
        """Full refresh reconciles all homes. A TODO event refreshes only
        the named homes and invalidates presence for changed bindings.
        Session changes are delivered independently, without re-reading any TODO.
        """
        self.reads=[]
        full = changed is None
        if full:
            self.catalog()
        homes = list(self.files) if full else [who for who in dict.fromkeys(changed) if who in self.files]
        for who in homes:
            self.refresh(who)

        # Contact is one installation file. A rebind invalidates the old state
        # even when only a different person's TODO triggered this refresh.
        if full:
            self.presence_changes(True)
        else:
            sessions = self.bound_sessions()
            affected = set(homes)
            affected.update(who for who, sid in sessions.items() if sid != self.sessions.get(who))
            with read_changes_db(self.data) as db:
                for who in affected:
                    sid = sessions[who]
                    state = read_record(db, who, sid) if sid else None
                    self.people[who]['presence'] = state['state'] if state else 'unknown'
            self.sessions = sessions
        for who in homes if full else affected:
            p = self.people[who]
            recent = paos_activity.latest(who, self.targets.get(who), self.roots.get(p['pid']), self.data)
            p['activity'] = paos_activity.confirmed(recent, p['focus'], p['tasks'])
        snapshot=dict(people=list(self.people.values()),errors=self.errors,
                    roots={pid:str(root) for pid,root in self.roots.items()},
                    watch={who:str(f) for who,f in self.files.items()},
                    journal=str(db_path(self.data)),contacts=str(contact_store_path(self.install)),
                    registration=str(self.registration),reads=self.reads,layout=layout.layout(self.layout_file))
        if self.readonly:
            return snapshot
        try:
            self.signals.observe(snapshot, self.roots, changed=None if full else set(homes))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            # The signal log is a side record; it must not break the board read.
            snapshot['signal_error']=str(exc)
        return snapshot

    def resolve(self,pid,ref,base='', *, allow_directory=False):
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
        if (':' in name[len(path.drive):] or path.drive.startswith('\\\\')
                or (base and (Path(base).drive or Path(base).root or ':' in base))):
            raise ValueError('仅打开本库中的普通文件')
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
        if allow_directory and clean.is_dir():
            return dict(kind='directory', pid=pid, path=str(clean))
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
        if doc['kind'] in ('md','txt','html','htm'):
            meta = paos_work_guard.snapshot(file)
            meta.pop('bom')
            doc.update(meta, seen=meta['sha256'])
        else:
            # Binary previews remain streams; do not materialize the whole
            # movie just to identify the version shown in the drawer.
            import hashlib
            digest = hashlib.sha256()
            with file.open('rb') as stream:
                stat = os.fstat(stream.fileno())
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            doc.update(sha256=digest.hexdigest(), mtime_ns=stat.st_mtime_ns,
                       version=f'{stat.st_mtime_ns}-{stat.st_size}')
        doc['active_collaborators'] = self.signals.active_collaborators(file, self.roots, self.people, self.files)
        return doc

    def intent_sources(self,db,who,pid,task):
        """Follow the author's stage pointers in TODO order. Only Works text is readable."""
        for ref in task['source_refs']:
            if not ref.startswith('stage:'):
                continue
            row=db.execute("SELECT request,sources FROM stages WHERE home=? AND operation=? AND finished=1",
                           (who,ref[6:])).fetchone()
            if not row:
                continue
            stage=json.loads(row[0])
            if stage['task']!=task['id']:
                continue
            for path,info in json.loads(row[1]).items():
                if info['kind']!='intent' or Path(path).suffix.lower() not in ('.md','.txt'):
                    continue
                try:
                    source=self.resolve(pid,path)
                except ValueError:
                    continue  # Outside registered Works. Never widen access for a side panel.
                if source['name'] in ('Works/作品批注.md','Works/作品意图.md'):
                    continue  # Both journals contain comments for other works.
                key=[who,task['id'],ref,source['pid'],source['name']]
                yield source,key,info['version'],stage['result']

    def intent(self, req: dict) -> list[dict] | dict:
        """A task owns its intent even before its first output. A work groups related tasks."""
        target=split_target(req['task']) if req.get('task') else None
        work=req.get('work')
        selection=req.get('snapshot')
        authors=[]
        journals={}
        with read_changes_db(self.data) as db:
            staged=db is not None and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='stages'").fetchone()
            for who,person in self.people.items():
                if target:
                    if who!=target[0]:
                        continue
                elif not work or not any(t.get('work')==work for t in person['tasks']):
                    continue
                pid=person['pid']
                _,doc=self.text(who)
                for t in doc['tasks']:
                    if t['state'] in ('done','cancelled'):
                        continue
                    if target:
                        if t['id']!=target[1]:
                            continue
                    elif not t['present'] or self.work_id(pid,t['present'])!=work:
                        continue
                    drafts={}
                    stages=[]
                    if staged:
                        for src,key,version,result in self.intent_sources(db,who,pid,t):
                            if selection==key:
                                saved=db.execute("SELECT body FROM versions WHERE version=?",(version,)).fetchone()
                                if not saved:
                                    raise ValueError('该阶段未留存文字原稿')
                                return dict(text=saved[0].decode('utf-8-sig'))
                            # A later edit may return to a previously used draft.
                            drafts.pop(src['url'],None)
                            drafts[src['url']]=dict(pid=src['pid'],name=src['name'],url=src['url'])
                            stages.append(dict(snapshot=key,result=result,file=Path(src['name']).name))
                    # A plain TODO link can point at the live draft before any delivery.
                    links=self.intent_entry(t)['links']
                    if not links:
                        links=[ref for ref in t['source_refs'] if Path(ref).name=='意图稿.md']
                    for ref in links:
                        try:
                            # Obsidian can write a link relative to the author's TODO.
                            base = ''
                            if pid in self.roots and ref.startswith(('../', './')):
                                base = self.files[who].relative_to(self.roots[pid]).as_posix()
                            src=self.resolve(pid,ref,base)
                        except ValueError:
                            src=None  # Keep the original text visible outside the preview scope.
                        if src and src['kind'] in ('md','txt') and src['name'] not in ('Works/作品批注.md','Works/作品意图.md'):
                            drafts.pop(src['url'],None)
                            drafts[src['url']]=dict(pid=src['pid'],name=src['name'],url=src['url'])
                    # A shared work may collect notes in its own library or a coauthor's project.
                    # Installation-level authors have no project of their own; the work id names
                    # the real library. Missing or unreadable journals never hide located drafts.
                    entry=self.work_id(pid,t['present']) if t['present'] else ''
                    projects=[]
                    def add_project(project):
                        if project and project in self.roots and project not in projects:
                            projects.append(project)
                    if entry and '://' not in entry:
                        add_project(entry.split('/',1)[0])
                    add_project(pid)
                    if entry:
                        for p in self.people.values():
                            if any(item.get('work')==entry for item in p['tasks']):
                                add_project(p['pid'])
                    comments={}
                    for project in projects:
                        if project not in journals:
                            try:
                                journals[project]=self.feedback.records(project)
                            except (OSError, ValueError):
                                journals[project]=None
                        if journals[project] is None:
                            continue
                        for row in journals[project]:
                            refs=row.get('tasks',[])
                            if who+'/'+t['id'] in refs or (not refs and entry and row['work']==entry):
                                comments[row['id']]={key:row[key] for key in ('id','at','text')}
                    unreadable = [p for p in projects if journals[p] is None]
                    authors.append(dict(unreadable_projects=unreadable,comments=sorted(comments.values(),key=lambda c:c['at']),staff=person['staff'],task=t['id'],title=t['title'],
                                        body=t['body'].strip(),plan=t['plan'],
                                        drafts=list(drafts.values()),stages=stages))
        if selection:
            raise ValueError('当前作品的意图稿已变动，请重新展开')
        return authors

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

    def cat(self, url: str, room: str, post: dict | None = None) -> dict:
        """Read the existing room or send one explicit reply. Body stays off argv."""
        if not url:
            raise ValueError('当前库的 CAT 未启用')
        args=['read',room,'--after','0'] if room else ['list']
        if post:
            if not post['body'].strip() or not room:
                raise ValueError('请填写消息并指定原房间')
            reminder='--notify' if post.get('notify') is True else '--no-notify'
            args=['send',room,'--from','human','--body','-','--message-id',post['id'],reminder]
            if post.get('reply'):
                args+=['--reply-to',post['reply']]
        python = Path(sys.executable)
        if python.name.lower() == 'pythonw.exe':
            python = python.with_name('python.exe')
        p=subprocess.run([python,'-B','-X','utf8',str(SCRIPTS/'paos.py'),
                          '--installation-file',str(self.install),'--json','cat','--url',url,*args],
                         input=post['body'] if post else None,capture_output=True,timeout=12,encoding='utf8',
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if p.returncode:
            detail = p.stderr.strip() or p.stdout.strip() or 'CAT 暂不可用'
            try:
                failure = json.loads(detail)
            except json.JSONDecodeError as exc:
                raise ValueError(detail) from exc
            # Only a structured refusal coming back from the room identifies
            # an unsent post. A broken connection or timeout must keep its ID.
            if isinstance(failure, dict) and failure.get('ok') is False:
                status = failure.get('status')
                code = failure.get('error_code')
                if (isinstance(status, int) and 400 <= status < 500 and status != 408
                        and code and code != 'http_error'):
                    raise CliError(failure['error'], status=status, error_code=code)
            raise ValueError(detail)
        return json.loads(p.stdout)

    def request(self, op: str, value: object) -> object:
        """Route one UI operation. The worker reports failures with the same request ID."""
        if self.readonly and op not in {'snapshot', 'presence', 'member', 'preview', 'intent', 'history',
                                         'legacy', 'windows', 'layout', 'cat'}:
            raise PermissionError('只读预览不执行写入或投递')
        if op=='snapshot':return self.snapshot(value)
        if op=='presence':
            self.reads=[]
            return self.presence_changes(bool(value))
        if op=='member':return self.text(value)[0]
        if op=='preview':return self.preview(value)
        if op=='intent':return self.intent(value)
        if op=='contact':return self.feedback.contact(value)
        if op=='contact_status':return self.feedback.status(value['pid'],value)
        if op in ('contact_repair','contact_remind'):
            return self.feedback.repair(value['pid'],self.feedback.contact_row(value),op=='contact_remind')
        if op in ('feedback','history','receipt','resend','remind'):
            return self.feedback.handle(op,value)
        if op=='legacy':return self.legacy(value)
        if op=='cat':return self.cat(value['url'],value['room'])
        if op=='cat_post':return self.cat(value['url'],value['room'],value)
        if op=='windows':
            folder=Path(__file__).with_name('legacy-windows')
            return [dict(name=f.stem,**json.loads(f.read_text('utf-8-sig')))
                    for f in sorted(folder.glob('*.json')) if f.resolve()==f]
        if op=='place':
            return layout.patch(move=(value['id'],value['x'],value['y']),path=self.layout_file,
                                dock=value.get('dock') is True)
        if op=='measure':return layout.patch(measured=value,path=self.layout_file)
        if op=='layout':return layout.layout(self.layout_file)
        raise ValueError('未知画板操作')


if __name__=='__main__':
    reader=Reader()
    for line in sys.stdin:
        request=json.loads(line)
        try:
            result={'value':reader.request(request['op'],request.get('who'))}
            if request['op'] == 'snapshot' and request.get('who') is None:
                # Local file subscriptions belong to the worker, not the web API.
                result['value']['activityFiles'] = {
                    who: [str(p) for p in files if p] for who, target in reader.targets.items()
                    if (files := paos_activity.paths(target, who, reader.data))}
        except ERRORS as exc:
            result={'error':str(exc)}
        print(json.dumps(dict(id=request['id'],**result),ensure_ascii=False),flush=True)
