"""One human annotation lives in a project Markdown note. Mail only carries it."""
import json
import re
from datetime import datetime
from functools import partial
from pathlib import Path
import layout
from paos_attention_service import send_mail_source, request_mail_activation, resolve_home_by_registry
from paos_attention_service import read_source_status
from paos_content import original_version
from paos_mail import MailProblem, send_mail
from paos_mail_tracking import handoff_status
from paos_wake_delivery import read_reminder, remind_mail

JOURNAL = 'Works/作品批注.md'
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
    from paos_local_writer import edit_file
    with edit_file(file), file.open('ab') as stream:
        if not stream.tell():block='# 作品批注\n'+block
        stream.write(block.encode('utf8'))


class Feedback:
    def __init__(self,reader):
        self.reader=reader

    @staticmethod
    def version(path: Path) -> str:
        stat=path.stat()
        return f'{stat.st_mtime_ns}-{stat.st_size}'

    def records(self, pid: str) -> list[dict]:
        """Show earlier annotations in place. Never append to an Agent's intent draft."""
        return [row for ref in ('Works/作品意图.md', JOURNAL)
                for row in entries(Path(self.reader.resolve(pid,ref)['path']))]

    def status(self, pid: str, row: dict) -> list[dict]:
        """Read the original dispatch and recipient notices. Missing evidence is unknown."""
        lookup=partial(resolve_home_by_registry,installation_file=str(self.reader.install))
        try:
            status=handoff_status(self.reader.roots[pid],row['id'],lookup,self.reader.install)
        except MailProblem as exc:
            if exc.code!='mail_dispatch_missing':
                raise
            return [dict(home=h,state='unknown',alert='unknown') for h in row['to']]
        if (set(status['recipients'])!=set(row['to']) or status['sender_kind']!='human'
                or status['project_id']!=pid or status['subject']!='画板 · '+row['kind']):
            raise ValueError('原号与收件范围不符')
        result=[]
        for delivery in status['deliveries']:
            who=delivery['recipient_agent_id']
            handoff=delivery.get('handoff',{})
            item=dict(home=who,state=delivery['state'],handoff=handoff.get('state'),alert='none')
            result.append(item)
            if who not in row['notify'] or delivery['state']!='delivered':
                continue
            item['alert']='unknown'
            if not handoff.get('notice_id'):
                continue
            original=read_source_status(home_ref=lookup(who),source_kind='mail',
                                        source_ref=row['id'],installation_file=str(self.reader.install))
            notice=original.get('notice')
            if not notice or notice['notice_id']!=handoff['notice_id']:
                continue
            pending=handoff['state']=='awaiting_claim' and notice['state']=='pending' and not notice.get('read') and not notice.get('claimed')
            wake=read_reminder(self.reader.data,who,'mail:'+row['id'])
            if wake:
                item['wake']=wake['state']
            if notice.get('activation_requested_at') or notice.get('activation_request_id') or notice.get('activation_requests'):
                item['alert']='registered'
                # Registration alone never reached the transport in 0.6.0.
                # Repair only on explicit request, never on history lookup.
                if pending and not wake:
                    item['wake']='missing'
            elif pending and not wake:
                item['alert']='missing'
            else:
                item['alert']='closed'
        return result

    def args(self, pid: str, row: dict) -> dict:
        return dict(root=self.reader.roots[pid],project=self.reader.registry.read(pid),
                    installation_path=self.reader.install,message_id=row['id'])

    @staticmethod
    def envelope(row: dict) -> dict:
        detail=row.get('target',{})
        location=' · '.join(str(detail.get(k,'')) for k in ('pid','base','ref')) if detail else ''
        body='\n'.join([row['work'],location,row['anchor'],'关联任务 '+'、'.join(row['tasks']),
                       '所见版本 '+row['version'],row.get('previous',''),row['note'],row['text']])
        return dict(subject='画板 · '+row['kind'],body=body,recipients=row['to'],
                    sender_kind='human',sender_id='human')

    def reserve(self, pid: str, row: dict) -> None:
        """Freeze the original dispatch without creating any inbox copy or reminder."""
        lookup=partial(resolve_home_by_registry,installation_file=str(self.reader.install))
        send_mail(**self.args(pid,row),**self.envelope(row),registry_lookup=lookup,reserve_only=True)

    def result(self, pid: str, row: dict, receipts: list[dict], notify: set[str]) -> dict:
        selected=[r['home'] for r in receipts if r['home'] in notify and r['alert']=='missing']
        if selected:
            request_mail_activation(**self.args(pid,row),agents=selected)
            receipts=self.status(pid,row)
        for item in receipts:
            if item['home'] in notify and item.get('wake')=='missing':
                receipt=remind_mail(root=self.reader.roots[pid],installation_path=self.reader.install,
                                    agent_id=item['home'],message_id=row['id'],sender_id='human',
                                    subject='画板 · '+row['kind'])
                item['wake']=receipt['state']
        alerts=[dict(agent_id=r['home'],state='activation_requested') for r in receipts
                if r['alert']=='registered' and r['home'] in notify]
        return dict(id=row['id'],deliveries=receipts,alerts=alerts)

    def deliver(self, pid: str, row: dict, only: set[str] | None = None) -> dict:
        """Use the full frozen audience. Never project an empty notify as a broadcast."""
        send_mail_source(**self.args(pid,row),**self.envelope(row),request_activation=False)
        return self.result(pid,row,self.status(pid,row),set(row['notify']) if only is None else only)

    def repair(self, pid: str, row: dict, reminders: bool) -> dict:
        """An explicit reminder repair never creates mail. No repair on unknown status."""
        current=self.status(pid,row)
        if reminders:
            if not any(r['alert']=='missing' or r.get('wake')=='missing' for r in current):
                raise ValueError('没有可补的提醒，请核对原号')
            return self.result(pid,row,current,set(row['notify']))
        missing={r['home'] for r in current if r['state']=='missing'}
        if not missing or any(r['state'] not in ('delivered','missing','archived','deleted') for r in current):
            raise ValueError('缺少明确的缺件证据，请核对原号，不重投')
        return self.deliver(pid,row,missing)

    def contact(self, req: dict) -> dict:
        row=self.contact_row(req)
        self.reserve(req['pid'],row)
        return self.deliver(req['pid'],row)

    def contact_row(self, req: dict) -> dict:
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
        return row

    def identity(self, row: dict) -> str:
        # Old notes kept '#' unescaped. Resolve direct links from the recorded address.
        target=row['target']
        if target.get('base'):
            return row['work']
        return self.reader.work_id(target['pid'],target['ref'])

    def handle(self, op: str, req: dict) -> list[dict] | dict:
        """Read back a note, repair confirmed gaps, or append before optional delivery.
        On a delivery error the note remains authoritative. Check its ID first.
        """
        pid=req['pid']
        if op=='history':
            return [r for r in self.records(pid) if self.identity(r)==req['work']]
        mid=req['id']
        if not re.fullmatch('board-[a-f0-9]{32}',mid):
            raise ValueError('无效批注号')
        if op in ('receipt','resend','remind'):
            row=next((r for r in self.records(pid) if r['id']==mid),None)
            if not row or not row['to']:raise ValueError('没有这条发送记录')
            if self.identity(row)!=req['work']:
                raise ValueError('原批注与当前作品不一致')
            if op=='receipt':
                receipts=self.status(pid,row)
                alerts=[dict(agent_id=d['home'],state='activation_requested')
                        for d in receipts if d['alert']=='registered']
                return dict(id=mid,deliveries=receipts,alerts=alerts)
            return self.repair(pid,row,op=='remind')
        row={k:req[k] for k in ('id','work','anchor','text','kind','to','notify','version')}
        row['tasks']=req.get('tasks',[])
        row['note']=JOURNAL
        hint=req.get('note','').strip()
        if hint and hint not in (JOURNAL,'Works/作品意图.md'):
            row['anchor']=' · '.join(filter(None,[hint,row['anchor']]))
        if row['kind'] not in ('意见','请修改','通过此版','撤回意见') or not row['text'].strip():
            raise ValueError('请填写意见或决定')
        if not set(row['to'])<=self.reader.people.keys() or not set(row['notify'])<=set(row['to']):
            raise ValueError('请核对收件人和提醒对象')
        row['at']=datetime.now().astimezone().isoformat(timespec='seconds')
        row['target']=req['target']
        row['previous']=req.get('previous','')
        if row['kind']=='撤回意见' and not row['previous']:
            raise ValueError('请从历史意见中选择原记录')
        file=Path(self.reader.resolve(pid,JOURNAL)['path'])
        # Only an approval attests to a specific task and file version.
        if row['kind']=='通过此版':
            allowed={p['id']+'/'+t['id'] for p in self.reader.people.values()
                     for t in p['tasks'] if t.get('work')==row['work']}
            if self.identity(row)!=row['work'] or not set(row['tasks'])<=allowed:
                raise ValueError('作品或关联任务有变，请重新打开')
            doc=self.reader.resolve(**req['target'])
            if doc.get('path')==str(file):raise ValueError('请选择独立的作品')
            if doc['kind']=='url' or not req['anchor'].strip() or len(row['tasks'])!=1:
                raise ValueError('请选定一位发起人的具体任务、固定原件和通过范围')
            path=Path(doc['path'])
            if self.version(path)!=row['version']:raise ValueError('所见版本已变化，请重新打开')
            row['approved']=original_version(path)
            if row['approved']!=req.get('seen') or self.version(path)!=row['version']:
                raise ValueError('所见内容有变，未通过')
            if not set(row['to'])<={task.split('/')[0] for task in allowed} or not any(task.split('/')[0] in row['to'] for task in row['tasks']):
                raise ValueError('请勾选本次通过的任务发起人')
        with layout.editing(self.reader.layout_file):
            existing=self.records(pid)
            if row['previous']:
                prev=next((r for r in existing if r['id']==row['previous'] and self.identity(r)==row['work']),None)
                if not prev or not set(row['to'])<=set(prev['to']):
                    raise ValueError('请核对原意见和原收件人')
            if any(r['id']==mid for r in existing):
                raise ValueError('原意见已记录，请按原号核查')
            if row['to']:
                self.reserve(pid,row)
            append(file,row)
        signal_error=''
        try:
            self.reader.signals.annotation(pid,row,self.reader.roots)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            # Keep delivery alive, but expose the missing side record.
            signal_error='信号日志未写入：'+str(exc)
        if not row['to']:
            result=dict(id=mid,deliveries=[],alerts=[])
            if signal_error:result['signal_error']=signal_error
            return result
        result=self.deliver(pid,row)
        if signal_error:result['signal_error']=signal_error
        return result
