"""Resolve locally published pieces; dispatch an explicit decision only after re-reading its scope."""
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from board_scope import ROOT, item, link
from action import (Action, ERRORS, MAX_BODY_CHARS, _assert_dispatch_matches, _dispatch_path,
                    _load_dispatch, project_lines, require, rooter_home, home_todo)


def publications(service, directory):
    if not directory:
        return dict(project=service.pid,items=[])
    require(directory.startswith('Works/'), '展示目录应在当前项目 Works 下')
    base=item(service.root,directory)
    require(base.is_dir(), '未找到本库展示目录')
    result=[]
    owners=dict(service.by_staff)
    root_staff=service.numbers.get(ROOT)
    root_tasks=set()
    if root_staff:
        root_tasks={line['task']['id'] for line in project_lines(service.install,service.pid)['lines']
                    if line['owner']==ROOT}
        if root_tasks:
            owners[root_staff]=ROOT
    cache={}
    for folder in ('published','pieces'):
        group=item(base,folder)
        for path in sorted(group.glob('*.json')):
            parts=path.stem.split('--',2)
            if len(parts)!=(3 if folder=='pieces' else 2):
                continue
            who,task=parts[:2]
            if who not in owners:
                continue
            home=owners[who]
            if home==ROOT and task not in root_tasks:
                continue
            if (home,task) not in cache:
                if home==ROOT:
                    ref=rooter_home(home_path=service.cfg['rooter_home'],home_id=ROOT)
                    row=next((t for t in home_todo(ref)['tasks'] if t['id']==task),None)
                else:
                    row=service.task(home,task)
                cache[home,task]=row
            row=cache[home,task]
            if row is None:
                continue
            raw=json.loads(item(group,path.name).read_text('utf-8-sig'))
            require(isinstance(raw,dict) and set(raw)<={
                'blocks','label','position','version','space','review'},'展示字段不符')
            blocks=raw.get('blocks')
            require(isinstance(blocks,list) and blocks,'缺少展示内容')
            entry=dict(home=who,task=task,title=row['title'],**raw)
            if len(parts)==3:
                require(re.fullmatch(r'[\w.-]+',parts[2]),'件名不符')
                entry['piece']=parts[2]
            review=raw.get('review') is True
            identity=[service.pid,who,task,entry.get('piece'),raw.get('version'),raw.get('label')]
            missing=False
            for block in blocks:
                require(isinstance(block,dict) and set(block)<={'kind','text','ref'} and
                        block.get('kind') in ('text','link','quote') and isinstance(block.get('text'),str),
                        '展示内容格式不符')
                ref=block.get('ref','')
                identity.append([block['kind'],block['text'],ref])
                if not ref:
                    require(block['kind']=='text','缺少原件位置')
                elif ref.startswith('Exchange/'):
                    require(len(blocks)==1 and not review and block['kind']=='link','目录不能提审')
                    # Exchange is an explicitly enabled navigation link, never a source for file reads.
                    config=Path(__file__).with_name('data.json')
                    settings=json.loads(config.read_text('utf-8-sig')) if config.exists() else {}
                    shared=settings.get('exchangeRoot')
                    if shared and Path(shared).is_absolute():
                        target=item(Path(shared).resolve(),ref[len('Exchange/'):])
                        if target.is_dir():
                            block['folder']=str(target)
                    if not block.get('folder'):
                        block['issue']='未配置交付目录或目录不可用'
                        missing=True
                elif not link(ref,service.root):
                    missing=True
                    block['issue']='原件缺失或不在当前项目'
                elif review:
                    # Only explicit review requests bind the decision to the content.
                    target=item(service.root,ref.partition('#')[0])
                    identity.append(hashlib.sha256(target.read_bytes()).hexdigest())
            entry['canReview']=who in service.by_staff
            entry['unavailable']=missing
            entry['reviewId']='review-'+service.pid+'-'+hashlib.sha256(
                json.dumps(identity,ensure_ascii=False).encode()).hexdigest()
            result.append(entry)
    return dict(project=service.pid,items=result)


