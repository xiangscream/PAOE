"""One human annotation lives in a project Markdown note. Mail only carries it."""
import hashlib
import json
import re
from datetime import datetime
from functools import partial
from pathlib import Path
import layout
from paos_attention_service import send_mail_source, request_mail_activation, resolve_home_by_registry
from paos_mail_tracking import handoff_status

HEADER = '<!-- board-opinion '
KINDS = ('意见','请修改','通过此版','撤回意见','留言','邀请协作','加入协作')


def entries(file: Path) -> list[dict]:
    """Quoted Markdown stays readable when the plugin is off."""
    if not file.is_file():
        return []
    lines=file.read_text('utf-8-sig').split('\n')
    out=[]
    for i,line in enumerate(lines):
        if line.startswith(HEADER) and line.endswith(' -->'):
            row=json.loads(line[len(HEADER):-4])
            if row.get('kind') not in KINDS:
                raise ValueError('批注类型无法辨认')
            quote=[]
            for text in lines[i+1:]:
                if not text.startswith('> '):break
                quote.append(text[2:])
            row['text']='\n'.join(quote)
            out.append(row)
    return out


def append(file: Path, row: dict) -> None:
    """Append once under the caller's lock. The quote is the sole text copy."""
    text=row['text']
    head={k:v for k,v in row.items() if k!='text'}
    meta=json.dumps(head,ensure_ascii=False,separators=(',',':')).replace('--','\\u002d\\u002d')
    title=f"### {row['at']} · Human · {row['kind']}"
    scope=f"作品 {row['work']}　·　{row['anchor']}　·　关联 {', '.join(row['tasks'])}"
    scope+='　·　所见 '+row['target']['ref']+'　·　版本 '+row['version']
    if row.get('previous'):scope+='　·　更正 '+row['previous']
    scope=' '.join(scope.splitlines())
    block='\n\n'+title+'\n\n'+scope+'\n\n'+HEADER+meta+' -->\n'
    block+=''.join('> '+line+'\n' for line in text.split('\n'))
    with file.open('ab') as stream:
        if not stream.tell():block='# 作品意图与批注\n'+block
        stream.write(block.encode('utf8'))


