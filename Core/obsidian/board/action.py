"""Project board: one explicit submission, then read the existing PAOS records."""
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from board_scope import INSTALL, SCRIPTS, resolve, staff_map, link
from paos_contact import load_native_targets, team_member_statuses
from paos_home import project_agent_home, rooter_home, HomeProblem
from paos_installation import effective_data_root, InstallationProblem
from paos_mail import _assert_dispatch_matches, _dispatch_path, _load_dispatch, MailProblem, MAX_BODY_CHARS
from paos_mint import home_todo
from paos_registry import RegistryProblem
from paos_task_links import project_lines
from paos_todo import TodoProblem
from paos_wake_delivery import read_reminder, target_for_home
from paos_workstation import WorkstationProblem, posix_windows_drive_locator

def subject_pattern(project):
    return re.compile(re.escape(project)+r' 画板(发起|加入) · 负责人 ([\w-]+)(?: · 主线 ([\w-]+/[^ ]+))?(?: · 来源 (board-[a-f0-9]{32}))?')


ERRORS = (ValueError, OSError, HomeProblem, InstallationProblem, RegistryProblem,
          MailProblem, TodoProblem, WorkstationProblem, sqlite3.Error)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_id(value):
    require(isinstance(value,str) and re.fullmatch('board-[0-9a-f]{32}',value), '需要本画板的稳定原号')
    return value


def failure(mid, message, state='rejected'):
    return dict(ok=False, id=mid, state=state, error=message, deliveries=[])