def receipt(service, mid, who, subject, body):
    result = service.cli('mail','status',service.pid,mid)
    if result.get('error_code')=='mail_dispatch_missing':
        return None
    home = service.by_staff[who]
    require(result['project_id']==service.pid and result['sender_kind']=='human' and
            result['sender_id']=='human' and result['recipients']==[home] and
            result['subject']==subject,
            '该版本已有不同审阅记录，请先核对原号')
    prior = _load_dispatch(_dispatch_path(service.root,mid,installation_path=service.install,project_id=service.pid))
    _assert_dispatch_matches(prior,project_id=service.pid,sender_kind='human',sender_id='human',subject=subject,body=body)
    delivered = any(d['recipient_agent_id']==home and d['state']=='delivered' for d in result['deliveries'])
    return dict(ok=delivered,id=mid,state='delivered' if delivered else 'unknown',
                error='' if delivered else '未确认送达，请按原号查询')


def handle(req, service, read):
    require(isinstance(req,dict) and set(req)=={'op','id','decision','note','key'},'审阅字段有误')
    op,mid,decision,note = (req[k] for k in ('op','id','decision','note'))
    require(op in ('submit','status') and decision in ('通过','请修改'),'请选择审阅决定')
    require(isinstance(note,str) and '\0' not in note and (note.strip() or decision=='通过'),'请填写修改意见')
    # No caller-supplied recipient, command or path. Derive all three from the live publication.
    current = next((e for e in read()['items'] if e['reviewId']==mid and e.get('review') is True),None)
    require(current is not None,'呈现物已更新或撤下，请刷新后重新核对')
    who = current['home']
    key = '/'.join(filter(None,(who,current['task'],current.get('piece'))))
    require(key==req['key'] and who in service.by_staff,'发布人或任务不符')
    title = current.get('label') or key
    subject = service.pid+' 呈现物审阅 · '+decision+' · '+who
    body = '\n'.join(['请沿原任务处理这件呈现物的审阅意见。','对象 '+key,
                     '标题 '+title,'版本 '+(current.get('version') or mid),
                     '决定 '+decision,'意见 '+(note or '无补充'),
                     '本次决定仅针对上述版本，不改变整项任务状态。'])
    require(len(body)<=MAX_BODY_CHARS,'审阅意见超出邮件长度限制')
    prior = receipt(service,mid,who,subject,body)
    if prior:
        return prior
    if op=='status':
        return dict(ok=False,id=mid,state='unknown',error='原号暂未查到，请保留原号核对')
    require(not current['unavailable'],'原件缺失，请先核对')
    service.preflight([service.by_staff[who]])
    require(any(e['reviewId']==mid and e.get('review') is True for e in read()['items']), '材料在核对时已变化，请刷新后再审阅')
    try:
        service.cli('agent','send',service.pid,'--to',service.by_staff[who],'--sender-kind','human','--sender-id','human',
                    '--subject',subject,'--body','-','--message-id',mid,'--remind',body=body)
        result = receipt(service,mid,who,subject,body)
        if result:
            return result
    except ERRORS+(subprocess.TimeoutExpired,) as err:
        return dict(ok=False,id=mid,state='unknown',error='请按原号核对 · '+str(err))
    return dict(ok=False,id=mid,state='unknown',error='未收到回执，请按原号查询')


if __name__=='__main__':
    service=Action(sys.argv[1],sys.argv[2])
    def read():
        return publications(service,sys.argv[3])
    if sys.argv[4:] == ['get']:
        result=read()
    else:
        try:
            result=handle(json.load(sys.stdin),service,read)
        except ERRORS as exc:
            result=dict(ok=False,state='rejected',error=str(exc))
    print(json.dumps(result,ensure_ascii=False))