class Feedback:
    def __init__(self,reader):
        self.reader=reader

    @staticmethod
    def version(path: Path) -> str:
        stat=path.stat()
        return f'{stat.st_mtime_ns}-{stat.st_size}'

    def notebook(self, pid: str, name: str) -> Path:
        doc=self.reader.resolve(pid,name)
        if doc['kind']!='md' or doc['pid']!=pid or not name.startswith('Works/'):
            raise ValueError('请指定本项目 Works 内的意图稿')
        file=Path(doc['path'])
        if not file.exists() and name!='Works/作品意图.md':
            raise ValueError('指定意图稿不存在，未写入')
        return file

    def status(self, pid: str, row: dict) -> list[dict]:
        lookup=partial(resolve_home_by_registry,installation_file=str(self.reader.install))
        status=handoff_status(self.reader.roots[pid],row['id'],lookup,self.reader.install)
        if set(status['recipients'])!=set(row['to']) or status['sender_kind']!='human':
            raise ValueError('原号与收件范围不符')
        return [dict(home=d['recipient_agent_id'],state=d['state'],handoff=d.get('handoff',{}).get('state'))
                for d in status['deliveries']]

    def deliver(self, pid: str, row: dict, only: set[str] | None = None) -> dict:
        """Keep the frozen envelope on repair, no inline wake and no empty notify."""
        args=dict(root=self.reader.roots[pid],project=self.reader.registry.read(pid),
                  installation_path=self.reader.install,message_id=row['id'])
        detail=row.get('target',{})
        location=' · '.join(str(detail.get(k,'')) for k in ('pid','base','ref')) if detail else ''
        body='\n'.join([row['work'],location,row['anchor'],'关联任务 '+'、'.join(row['tasks']),
                       '所见版本 '+row['version'],row.get('previous',''),row['note'],row['text']])
        send_mail_source(**args,subject='画板 · '+row['kind'],body=body,recipients=row['to'],
                         sender_kind='human',sender_id='human',request_activation=False)
        receipts=self.status(pid,row)
        selected=[r['home'] for r in receipts if r['home'] in row['notify'] and (only is None or r['home'] in only) and
                  r['state']=='delivered' and r['handoff'] not in ('claimed','resolved','transferred')]
        alerts=request_mail_activation(**args,agents=selected)['results'] if selected else []
        return dict(id=row['id'],deliveries=receipts,alerts=alerts)

    def contact(self, req: dict) -> dict:
        """A message/invitation alone must not create tasks or change focus."""
        people=self.reader.people
        pid=req['pid']
        recipients=req['to']
        kind=req['kind']
        if kind not in ('留言','邀请协作','加入协作') or not req['text'].strip():
            raise ValueError('请填写要求')
        if not re.fullmatch('board-[a-f0-9]{32}',req['id']) or not recipients or not set(recipients)<=people.keys():
            raise ValueError('请核对收件人')
        if req['lead'] not in recipients or not set(req['notify'])<=set(recipients):
            raise ValueError('负责人和提醒对象须在收件人中')
        if pid not in self.reader.roots:
            raise ValueError('请指定参与者所在项目')
        row=dict(req,work='负责人 '+req['lead'] if kind!='留言' else '直接留言',
                 version='原话',tasks=[],note='参与人 '+'、'.join(recipients))
        return self.deliver(pid,row)

    def handle(self, op: str, req: dict) -> list[dict] | dict:
        """Read back a note, repair confirmed gaps, or append before optional delivery.
        On a delivery error the note remains authoritative. Check its ID first.
        """
        pid=req['pid']
        file=self.notebook(pid,req['note'])
        if op=='history':
            return [r for r in entries(file) if r['work']==req['work']]
        mid=req['id']
        if not re.fullmatch('board-[a-f0-9]{32}',mid):
            raise ValueError('无效批注号')
        if op in ('receipt','resend'):
            row=next((r for r in entries(file) if r['id']==mid),None)
            if not row or not row['to']:raise ValueError('没有这条发送记录')
            if row['work']!=req['work'] or row['note']!=req['note']:
                raise ValueError('原批注与当前作品不一致')
            current=self.status(pid,row)
            if op=='receipt':return dict(id=mid,deliveries=current,alerts=[])
            if not any(r['state']=='missing' for r in current):
                raise ValueError('没有已确认的缺件，不重复发送')
            return self.deliver(pid,row,{r['home'] for r in current if r['state']=='missing'})
        row={k:req[k] for k in ('id','note','work','anchor','text','kind','tasks','to','notify','version')}
        if row['kind'] not in ('意见','请修改','通过此版','撤回意见') or not row['text'].strip():
            raise ValueError('请填写意见或决定')
        members={p['id'] for p in self.reader.people.values() for t in p['tasks']
                 if t.get('work')==row['work']}
        allowed={p['id']+'/'+t['id'] for p in self.reader.people.values() for t in p['tasks'] if t.get('work')==row['work']}
        if not row['tasks'] or not set(row['tasks'])<=allowed:raise ValueError('关联任务有变')
        if not members or not set(row['to'])<=members or not set(row['notify'])<=set(row['to']):
            raise ValueError('请重新核对本件参与人和关联任务')
        row['at']=datetime.now().astimezone().isoformat(timespec='seconds')
        row['target']=req['target']
        row['previous']=req.get('previous','')
        if row['kind']=='撤回意见' and not row['previous']:
            raise ValueError('请从历史意见中选择原记录')
        doc=self.reader.resolve(**req['target'])
        if doc.get('path')==str(file):raise ValueError('请选择独立的意图稿，不覆盖作品')
        if row['kind']=='通过此版':
            if doc['kind']=='url' or not row['anchor'].strip() or len(row['tasks'])!=1:
                raise ValueError('请选定一位发起人的具体任务、固定原件和通过范围')
            path=Path(doc['path'])
            if self.version(path)!=row['version']:raise ValueError('所见版本已变化，请重新打开')
            with path.open('rb') as stream:
                row['approved']=hashlib.file_digest(stream,'sha256').hexdigest()
            if row['approved']!=req.get('seen') or self.version(path)!=row['version']:
                raise ValueError('所见内容有变，未通过')
            if not any(task.split('/')[0] in row['to'] for task in row['tasks']):
                raise ValueError('请勾选本次通过的任务发起人')
        with layout.editing(layout.FILE):
            existing=entries(file)
            if row['previous']:
                prev=next((r for r in existing if r['id']==row['previous'] and r['work']==row['work']),None)
                if not prev or not set(row['to'])<=set(prev['to']):
                    raise ValueError('请核对原意见和原收件人')
            if any(r['id']==mid for r in existing):
                raise ValueError('原意见已记录，请按原号核查')
            append(file,row)
        if not row['to']:return dict(id=mid,deliveries=[],alerts=[])
        return self.deliver(pid,row)