class Action:
    def __init__(self, vault, project):
        self.install = INSTALL
        self.project, self.root, self.cfg = resolve(vault)
        require(self.project["id"] == project, "项目登记已变化")
        self.pid = project
        self.data = effective_data_root(self.cfg)
        self.staff, self.numbers = staff_map(self.project, self.cfg)
        self.by_staff = {n:h for h,n in self.staff.items()}
        self.title = subject_pattern(project)
        self.pending = self.data/'runtime'/('board-'+project)

    def cli(self, *args, body=None):
        cmd = [sys.executable,'-B','-X','utf8',str(SCRIPTS/'paos.py'),
               '--installation-file',str(self.install),'--json',*args]
        p = subprocess.run(cmd, input=body.encode('utf8') if body is not None else b'',
                 env=dict(os.environ,PAOS_INSTALLATION_FILE=str(self.install)),
                 capture_output=True,timeout=75)
        result = json.loads((p.stdout or p.stderr).decode('utf-8-sig'))
        if (p.returncode or not result.get('ok')) and result.get('error_code') != 'mail_dispatch_missing':
            raise ValueError(result.get('error_code') or 'CLI 未返回有效回执')
        return result

    def task(self, home, key):
        ref = project_agent_home(project=self.project,agent_id=home)
        return next((t for t in home_todo(ref)['tasks'] if t['id']==key),None)

    def delivery(self, entry, mid):
        who = entry['recipient_agent_id']
        hand = entry['handoff']
        key = hand.get('task_id','')
        claimed = bool(key and hand.get('claimed_by')==who)
        reminder = read_reminder(self.data,who,'mail:'+mid) or {}
        row = dict(home=who,staff=self.staff[who],delivery=entry['state'],
                   reminder=reminder.get('state','not_observed'),request_id=reminder.get('request_id',''),
                   handoff=hand['state'],claimed=claimed,task=key if claimed else '',
                   state='',result=hand.get('result',''),artifact='')
        if claimed:
            try:
                task = self.task(who,key)
            except (OSError,HomeProblem,TodoProblem,ValueError):
                row['issue']='todo_unavailable'
                return row
            if task and 'mail:'+mid in task['source_refs']:
                row.update(state=task['state'],result=task['result'] or row['result'])
                ref = task['artifact_ref']
                if ref:
                    row['artifact']=link(ref,self.root)
            else:
                row['issue']='original_task_unverified'
        return row

    def status(self, mid):
        dispatch = self.cli('mail','status',self.pid,mid)
        if dispatch.get('error_code')=='mail_dispatch_missing':
            return None
        match = self.title.fullmatch(dispatch.get('subject',''))
        require(dispatch.get('ok') and dispatch.get('project_id')==self.pid and match
                and (dispatch['sender_kind'],dispatch['sender_id']) == ('human','human')
                and all(h in self.staff for h in dispatch['recipients']), '无法核实本画板的原交接')
        kind, lead, main, parent = match.groups()
        rows = [self.delivery(e,mid) for e in dispatch['deliveries']]
        owner = next((r for r in rows if r['staff']==lead),None)
        require(owner is not None,'原号缺少负责人回执')
        if not main and owner['claimed'] and not owner.get('issue'):
            main = lead+'/'+owner['task']
        done = all(r['delivery']=='delivered' for r in rows)
        repairable=(dispatch['sender_kind']=='human' and {r['delivery'] for r in rows}=={'missing','delivered'}
                    and all(r['reminder']=='not_observed' for r in rows if r['delivery']=='missing')
                    and not (self.pending/(mid+'.pending')).exists())
        return dict(ok=done,id=mid,state='delivered' if done else 'partial',can_repair=repairable,
                    sender='human',
                    lead=lead,main=main or '',parent=parent or '',kind='start' if kind=='发起' else 'join',
                    deliveries=rows)

    def preflight(self, recipients):
        statuses=team_member_statuses(str(self.root/'TEAM.md'), self.project['homes'],self.numbers)
        targets=load_native_targets(self.root,installation_path=self.install) or {}
        for h in recipients:
            require(not statuses.get(h,'').startswith(('暂停','备用')),self.staff[h]+' 已暂停')
            stop=(target_for_home(targets,h,self.install) or {}).get('stop_file')
            require(not stop or not Path(posix_windows_drive_locator(stop)).exists(),self.staff[h]+' 有 STOP')

    def prepare(self, req):
        require(set(req)<={'op','id','kind','lead','members','text','main','parent'},'不接受自定义身份、命令或其他字段')
        kind, lead, members, text = (req.get(k) for k in ('kind','lead','members','text'))
        main,parent=req.get('main',''),req.get('parent','')
        require(kind in ('start','join') and isinstance(text,str) and text.strip() and '\x00' not in text,'需要协作类型和原话')
        require(isinstance(lead,str) and isinstance(members,list) and
                all(isinstance(w,str) and w in self.by_staff for w in [lead,*members]),'只能选择本项目登记成员')
        recipients = list(dict.fromkeys(self.by_staff[w] for w in [lead,*members]))
        if kind=='start':
            require(main==parent=='','新发起不应指定旧主线或原号')
            subject=self.pid+' 画板发起 · 负责人 '+lead
        else:
            require(len(recipients)>1,'拉线时至少需要一名新成员')
            require(isinstance(main,str) and main.startswith(lead+'/'),'负责人必须匹配所选主线')
            if parent:
                check_id(parent)
            subject=self.pid+' 画板加入 · 负责人 '+lead+' · 主线 '+main+(' · 来源 '+parent if parent else '')
        require(self.title.fullmatch(subject) and len(subject)<=240,'请核对主线定位')
        body=(subject+'\n参与工位：'+'、'.join(self.staff[h] for h in recipients)
              +'\n\n原话\n'+text+'\n\n请各自沿原号认领到本人 TODO。负责人核对分工和交付。')
        require(len(body)<=MAX_BODY_CHARS,'原话超出 Mail 长度上限')
        return recipients,dict(project_id=self.pid,sender_kind='human',
                                sender_id='human',subject=subject,body=body)

    def validate_main(self, req):
        if req['kind']!='join':
            return
        lead=req['lead']
        if req.get('parent'):
            parent=self.status(req['parent'])
            require(parent and parent['kind']=='start' and parent['main']==req['main']
                    and parent['lead']==lead, '须从原发起号核实负责人本人认领')
            require(not set(req['members']).intersection(r['staff'] for r in parent['deliveries']),
                    '加入对象已在原收件名单')
        else:
            # A drag on an INDEX line is valid only while it is still declared.
            lines = project_lines(self.install, self.pid)['lines']
            require(any((self.staff.get(line['owner']) or line['staff'] or '')+'/'+line['task']['id']==req['main'] for line in lines),
                    '当前主线已变化，请刷新后重新选择')
        task=self.task(self.by_staff[lead],req['main'].split('/',1)[1])
        require(task and task['state'] not in ('cancelled','done'),'主线缺失或已结束，不能加入')

    def handle(self, req):
        require(isinstance(req,dict), '请求须为 JSON 对象')
        mid=check_id(req.get('id'))
        op=req.get('op')
        require(op in ('send','status'),'未知操作')
        pending=self.pending/(mid+'.pending')
        repair=req.get('repairMissing',False)
        require(type(repair) is bool and (not repair or op=='send'),'补缺限用户本人明确确认')
        if 'repairMissing' in req:
            req={k:v for k,v in req.items() if k!='repairMissing'}
        previous=self.status(mid)
        if op=='status':
            require(set(req)=={'op','id'},'只查原号')
            if previous:
                return previous
            return (failure(mid,'提交结果未知，只按原号回查','unknown') if pending.exists()
                    else failure(mid,'没有找到原号；请先核对原操作，不自动重发','missing'))
        recipients,fields=self.prepare(req)
        if previous:
            prior=_load_dispatch(_dispatch_path(self.root,mid,installation_path=self.install,project_id=self.pid))
            _assert_dispatch_matches(prior,**fields)
            require(prior['recipients']==recipients,'原号收件人不一致')
            if not repair:
                return dict(previous,replayed=True)
            require(previous['can_repair'],'仅允许确认补投原号下明确缺件的收件人')
        elif repair:
            raise ValueError('没有可补缺的原投递')
        if pending.exists():
            return failure(mid,'上次提交结果未知，请只按原号回查','unknown')
        self.validate_main(req)
        self.preflight(recipients)
        # The envelope is authoritative once present. Only an unresolved submit needs a marker.
        pending.parent.mkdir(parents=True,exist_ok=True)
        try:
            pending.touch(exist_ok=False)
        except FileExistsError:
            return failure(mid,'已有相同提交，请按原号查','unknown')
        try:
            args=['agent','send',self.pid,'--sender-kind',fields['sender_kind'],'--sender-id',fields['sender_id'],
                  '--message-id',mid,'--subject',fields['subject'],'--body','-','--remind']
            for recipient in recipients:
                args.extend(['--to',recipient])
            # Only a confirmed CLI return can establish a repairable partial send.
            try:
                self.cli(*args,body=fields['body'])
            except (subprocess.TimeoutExpired,ValueError,OSError) as ex:
                observed=self.status(mid)
                if observed and observed['ok']:
                    pending.unlink()
                    return observed
                failed=observed or failure(mid,'','unknown')
                return dict(failed,ok=False,state='unknown',can_repair=False,
                            error='提交未确认，按原号回查，不重发。'+type(ex).__name__+': '+str(ex)[:100])
            result=self.status(mid)
            if result:
                pending.unlink()
                if result['state']=='partial':
                    result=self.status(mid)
                return result
        except (subprocess.TimeoutExpired,*ERRORS):
            return failure(mid,'提交后未取得完整回执，请只查原号','unknown')
        return failure(mid,'提交结果未知，请只查原号','unknown')


def request(raw, vault, project):
    mid=''
    try:
        req=json.loads(raw)
        if isinstance(req,dict):
            mid=check_id(req.get('id'))
        return Action(vault,project).handle(req)
    except (subprocess.TimeoutExpired,sqlite3.Error):
        return failure(mid,'原号查询未完成，禁止自动重发','unknown')
    except ERRORS as error:
        return failure(mid,str(error))


if __name__=='__main__':
    result=request(sys.stdin.buffer.read().decode('utf-8-sig'),*sys.argv[1:])
    print(json.dumps(result,ensure_ascii=False))
    sys.exit(0 if result['ok'] else 1)
