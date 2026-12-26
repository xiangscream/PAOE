"""Offline interaction check against disposable vaults. No external network or user data."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import sys
from playwright.sync_api import sync_playwright,expect
from markdown_it import MarkdownIt

core=Path(__file__).resolve().parents[2]
board=Path(os.environ.get('BOARD_PLUGIN',core/'obsidian/system-board')).resolve()
from vault_fixture import fixture,member as write_member,save
sys.path.insert(0,str(board))

def capture(page,name):
    if folder:=os.getenv('BOARD_SHOTS'):
        page.screenshot(path=Path(folder)/(name+'.png'))

def add_project(root):
    from paos_todo import render_todo
    save(root/'numbers.json',{'rooter-001':'S990'})
    save(root/'operator/TODO.md',render_todo(home_kind='rooter',home_id='rooter-001',
        objective='联验',next_action='检查画板',tasks=[dict(id='T1',title='核对项目入口',state='doing')]))
    vault=root/'项目 2107'
    save(root/'data/project-registry/projects/2107.json',dict(
        schema='paos-project-registry/v1',id='2107',root_path=str(vault),
        homes=['S961','S962'],coordinator_home_id='S961'))
    save(vault/'TEAM.md','## 当前成员\n### S961\n- 职责：剪辑\n### S962\n- 职责：校对\n')
    save(vault/'Works/topic.md','# 拍摄计划')
    write_member(vault,'2107','S961',True,'S962','拍摄计划')
    write_member(vault,'2107','S962',False,'S961','校对台词')

def run(root,browser):
    from reader import Reader
    from feedback import entries
    from paos_todo import update_task
    add_project(root)
    reader=Reader(root/'.paos/installation.json')
    for i,who in enumerate(['S901','S902','S911']):
        pid='2101' if i<2 else '2102'
        home=dict(home_id=who,home_kind='project_agent',project_id=pid,
                  home_path=str(root/('项目 '+pid)/'Workstations'/who))
        update_task(home,'copy',present='project:2101/Works/topic.md')
        (Path(home['home_path'])/'mailbox').mkdir()
    from paos_stage import deliver
    home['project_root']=str(root/'项目 2102')
    draft=root/'项目 2102/Works/意图.md'
    draft.write_text('先看分镜',encoding='utf8')
    deliver(reader.data,home,task_id='copy',operation='intent-first',artifacts=['Works/topic.md'],
            intents=['Works/意图.md'],result='确认分镜',next_action='改稿',waiting='',current=False)
    lite='obsidian://paoe-lite?vault=Demo-Lite&focus=S901%2FT1'
    home_url='obsidian://open?vault=Demo%20Project&file=Works%2F%E8%AF%95.md%23part'
    draft.write_text('# 短片\n**当前共识** 再核镜头\n## 先定分镜\n> 留下背影\n保留第一镜。\n## 改转场\n> 慢一点\n已调整。\n[回到笔记]('+home_url+')',encoding='utf8')
    draft.write_text(draft.read_text(encoding='utf8').replace('保留第一镜。',
        '保留第一镜。\n'+'\n'.join(f'镜头 {n} · 复查画面衔接。' for n in range(1,19))),encoding='utf8')
    host=root/'test.html'
    host.write_text('<!doctype html><body style="margin:0"><div id="root" style="height:100vh;user-select:none"></div></body>')
    p=browser.new_page(offline=True,viewport=dict(width=1440,height=900))
    p.set_default_timeout(4000)
    errors=[]
    p.on('pageerror',lambda e:errors.append(str(e)))
    p.goto(host.as_uri())
    lost=[]
    messages=[dict(seq=1,id='m1',body='讨论原话',sender_id='S901')]
    reminders=[]
    def ask(op,value=None):
        if op=='cat':return dict(messages=messages) if value else dict(rooms=[dict(title='演练',message_count=1,id='room-test')])
        if op=='cat_post':
            assert value['room']=='room-test'
            assert value['reply']==('m1' if not reminders else '')
            reminders.append(value['notify'])
            messages.append(dict(seq=len(messages)+1,id=value['id'],body=value['body'],sender_id='human'))
            return dict(ok=True)
        if op=='feedback' and value['text'] in ('投递前中断','提醒前中断'):
            from unittest.mock import patch
            step='send_mail_source' if value['text']=='投递前中断' else 'request_mail_activation'
            with patch('feedback.'+step,side_effect=OSError('failed')):
                return reader.request(op,value)
        if op=='feedback' and value['text']=='模拟丢回执':
            reader.request(op,value)
            lost.append(value['id'])
            raise OSError('响应中断')
        return reader.request(op,value)
    p.expose_function('ask',ask)
    # Outside Obsidian only: supply the same Markdown-to-DOM boundary with
    # plain CommonMark. The shipped plugin uses the desktop renderer.
    parser = MarkdownIt('commonmark', {'html': False, 'breaks': True}).enable('table')
    p.expose_function('markup', parser.render)
    files={f.name:f.read_text(encoding='utf8') for f in board.iterdir() if f.suffix in ('.js','.css')}
    snap=reader.snapshot()
    p.evaluate("""({files,snap})=>{
       const load=name=>{const mod={};Function('module',files[name])(mod);return mod.exports}
       const shadow=document.querySelector('#root').attachShadow({mode:'open'})
       const style=document.createElement('style');style.textContent=files['style.css']+files['card.css'];shadow.append(style)
       window.opened=[]
       const open=load('open.js')({openExternal:async url=>opened.push(url)})
       window.board=load('canvas.js')(shadow,{open,read:load('reading.js'),
         renderMarkdown:async(text,el)=>{el.innerHTML=await window.markup(text)},
         cat:load('cat.js'),annotate:load('opinion.js'),ask:window.ask,
         requireCat:()=>{if(window.offline)throw Error('CAT 未启用')},
         legacy:localStorage,methods:()=>({methods:async()=>[{title:"示例技能",path:"example.md",original:async()=>"参考内容"}]})})
       board.update(snap)
    }""",dict(files=files,snap=snap))
    card=p.locator('[data-node="work:2101/Works/topic.md"]')
    expect(card).to_have_count(1)
    expect(card).to_contain_text('S901 · S902 · S911')
    # Finishing a native turn updates the label, not the card a person is reading.
    badge=p.locator('[data-node="S901"] .identity small')
    same_card=p.locator('[data-node="S901"]').element_handle()
    p.evaluate("board.presence({S901:'ended_error'})")
    expect(badge).to_have_text('异常结束')
    assert same_card.evaluate('el => el.isConnected')
    p.evaluate("board.presence({S901:'active'})")
    expect(badge).to_have_text('活跃')
    p.evaluate("board.presence({S901:'unknown'})")
    assert same_card.evaluate('el => el.isConnected')
    p.get_by_text('全览',exact=True).click()
    capture(p,'seven')
    p.evaluate("board.focusTarget('S901')")
    # Drag across actual glyphs. Intercept copy so the test leaves the user's clipboard alone.
    def check_copy(label,preview=False):
        x,y,end,text=label.evaluate("""el=>{
            const range=document.createRange(),node=el.firstChild
            range.setStart(node,0)
            range.setEnd(node,Math.min(4,node.length))
            const r=range.getBoundingClientRect()
            window.copied=''
            document.addEventListener('copy',e=>{
                e.preventDefault()
                window.copied=window.getSelection().toString()
            },{once:true})
            return [r.left+1,r.top+r.height/2,r.right-1,range.toString()]
        }""")
        before=label.bounding_box()
        p.mouse.move(x,y)
        p.mouse.down()
        p.mouse.move(end,y,steps=8)
        p.mouse.up()
        assert label.bounding_box()==before,'Selecting text moved the node'
        if not preview:expect(p.locator('.panel')).to_be_hidden()
        p.keyboard.press('Control+c')
        assert p.evaluate('window.copied')==text,(label,text,p.evaluate('window.copied'))
        p.evaluate('window.getSelection().removeAllRanges()')
    # Obsidian prevents selection on the host. Both preview types must opt back in.
    (root/'项目 2101/Works/sample.txt').write_text('原文可以直接摘录',encoding='utf8')
    (root/'项目 2101/Works/topic.md').write_text('正文可以直接摘录\n[阅读文本](sample.txt)\n**[定位作品]('+lite+')**',encoding='utf8')
    card.get_by_text('topic.md ↗',exact=True).click()
    check_copy(p.locator('.reading article .line').first,preview=True)
    assert p.evaluate('opened')==[]
    p.get_by_text('定位作品',exact=True).click()
    expect(p.locator('.alert')).to_be_empty()
    assert p.evaluate('opened')==[lite]
    p.get_by_text('阅读文本',exact=True).click()
    check_copy(p.locator('.panel article pre').first,preview=True)
    p.get_by_text('关闭',exact=True).click()
    print('PASS select and copy Markdown and TXT in the reader')
    copy_target=p.locator('[data-node="S901"]')
    check_copy(copy_target.locator('h2'))
    check_copy(copy_target.locator('.identity b'))
    check_copy(card.locator('.work-head small'))
    check_copy(card.get_by_text('topic.md ↗',exact=True))
    print('PASS node text selection and Ctrl+C without moving or opening a card')
    # A long manuscript and its history scroll without moving the bottom-right composer.
    (root/'项目 2101/Works/topic.md').write_text('# 第四章 · 分镜稿\n\n第一镜保留背影。\n镜头移到车窗，等列车出站后再转场。\n\n'
        +'\n'.join(f'## 镜头 {n}\n核对字幕和画面切换的时间。' for n in range(2,42)),encoding='utf8')
    card.get_by_text('对照',exact=True).click()
    result=p.locator('.reading>article')
    history=p.locator('.reading>details')
    expect(history.locator('.intent')).to_have_count(3)
    expect(history).to_contain_text('再核镜头')
    expect(history.locator('.turn').last).to_be_in_viewport()
    expect(history.locator('select')).to_have_value('S911/copy')
    capture(p,'compare')
    history.locator('select').select_option('S901/copy')
    expect(history.locator('.byline').first).to_be_in_viewport()
    history.locator('select').select_option('S911/copy')
    expect(history.locator('.turn').last).to_be_in_viewport()
    history.get_by_text('最初',exact=True).click()
    expect(history.locator('.story h2')).to_be_in_viewport()
    expect(history.locator('.turn').last).not_to_be_in_viewport()
    history.get_by_text('最近',exact=True).click()
    expect(history.locator('.turn').last).to_be_in_viewport()
    assert result.evaluate('n=>n.scrollTop')==0
    history.get_by_text('回到笔记',exact=True).first.click()
    assert p.evaluate('opened')==[lite,home_url]
    composer=p.locator('.reading .comment')
    field=composer.get_by_role('textbox',name='作品批注')
    expect(composer.locator('.audience input:checked')).to_have_count(0)
    expect(composer.locator('.audience input')).to_have_count(3)
    expect(composer.locator('select')).to_have_count(0)
    expect(composer.locator('input:not([type=checkbox])')).to_have_count(0)
    expect(composer.locator('.comment-log, details')).to_have_count(0)
    a,b,c=result.bounding_box(),history.bounding_box(),composer.bounding_box()
    assert a['x']+a['width']<=b['x']+1 and a['height']>500
    assert abs(c['x']-b['x'])<2 and b['y']+b['height']<=c['y']+1
    assert abs(a['y']+a['height']-c['y']-c['height'])<2
    expect(field).to_be_in_viewport(ratio=1)
    field.fill('这段保留')
    expect(composer.locator('.primary')).to_be_disabled()
    expect(composer.get_by_text('仅记录',exact=True)).to_be_enabled()
    fixed=field.bounding_box()
    result.evaluate('n=>n.scrollTop=640')
    history.evaluate('n=>n.scrollTop=130')
    assert result.evaluate('n=>n.scrollTop')==640
    assert history.evaluate('n=>n.scrollTop')>0
    assert field.bounding_box()==fixed
    expect(field).to_be_focused()
    expect(field).to_have_value('这段保留')
    for _ in range(2):
        history.locator(':scope > summary').click()
        expect(field).to_have_value('这段保留')
        assert field.bounding_box()==fixed
        assert result.evaluate('n=>n.scrollTop')==640
    p.set_viewport_size(dict(width=660,height=850))
    a,b=result.bounding_box(),history.bounding_box()
    assert b['y']+b['height']<=a['y']+1 and b['height']>200
    field.scroll_into_view_if_needed()
    expect(field).to_be_in_viewport()
    expect(field).to_have_value('这段保留')
    composer.locator('.audience input').first.check()
    # Jump across projects without choosing a new recipient or losing a draft.
    p.evaluate("board.focusTarget('S961/other')")
    expect(p.locator('.panel')).to_be_hidden()
    expect(p.locator('[data-node="S961"] .linked-task h3')).to_have_text('第二项')
    expect(p.locator('.linked-task h3')).to_be_in_viewport()
    expect(p.locator('.node.selected')).to_have_count(0)
    for key,position in snap['layout'].items():
        node=p.locator(f'[data-node="{key}"]')
        if node.count():
            assert node.evaluate('n=>parseFloat(n.style.left)')==position['x']
    assert not snap['errors'] and not any(a['error'] for a in snap['people'])
    expect(p.locator('footer')).to_contain_text('7 个项目')
    assert len(snap['roots'])==7
    for pid in snap['roots']:
        assert p.locator('.node .role').filter(has_text=pid).count()==2
    p.evaluate("board.focusTarget('S961/copy')")
    expect(p.locator('.linked-task h3')).to_have_text('拍摄计划')
    capture(p,'focus')
    p.evaluate("board.focusTarget('S990/T1')")
    expect(p.locator('.node.highlighted')).to_have_attribute('data-node','rooter-001')
    expect(p.locator('.linked-task h3')).to_have_text('核对项目入口')
    p.evaluate("board.focusTarget('S901')")
    expect(p.locator('.node.highlighted')).to_have_attribute('data-node','S901')
    assert p.evaluate("""()=>{try{board.focusTarget('S901/gone')}catch(e){return e.message}}""").startswith('未找到')
    expect(p.locator('.node.highlighted')).to_have_attribute('data-node','S901')
    p.set_viewport_size(dict(width=1440,height=900))
    p.evaluate("board.focusTarget('S901')")
    assert copy_target.evaluate('n=>parseFloat(n.style.top)')==snap['layout'].get('S901',{'y':0})['y']
    card.get_by_text('对照',exact=True).click()
    expect(field).to_have_value('这段保留')
    expect(composer.locator('.audience input').first).to_be_checked()
    composer.locator('.audience input').first.uncheck()
    print('PASS seven projects, deep links, same task ids, no recipient changes and draft recovery')
    field.fill('')
    print('PASS fixed right composer, independent reading, narrow draft')
    p.get_by_text('关闭',exact=True).click()
    member=p.locator('[data-node="S911"]')
    p.evaluate("board.focusTarget('S911')")
    expect(member.locator('.ops')).to_be_in_viewport()
    member.locator('.ops').get_by_text('意图稿',exact=True).click()
    expect(p.locator('.intent')).to_have_count(1)
    expect(p.locator('.intent .byline')).to_contain_text('S911')
    expect(p.locator('.intent')).to_contain_text('再核镜头')
    p.get_by_text('关闭',exact=True).click()
    p.evaluate("board.focusTarget('S901')")
    card.get_by_text('意图稿',exact=True).click()
    expect(p.locator('.panel .intent')).to_have_count(3)
    expect(p.locator('.panel textarea')).to_have_count(0)
    expect(p.locator('.panel')).to_contain_text('再核镜头')
    expect(p.locator('.intent .story .turn')).to_have_count(2)
    expect(p.locator('.intent blockquote').first).to_have_text('留下背影')
    expect(p.locator('.intent .story strong')).to_have_text('当前共识')
    expect(p.locator('.intent details[open]')).to_have_count(0)
    p.get_by_text('交付时的原文',exact=True).click()
    p.locator('.panel summary').filter(has_text='确认分镜').click()
    expect(p.locator('.panel')).to_contain_text('先看分镜')
    p.get_by_text('关闭',exact=True).click()
    card.get_by_text('topic.md ↗',exact=True).click()
    p.locator('.panel summary').first.click()
    expect(p.locator('.panel .intent')).to_have_count(3)
    p.locator('.panel summary').first.click()
    checks=p.locator('.audience input')
    expect(checks).to_have_count(3)
    expect(p.locator('.audience input:checked')).to_have_count(0)
    expect(p.locator('.comment select')).to_have_count(0)
    expect(p.locator('.comment input:not([type=checkbox])')).to_have_count(0)
    expect(p.locator('.comment .comment-log, .comment details')).to_have_count(0)
    box=p.locator('textarea')
    # Old drafts keep their words, recipients and pending marker after fields were removed.
    box.fill('原话')
    p.locator('.panel summary').first.click()
    expect(box).to_have_value('原话')
    p.get_by_text('关闭',exact=True).click()
    p.evaluate('''() => {
        const key=Object.keys(localStorage).find(k=>k.startsWith('paoe.system.draft.'))
        const draft=JSON.parse(localStorage[key])
        draft.note='内容稿.md'
        draft.pin='旧定位'
        draft.kind='请修改'
        draft.pending='board-'+'f'.repeat(32)
        draft.tasks='S901/retired'
        draft.to=['S901']
        draft.notify=[]
        localStorage[key]=JSON.stringify(draft)
    }''')
    card.get_by_text('topic.md ↗',exact=True).click()
    expect(box).to_be_editable()
    expect(box).to_have_value('原话')
    expect(checks).to_have_count(3)
    expect(checks.first).to_be_checked()
    expect(p.locator('.comment input:not([type=checkbox])')).to_have_count(0)
    expect(p.locator('.comment')).to_contain_text('草稿已恢复')
    expect(p.locator('.comment')).not_to_contain_text('正核对原号')
    assert not list(root.glob('项目 */Workstations/*/mailbox/*.md'))
    box.fill('保留开头')
    p.get_by_text('仅记录',exact=True).click()
    expect(p.locator('.comment')).to_contain_text('已留注')
    expect(box).to_have_value('')
    assert not list(root.glob('项目 */Workstations/*/mailbox/*.md'))
    journal=root/'项目 2101/Works/作品批注.md'
    rows=entries(journal)
    assert len(rows)==1 and rows[0]['kind']=='意见',rows
    assert rows[0]['to']==[] and rows[0]['notify']==[],rows
    assert set(rows[0]['tasks'])=={'S901/copy','S902/copy','S911/copy'},rows
    checks.first.uncheck()
    checks.nth(1).check()
    checks.nth(2).check()
    for i in range(2):
        box.fill('改第二页')
        p.locator('.primary').click()
        expect(box).to_have_value('')
        expect(p.locator('.comment')).to_contain_text('S911 · 已入箱 · 提醒未提交')
    assert len(list(root.glob('项目 */Workstations/*/mailbox/*.md')))==4
    assert not list(root.glob('项目 */Workstations/S901/mailbox/*.md'))
    rows=entries(journal)
    assert len(rows)==3,rows
    for row in rows[1:]:
        assert set(row['to'])=={'S902','S911'} and set(row['notify'])=={'S902','S911'},row
        assert set(row['tasks'])=={'S901/copy','S902/copy','S911/copy'},row
    expect(p.locator('.comment details')).to_have_count(0)
    expect(p.locator('.comment .comment-log')).to_have_count(0)
    expect(composer).to_be_in_viewport()
    expect(field).to_be_in_viewport(ratio=1)
    p.get_by_text('全选',exact=True).click()
    expect(p.locator('.audience span label:first-child input:checked')).to_have_count(3)
    p.get_by_text('清空',exact=True).click()
    expect(p.locator('.audience input:checked')).to_have_count(0)
    if len(sys.argv)>1:p.screenshot(path=sys.argv[1])
    p.get_by_text('关闭',exact=True).click()
    card.get_by_text('topic.md ↗',exact=True).click()
    checks.first.check()
    box.fill('保留一段草稿')
    # A pan or a selection must not dismiss the panel. A tap on free space
    # returns to the same viewport and leaves the draft available on reopen.
    panel=p.locator('.panel')
    stage=p.locator('.stage')
    scene=p.locator('.scene')
    # The two participants can be far apart in an existing layout. Use the
    # overview and pan S902 into the visible strip beside the manuscript.
    stage.focus()
    p.keyboard.press('f')
    member=p.locator('[data-node="S902"] .main')
    point=member.bounding_box()
    stage.evaluate('(n,p)=>n.dispatchEvent(new WheelEvent("wheel",{deltaX:p.x-240,deltaY:p.y-200}))',point)
    rect=stage.bounding_box()
    x,y=rect['x']+12,rect['y']+12
    p.mouse.move(x,y)
    p.mouse.down()
    p.mouse.move(x+18,y+9,steps=3)
    p.mouse.up()
    expect(panel).to_be_visible()
    member.click(position=dict(x=16,y=20),modifiers=['Control'])
    expect(panel).to_be_visible()
    selection=p.locator('[data-node="S902"].selected')
    expect(selection).to_have_count(1)
    view=scene.evaluate('s=>s.style.transform')
    p.keyboard.down('Control')
    p.mouse.click(x,y)
    p.keyboard.up('Control')
    expect(panel).to_be_visible()
    p.mouse.click(x,y)
    expect(panel).to_be_hidden()
    expect(selection).to_have_count(1)
    assert scene.evaluate('s=>s.style.transform')==view
    member.click(position=dict(x=16,y=20),modifiers=['Control'])
    card.get_by_text('topic.md ↗',exact=True).click()
    expect(box).to_have_value('保留一段草稿')
    p.get_by_text('System 画板',exact=True).click()
    expect(panel).to_be_hidden()
    assert scene.evaluate('s=>s.style.transform')==view
    card.get_by_text('topic.md ↗',exact=True).click()
    expect(box).to_have_value('保留一段草稿')
    expect(checks.first).to_be_checked()
    box.fill('模拟丢回执')
    p.locator('.primary').click()
    expect(p.locator('.comment')).to_contain_text('原意见已经保存')
    expect(box).to_have_value('')
    expect(p.locator('.comment details')).to_have_count(0)
    assert len(lost)==1 and len(list(root.glob('项目 */Workstations/*/mailbox/*.md')))==5
    # A request interrupted before first delivery can be repaired from the current delivery notice.
    checks.first.check()
    for message,repair in [('投递前中断','原号补缺'),('提醒前中断','只补提醒 S901')]:
        box.fill(message)
        p.locator('.primary').click()
        expect(box).to_have_value('')
        expect(p.locator('.comment')).to_contain_text('原意见已经保存')
        p.get_by_text(repair,exact=True).click()
        expect(p.locator('.comment')).to_contain_text('S901 · 已入箱 · 提醒未提交')
    p.get_by_text('关闭',exact=True).click()
    p.evaluate("board.focusTarget('S901')")
    person=p.locator('[data-node="S901"] .main')
    person.click(button='right')
    p.get_by_text('选择参考',exact=True).click()
    p.get_by_text('技能',exact=True).click()
    p.get_by_text('示例技能',exact=True).click()
    p.get_by_text('附到原话',exact=True).click()
    expect(p.locator('.panel input[placeholder]')).to_have_value('示例技能 · example.md')
    p.locator('.panel textarea').fill('私信原话')
    p.get_by_text('发送留言',exact=True).click()
    expect(p.locator('.panel')).to_contain_text('S901 · 已入箱')
    p.get_by_text('关闭',exact=True).click()
    p.evaluate("board.focusTarget('S902')")
    p.locator('[data-node="S902"] .main').click(modifiers=['Control'])
    p.evaluate("board.focusTarget('S901')")
    expect(selection).to_have_count(1)
    person.locator('button[aria-expanded]').click()
    check_copy(copy_target.locator('.detail h3').first)
    p.locator('[data-node="S901"] .detail').get_by_text('邀请加入',exact=True).first.click()
    p.locator('.panel textarea').fill('一起检查')
    p.get_by_text('发送加入协作',exact=True).click()
    expect(p.locator('.panel')).to_contain_text('S902 · 已入箱')
    p.get_by_text('关闭',exact=True).click()
    p.get_by_role('button',name='CAT',exact=True).click()
    p.locator('.panel article button').first.click()
    p.get_by_text('回复',exact=True).click()
    p.locator('.panel textarea').fill('回复原消息')
    p.evaluate('window.offline=true')
    p.get_by_text('发送到原房间 · 不提醒',exact=True).click()
    expect(p.locator('.alert')).to_contain_text('未启用')
    expect(p.locator('.panel textarea')).to_be_editable()
    assert not reminders
    p.evaluate('window.offline=false')
    p.get_by_text('发送到原房间 · 不提醒',exact=True).click()
    expect(p.locator('.panel')).to_contain_text('已在原房间读到第 2 条')
    assert reminders==[False]
    notify=p.get_by_label('同时提醒房内参与者')
    notify.check()
    p.locator('.panel textarea').fill('本条需要接手')
    p.get_by_text('发送并提醒房内参与者',exact=True).click()
    expect(p.locator('.panel')).to_contain_text('已在原房间读到第 3 条')
    expect(notify).not_to_be_checked()
    p.locator('.panel textarea').fill('@S901 只作记录')
    p.get_by_text('发送到原房间 · 不提醒',exact=True).click()
    expect(p.locator('.panel')).to_contain_text('已在原房间读到第 4 条')
    assert reminders==[False,True,False]
    p.get_by_text('关闭',exact=True).click()
    # Legacy items are still readable with no project UI installed.
    p.evaluate("""()=>{
        localStorage.setItem('poe.cat.draft.old-room','未发的讨论')
        localStorage.setItem('poe.collab.2101','原协作草稿')
        localStorage.setItem('paoe-board-readonly:2101:receipts:old','旧单回执')
    }""")
    save(root/'项目 2101/.obsidian/plugins/paoe-board-readonly/data.json',{'publications':'Works/show'})
    p.get_by_text('旧版记录',exact=True).click()
    p.get_by_text('CAT 草稿 · old-room',exact=True).click()
    expect(p.get_by_text('未发的讨论',exact=True)).to_be_visible()
    p.get_by_text('2101',exact=True).click()
    for key,body in [('poe.collab.2101','原协作草稿'),('paoe-board-readonly:2101:receipts:old','旧单回执')]:
        p.get_by_text(key,exact=True).click()
        expect(p.get_by_text(body,exact=True)).to_be_visible()
    p.get_by_text('查看历史展示',exact=True).first.click()
    expect(p.locator('.panel')).to_contain_text('范围待核')
    assert len(messages)==4
    print('PASS CAT opt-in only, legacy draft, collaboration, receipt and historical publication')
    # The author's two results used to share the center of the teammate link.
    p.get_by_text('关闭',exact=True).click()
    person.locator('button[aria-expanded=true]').click()
    by_id={a['id']:a for a in snap['people']}
    lead,peer=by_id['S901'],by_id['S902']
    snap['people']=[lead,peer]
    for t,ref in zip(lead['tasks'],('A','B')):
        t.update(present='Works/'+ref+'.md',work=ref,links=[])
    lead['tasks'][0]['links']=[dict(home='S902',task='copy',kind='wait')]
    peer['tasks'][0]['present']=''
    snap['layout']={k:dict(x=x,y=y) for k,x,y in [
        ('S901',0,250),('S902',480,250),('work:A',500,0),('work:B',1040,540)]}
    # Seed the same positions on disk so a measurement reply retains the test coordinates.
    import json
    reader.layout_file.write_text(json.dumps(snap['layout']),encoding='utf8')
    p.evaluate('data=>board.update(data)',snap)
    def wires():
        return p.locator('.wires path').evaluate_all('''paths=>paths.map(p=>{
           const a=p.getPointAtLength(0),b=p.getPointAtLength(p.getTotalLength())
           const line=getComputedStyle(p)
           return [parseFloat(line.strokeWidth),line.strokeDasharray!=='none',a.x,a.y,b.x,b.y]
        })''')
    edges=wires()
    assert len(edges)==3,edges
    wait,=[e for e in edges if e[1]]
    assert all(e[0]<wait[0] for e in edges if e!=wait),edges
    starts=[(x,y) for e in edges for x,y in (e[2:4],e[4:]) if 0<=x<=400 and 250<=y<=464]
    assert len(set(starts))==3,edges
    # A long work wire must not disappear behind S902 and emerge as its own.
    assert p.locator('.wires path').evaluate_all('''paths=>paths.every(p=>{
        for(let d=0;d<p.getTotalLength();d++){
            const {x,y}=p.getPointAtLength(d)
            if(480<x && x<880 && 250<y && y<464)return false
        }
        return true
    })''')
    assert all(x in (0,400) or y in (250,464) for x,y in starts),starts
    p.evaluate("()=>board.position({'work:A':{x:0,y:0}})")
    assert wires()!=edges
    print('PASS distinct work anchors, heavier dashed collaboration, repositioning')
    print('PASS receipt and reminder repair, reference picker, contact, invite, CAT reply (mock room)')
    cat=copy_target.locator('.art').bounding_box()
    x,y=cat['x']+cat['width']/2,cat['y']+cat['height']/2
    p.mouse.move(x,y)
    p.mouse.down()
    p.mouse.move(x+28,y,steps=5)
    p.mouse.up()
    assert copy_target.locator('.art').bounding_box()['x']>cat['x']+20
    # The optional onRecorded hook fires once after the feedback write succeeds.
    hook=p.evaluate("""async source=>{
      const mod={};Function('module',source)(mod)
      const opinion=mod.exports
      const host=document.createElement('div');document.body.append(host)
      const view={body:document.createElement('div')};host.append(view.body)
      const el=(tag,cls='',text='')=>{const e=document.createElement(tag);e.className=cls;e.textContent=text;return e}
      const button=(text,fn,cls='')=>{const e=el('button',cls,text);e.onclick=async ev=>{ev.stopPropagation();await fn(ev)};return e}
      const store={},legacy={getItem:k=>store[k]??null,setItem:(k,v)=>store[k]=String(v),removeItem:k=>delete store[k]}
      let recorded=0;const requests=[]
      const api={
        legacy,
        ask:async(op,value)=>{
          if(op==='history')return []
          if(op==='feedback'){requests.push(value);return {id:value.id,deliveries:[]}}
          throw Error('unexpected '+op)
        }
      }
      const people=[{id:'S901',staff:'S901',pid:'2101',tasks:[
        {id:'t1',title:'T1',work:'2101/Works/a.md'},{id:'t2',title:'T2',work:'2101/Works/a.md'}]}]
      opinion({view,d:{version:'v1',url:'https://example.test/a.md',pid:'2101'},source:{pid:'2101',ref:'Works/a.md'},
        scope:{work:'2101/Works/a.md',task:''},people,api,el,button,error:e=>{throw e},showDelivery:()=>{},
        onRecorded:()=>recorded++})
      const comment=host.querySelector('.comment'),ta=comment.querySelector('textarea')
      ta.value='只写原话';ta.dispatchEvent(new Event('input',{bubbles:true}))
      const check=comment.querySelector('.audience input[type=checkbox]')
      check.checked=true;check.dispatchEvent(new Event('change',{bubbles:true}))
      comment.querySelector('button.primary').click()
      await new Promise(r=>setTimeout(r,60))
      const result={recorded,request:requests[0],remaining:ta.value,status:comment.querySelector('.line')?.textContent,
        selects:comment.querySelectorAll('select').length,otherInputs:comment.querySelectorAll('input:not([type=checkbox])').length}
      host.remove()
      return result
    }""",files['opinion.js'])
    assert hook['recorded']==1,hook
    assert hook['request']['kind']=='意见' and hook['request']['tasks']==['S901/t1','S901/t2'],hook
    assert hook['request']['to']==['S901'] and hook['request']['notify']==['S901'],hook
    assert hook['remaining']=='' and '已留注' in hook['status'],hook
    assert hook['selects']==0 and hook['otherInputs']==0,hook
    print('PASS onRecorded hook and auto related task attachment')
    from markdown_case import check_markdown
    check_markdown(p,reader,root,capture)
    print('PASS Markdown tables, bold, lists, inline code, links and safe HTML')
    from shared_case import check_shared
    check_shared(p,reader,root,capture)
    assert not errors,errors
    print('PASS shared work, plain note form, recipient reminders, auto tasks, old drafts, lost receipt and repair')
    p.close()

if __name__=='__main__':
    with TemporaryDirectory() as tmp,sync_playwright() as pw:
        browser=pw.chromium.launch()
        try:run(fixture(Path(tmp)),browser)
        finally:browser.close()
