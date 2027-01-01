"""Offline end-to-end desktop tests. Run python -B tests/ui/test_desktop.py."""
import os
from pathlib import Path
import unittest
from playwright.sync_api import expect, sync_playwright
from fixture import EXAMPLE, Demo, LATEST, NOTES, WORK, PROJECT, digest, serve


class DesktopCase(unittest.TestCase):
    fixture=Demo
    @classmethod
    def setUpClass(cls):
        cls.playwright=sync_playwright().start()
        cls.browser=cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.demo=self.fixture()
        self.service=serve(self.demo)
        self.url=self.service.__enter__()
        self.addCleanup(self.service.__exit__,None,None,None)
        self.assertIn(int(self.url.rsplit(':',1)[1]),range(49152,65536))
        self.page=p=self.browser.new_page(viewport={'width':1440,'height':900},locale='zh-CN')
        self.addCleanup(p.close)
        self.issues=[]
        p.on('pageerror',lambda e:self.issues.append(str(e)))
        p.on('console',lambda m:self.issues.append(m.text) if m.type=='error' and '409' not in m.text and 'ERR_INCOMPLETE_CHUNKED_ENCODING' not in m.text else None)
        p.route('**/*',lambda route:route.continue_() if route.request.url.startswith(self.url+'/') else self.forbid(route))
        p.set_default_timeout(4000)
        self.find=p.locator
        self.click=lambda label:p.get_by_role('button',name=label,exact=True).click()
        self.tool=lambda label:self.find('.review-tools').get_by_role('button',name=label,exact=True).click()

    def forbid(self,route):
        self.issues.append('external request '+route.request.url)
        route.abort()

    def tearDown(self):
        self.assertFalse(self.issues)
        self.assertFalse(self.find('.alert').is_visible(),self.find('.alert').text_content() if self.find('.alert').count() else '')

    def start(self,cold=False):
        if not cold:
            for name in ['山谷来信','春季影展']:
                self.demo.add(dict(name=name,path=(EXAMPLE/name).as_posix()))
        self.page.goto(self.url+'/#token=fixture')
        expect(self.find('dialog.onboarding' if cold else '.node').first).to_be_visible()
        self.assertEqual(self.page.url,self.url+'/')
        self.assertTrue(self.page.context.cookies()[0]['httpOnly'])

    def shot(self,name):
        if folder:=os.environ.get('BOARD_SHOTS'):
            self.page.screenshot(path=Path(folder)/(name+'.png'),animations='disabled')

    def work(self):
        self.find('.work').filter(has_text='山谷来信').get_by_text('对照',exact=True).click()
        expect(self.find('.story')).to_contain_text('挪到清晨')
        expect(self.find('.comment')).to_be_hidden()


class DesktopTests(DesktopCase):
    def test_skin_packs(self):
        self.demo.readonly=True
        self.start()
        original=self.find('.scene').evaluate('e=>e.style.transform')
        size=self.find('.node').first.evaluate('e=>[e.offsetWidth,e.offsetHeight]')
        menu=self.find('.appearance select')
        self.assertEqual(menu.evaluate('e=>Array.from(e.options, o=>o.value).slice(0,3)'),
                         ['swiss-light','film-negative','vfd-console'])
        for skin in ['swiss-light','film-negative','vfd-console','slate-dark','warm-paper','pixel-studio','glass-aurora','terminal-amber']:
            menu.select_option(skin)
            expect(self.find('#app')).to_have_attribute('data-skin',skin)
            expect(self.find('.node[data-presence=active] .bongo-desk').first).to_be_visible()
            expect(self.find('.node[data-presence=sleeping] .bongo-left').first).to_be_hidden()
            self.assertTrue(self.find('.bongo').first.evaluate('el=>!el.getAnimations({subtree:true}).length'))
            self.assertEqual(original,self.find('.scene').evaluate('e=>e.style.transform'))
            self.assertEqual(size,self.find('.node').first.evaluate('e=>[e.offsetWidth,e.offsetHeight]'))
            if skin=='glass-aurora':
                expect(self.find('.node').first).to_have_css('backdrop-filter','blur(12px)')
            if skin=='pixel-studio':
                self.assertIn('border.svg',self.find('.node').first.evaluate('e=>getComputedStyle(e).borderImageSource'))
            await_art="""async e=>{await document.fonts.ready; const url=getComputedStyle(e).backgroundImage.slice(5,-2)
                const img=new Image();img.src=url;await img.decode()}"""
            self.find('.stage').evaluate(await_art)
            self.shot('skin-'+skin)
        self.assertFalse(any(k=='skins/active' for k,_ in self.demo.log))

    def test_onboard(self):
        self.start(cold=True)
        p=self.page
        self.shot('wizard')
        self.click('下一步')
        self.click('选择文件夹')
        expect(self.find('.project-input input')).to_have_value(str(EXAMPLE/'山谷来信'))
        self.click('＋ 添加另一个文件夹')
        self.find('.project-input input').nth(1).fill((EXAMPLE/'山谷来信').as_posix())
        self.click('接入项目')
        expect(self.find('.form-error')).to_contain_text('只需添加一次')
        self.find('.project-input input').nth(1).fill((EXAMPLE/'春季影展').as_posix())
        self.click('接入项目')
        expect(self.find('.clients')).to_be_visible()
        self.shot('wizard-host')
        self.click('进入工作区')
        expect(self.find('.onboarding')).to_have_count(0)
        expect(self.find('.node:not(.work)')).to_have_count(6)
        expect(self.find('.work')).to_have_count(3)
        self.assertEqual(len(self.demo.projects),2)
        self.assertFalse(any(k=='setup/wake' for k,v in self.demo.log))
        self.shot('canvas-light')
        self.check_nodes()
        pos=self.find('.scene').get_attribute('style')
        self.find('.appearance select').select_option('slate-dark')
        expect(self.find('#app')).to_have_attribute('data-skin','slate-dark')
        self.assertEqual(self.demo.active,'slate-dark')
        self.assertEqual(pos,self.find('.scene').get_attribute('style'))
        self.shot('canvas-dark')
        self.click('山谷来信')
        expect(self.find('.node:not(.work)')).to_have_count(4)
        self.find('.appearance select').select_option('swiss-light')
        expect(self.find('#app')).to_have_attribute('data-skin','swiss-light')
        self.shot('focus')
        self.click('全部项目')
        self.click('任务清单')
        expect(self.find('.task-row')).to_have_count(6)
        self.shot('list-view')
        self.shot('list-view-v2')
        self.find('.task-row').first.click()
        expect(self.find('.md-preview')).to_contain_text('第一天')
        self.click('关闭')
        p.keyboard.press('Control+k')
        p.get_by_placeholder('查找项目、成员、任务或作品').fill('入口导视')
        self.shot('jump')
        p.keyboard.press('Enter')
        expect(self.find('.linked-task')).to_contain_text('展览入口')
        expect(self.find('.pages')).to_be_hidden()
        self.click('折叠导航')
        expect(self.find('.shell')).to_have_class('shell compact')
        self.click('展开导航')
        p.keyboard.press('f')
        self.shot('jump-target')

    def check_nodes(self):
        rects=self.find('.node').evaluate_all('(rows)=>rows.map(n=>n.getBoundingClientRect().toJSON())')
        stage=self.find('.stage').bounding_box()
        for i,a in enumerate(rects):
            self.assertGreaterEqual(a['left'],stage['x'])
            self.assertGreaterEqual(a['top'],stage['y'])
            self.assertLessEqual(a['right'],stage['x']+stage['width'])
            self.assertLessEqual(a['bottom'],stage['y']+stage['height'])
            for b in rects[:i]:
                self.assertFalse(a['left']<b['right'] and a['right']>b['left'] and a['top']<b['bottom'] and a['bottom']>b['top'])
        widths=self.find('.wires path').evaluate_all('(rows)=>rows.map(n=>parseFloat(getComputedStyle(n).strokeWidth))')
        self.assertEqual(set(widths),{2.5})
        self.assertEqual(self.find('.work[data-owners]').count(),self.find('.work').count())

    def test_markdown_comment_lines_only_in_preview(self):
        marker='<!-- asset_id=local:0123456789abcdef0123456789abcdef -->'
        source='\n'.join([
            '开头',marker,'下句','  <!-- 隐藏的独行备注 -->  ','段末',
            '文中 <!-- 例子 --> 保留','<!-- 甲 -->正文<!-- 乙 -->',
            '`<!-- 行内代码 -->`','    <!-- 缩进示例 -->','<!-- 未闭合',
            '```md',marker,'```','~~~','<!-- 围栏示例 -->','~~~',
            '| 片段 | 用时 |','| --- | --- |','| 开场 | 七秒 |','<!-- 表尾 | 备注 -->',
            '<b>纯文字</b>','','<!-- 末行备注 -->'])
        self.demo.text=source
        self.start()
        self.work()
        preview=self.find('.md-preview')
        expect(preview.locator('pre code')).to_have_text([marker,'<!-- 围栏示例 -->'])
        self.assertEqual(preview.text_content().count(marker),1)
        self.assertNotIn('备注',preview.text_content())
        self.assertEqual(preview.locator('p').first.inner_text().splitlines()[:3],['开头','下句','段末'])
        expect(preview.locator('table tr')).to_have_count(2)
        for value in ('文中 <!-- 例子 --> 保留','<!-- 甲 -->正文<!-- 乙 -->',
                      '<!-- 行内代码 -->','<!-- 缩进示例 -->','<!-- 未闭合','<b>纯文字</b>'):
            expect(preview).to_contain_text(value)
        expect(preview.locator('b')).to_have_count(0)
        self.tool('编辑')
        expect(self.page.get_by_label('编辑原稿')).to_have_value(source)
        self.assertFalse(self.demo.mutations)

    def test_edit_current_block_without_moving_an_unsaved_draft(self):
        # Quotes add separator lines; block IDs and standalone comments disappear.
        # Identical headings must still resolve to the right source location.
        parts=['## 勘景\n\n> 现场笔记\n**第 '+str(i)+' 天**\n^day-'+str(i)+
               '\n<!-- 内部记录 -->\n\n| 镜头 | 时间 |\n| --- | --- |\n| 石桥 | 06:10 |' for i in range(48)]
        source='\n\n'.join(parts)
        self.demo.text=source.replace('\n','\r\n')
        self.start()
        self.click('任务清单')
        self.find('.task-row').first.click()
        read=self.find('.reading>article')
        field=self.page.get_by_label('编辑原稿')
        self.tool('编辑')
        expect(field).to_be_focused()
        self.assertEqual(field.evaluate('e=>[e.selectionStart,e.scrollTop]'),[0,0])
        self.tool('编辑')
        target=read.get_by_text('勘景',exact=True).nth(23)
        target.evaluate('e=>e.scrollIntoView({block:"start"})')
        self.tool('编辑')
        expect(field).to_be_focused()
        self.assertEqual(field.evaluate('e=>e.selectionStart'),source.index(parts[23]))
        self.assertTrue(field.evaluate('e=>e.scrollTop>0 && e.scrollTop+e.clientHeight<e.scrollHeight'))
        self.shot('editor-current')
        self.tool('编辑')
        expect(target).to_be_in_viewport()
        read.locator('tbody tr').nth(28).evaluate('e=>e.scrollIntoView({block:"start"})')
        self.tool('编辑')
        start=source.index('| 石桥',source.index(parts[28]))
        self.assertEqual(field.evaluate('e=>e.selectionStart'),start)
        self.page.keyboard.insert_text('备选')
        field.evaluate('(e,start)=>e.setSelectionRange(start,start+2)',start)
        self.tool('对照')
        read.evaluate('e=>e.scrollTop=0')
        self.tool('编辑')
        self.assertEqual(field.evaluate('e=>e.value.slice(e.selectionStart,e.selectionEnd)'),'备选')
        self.assertFalse(self.demo.mutations)

    def test_reflow_keeps_the_reading_block_across_tools(self):
        self.demo.text='\n\n'.join('## 第 '+str(i)+' 段\n\n'+'同一个镜头从石桥走到北坡，沿路采集环境声。'*12
                                  for i in range(60))
        self.start()
        self.click('任务清单')
        self.find('.task-row').first.click()
        read=self.find('.reading>article')
        anchor=read.get_by_text('第 37 段',exact=True)
        for width in (1024,1440,390):
            self.page.set_viewport_size(dict(width=width,height=820))
            anchor.evaluate('e=>e.scrollIntoView({block:"start"})')
            for name in ['对照','批注','编辑','编辑','批注','批注']*2:
                self.tool(name)
                if read.is_visible():
                    y=anchor.evaluate('e=>e.getBoundingClientRect().top-e.parentElement.getBoundingClientRect().top')
                    self.assertAlmostEqual(y,0,delta=1,msg=(width,name))
                else:
                    self.assertEqual(self.page.get_by_label('编辑原稿').evaluate('e=>e.selectionStart'),
                                     self.demo.text.index('## 第 37 段'))

    def check_text_position(self,selector,line):
        self.find('.reading>article').locator(selector).evaluate("""(el,line)=>{
          const text=el.firstChild, i=text.data.indexOf(line), r=document.createRange()
          r.setStart(text,i); r.setEnd(text,i+1)
          const area=el.closest('article')
          area.scrollTop+=r.getBoundingClientRect().top-area.getBoundingClientRect().top
        }""",line)
        self.tool('编辑')
        field=self.page.get_by_label('编辑原稿')
        self.assertEqual(field.evaluate('e=>e.selectionStart'),self.demo.text.replace('\r\n','\n').index(line))
        self.tool('编辑')

    def test_plain_text_edit_starts_on_the_visible_line(self):
        self.demo.text='\r\n'.join('第 '+str(i)+' 行' for i in range(200))
        self.demo.people[0]['tasks'][0]['present']='Works/录音日志.txt'
        self.start()
        self.click('任务清单')
        self.find('.task-row').first.click()
        self.check_text_position('pre','第 123 行')

    def test_long_code_and_soft_line_breaks_keep_source_lines(self):
        lines='\n'.join('第 '+str(i)+' 行' for i in range(150))
        code='\n'.join('const number'+str(i)+' = '+str(i) for i in range(100))
        self.demo.text=lines+'\n\n~~~js\n'+code+'\n~~~'
        self.start()
        self.click('任务清单')
        self.find('.task-row').first.click()
        self.check_text_position('p span:text-is("第 82 行")','第 82 行')
        self.check_text_position('pre code','const number67 = 67')

    def test_review_and_conflict(self):
        self.start()
        self.work()
        p=self.page
        self.assertEqual(self.find('.intent').count(),1)
        self.assertNotIn('^m-',self.find('.story').inner_text())
        self.assertNotIn('^scene',self.find('.md-preview').inner_text())
        expect(self.find('.md-preview table tr')).to_have_count(4)
        expect(self.find('.md-preview input:checked')).to_have_count(1)
        expect(self.find('.collaborators')).to_have_text('S001 活跃中')
        self.tool('批注')
        self.find('.audience input').first.check()
        comment=self.find('.comment textarea')
        comment.fill('请保留桥下的环境声。')
        self.shot('split-drawer')
        self.tool('编辑')
        edited=NOTES.replace('录桥下','录桥下和沿岸')
        field=p.get_by_label('编辑原稿')
        field.fill(edited)
        self.demo.text=LATEST
        self.demo.notify('file_changed',dict(pid=PROJECT,ref=WORK))
        expect(self.find('.warning')).to_be_visible()
        self.tool('对照')
        expect(comment).to_have_value('请保留桥下的环境声。')
        self.shot('split-drawer-stale')
        self.tool('编辑')
        self.click('保存原稿')
        expect(self.find('.edit-disk pre')).to_contain_text('07:35')
        expect(field).to_have_value(edited)
        self.assertEqual(self.demo.text,LATEST)
        self.assertEqual(self.demo.mutations[0]['base_sha256'],digest(NOTES))
        expect(self.find('.edit-disk mark')).to_contain_text('07:35')
        self.shot('split-drawer-conflict')
        self.click('关闭')
        self.work()
        expect(comment).to_have_value('请保留桥下的环境声。')
        self.tool('编辑')
        expect(field).to_have_value(edited)
        expect(self.find('.edit-disk pre')).to_be_visible()
        self.click('已核对，保留左侧修改')
        merged=LATEST.replace('录桥下','录桥下和沿岸')
        field.fill(merged)
        self.click('保存原稿')
        expect(self.find('.edit-actions .muted')).to_have_text('已保存')
        self.assertEqual(self.demo.mutations[-1]['base_sha256'],digest(LATEST))
        self.assertEqual(self.demo.text,merged)
        self.tool('编辑')
        expect(self.find('.md-preview')).to_contain_text('桥下和沿岸')
        self.tool('批注')
        self.click('发给 1 人')
        expect(self.find('.comment .line')).to_contain_text('已入箱')
        self.tool('对照')
        self.tool('批注')
        self.click('查看回执')
        expect(self.find('.receipts')).to_contain_text('已入箱')
        self.assertEqual(len(self.demo.comments),1)
        self.assertEqual(self.demo.comments[0]['to'],['S001'])
        self.shot('receipt')
        original_width=self.find('.panel').bounding_box()['width']
        bar=self.find('.gutter').bounding_box()
        p.mouse.move(bar['x']+2,bar['y']+150)
        p.mouse.down()
        p.mouse.move(bar['x']+152,bar['y']+150)
        p.mouse.up()
        self.assertAlmostEqual(self.find('.panel').bounding_box()['width'],original_width-150,delta=5)

    def test_return_and_reconnect(self):
        self.start()
        self.work()
        self.tool('批注')
        comment=self.find('.comment textarea')
        comment.fill('先留这句，稍后再发。')
        self.click('查看路线')
        expect(self.find('.md-preview')).to_contain_text('从南门出发')
        self.demo.text=LATEST
        self.click('←')
        expect(self.find('.warning')).to_be_visible()
        self.click('原稿已更新 · 点击刷新')
        expect(self.find('.md-preview')).to_contain_text('07:35')
        expect(comment).to_have_value('先留这句，稍后再发。')
        self.tool('编辑')
        field=self.page.get_by_label('编辑原稿')
        original=LATEST+'本地草稿。\n'
        field.fill(original)
        self.demo.notify('disconnect',{})
        expect(self.find('.connection')).to_contain_text('重连')
        self.demo.text=LATEST.replace('07:35','08:30')
        expect(self.find('.warning')).to_be_visible(timeout=8000)
        self.assertEqual(self.demo.connections,2)
        self.click('原稿已更新 · 点击刷新')
        expect(self.find('.edit-disk mark')).to_contain_text('08:30')
        expect(field).to_have_value(original)
        self.demo.text=LATEST.replace('07:35','08:50')
        self.click('已核对，保留左侧修改')
        expect(self.find('.edit-disk mark')).to_contain_text('08:50')
        self.page.once('dialog',lambda d:d.accept())
        self.click('采用右侧原稿')
        expect(field).to_have_value(self.demo.text)
        self.tool('编辑')
        expect(self.find('.md-preview')).to_contain_text('08:50')
        self.tool('对照')
        expect(comment).to_have_value('先留这句，稍后再发。')
        self.assertFalse(self.demo.mutations or self.demo.comments)

    def test_panels(self):
        self.start()
        self.click('CAT 圆桌')
        self.find('.room-list button').first.click()
        expect(self.find('.thread')).to_contain_text('北坡日出')
        self.click('回复')
        self.find('.thread textarea').fill('等一束光。')
        self.shot('cat')
        self.click('发送到原房间 · 不提醒')
        expect(self.find('.thread')).to_contain_text('已在原房间读到')
        self.assertEqual(len(self.demo.messages),2)
        expect(self.find('.room-choice')).to_contain_text('2 条消息')
        expect(self.find('.quoted-message')).to_contain_text('先拍北坡日出')
        self.shot('cat-reply')
        self.click('Mint 提醒')
        self.find('input[type=datetime-local]').fill('2099-12-31T23:00')
        self.page.get_by_placeholder('到时检查什么？').fill('确认日出准备')
        self.click('预约回看')
        expect(self.find('.reminders')).to_contain_text('确认日出准备')
        self.shot('mint')
        self.click('取消预约')
        expect(self.find('.reminders')).to_contain_text('暂无预约')
        self.click('记忆检索')
        self.page.get_by_label('检索记忆').fill('石桥')
        self.click('搜索')
        expect(self.find('.search-hit')).to_contain_text('清晨')
        self.find('.search-hit').click()
        expect(self.find('.panel article')).to_contain_text('先到石桥')
        self.shot('memory')
        self.click('关闭')
        self.click('本地服务')
        self.click('启动')
        expect(self.find('.service-row').last).to_contain_text('运行中')
        self.shot('services')
        self.click('工作区设置')
        self.click('客户端与会话')
        expect(self.find('.wake-health')).to_contain_text('尚未绑定')
        self.click('关闭')
        self.shot('settings')

    def test_room_rejection(self):
        self.start()
        self.click('CAT 圆桌')
        q=self.page.get_by_label('查找房间')
        q.fill('其他')
        expect(self.find('.room-choice')).to_be_hidden()
        q.fill('拍摄')
        self.find('.room-choice').click()
        self.demo.cat_rejection='sender_not_seated'
        draft=self.find('.thread textarea')
        draft.fill('保留这句话。')
        self.click('发送到原房间 · 不提醒')
        expect(self.find('.composer')).to_contain_text('请先加入')
        expect(draft).to_be_editable()
        expect(draft).to_have_value('保留这句话。')
        self.demo.cat_rejection='unknown'
        self.click('发送到原房间 · 不提醒')
        expect(self.find('.composer')).to_contain_text('发送结果待核')
        expect(draft).not_to_be_editable()
        self.click('刷新原房')
        expect(self.find('.composer')).to_contain_text('未确认送达')
        self.assertEqual(len([v for k,v in self.demo.log if v.get('op')=='cat_post']),2)

    def test_client_setup(self):
        self.page.context.grant_permissions(['clipboard-read','clipboard-write'])
        self.start(cold=True)
        self.click('下一步')
        self.click('选择文件夹')
        self.click('接入项目')
        expect(self.find('.clients')).to_be_visible()
        for client,driver in [('Antigravity','antigravity'),('OpenCode','opencode'),('DS-H','dsh'),('Codex','codex')]:
            self.click(client)
            self.click('复制初始化指令')
            expect(self.find('.wake-result')).to_contain_text('已复制')
            self.assertIn(driver+' · 1101/S001',self.page.evaluate('navigator.clipboard.readText()'))
        self.shot('wake-setup')
        self.click('验证连通')
        expect(self.find('.wake-health')).to_contain_text('尚未绑定')
        self.demo.connections_by_home['S001']=dict(driver='codex',state='ready')
        self.click('验证连通')
        expect(self.find('.wake-health')).to_contain_text('接收端就绪')
        self.shot('wizard-verified')
        self.click('进入工作区')
        self.click('工作区设置')
        self.click('客户端与会话')
        expect(self.find('.wake-health')).to_contain_text('接收端就绪')
        self.demo.connections_by_home['S002']=dict(driver='opencode',state='needs_repair',
                                                    reason='本地路径有变。',auto_repairable=True)
        self.find('.wake-form select').select_option('S002')
        expect(self.find('.wake-health')).to_contain_text('连接需处理')
        self.shot('client-fix')
        self.click('一键自动修复')
        expect(self.find('.wake-health')).to_contain_text('接收端就绪')
        self.demo.connections_by_home['S003']=dict(driver='dsh',state='needs_repair',
                                                    reason='请回原会话续绑。',auto_repairable=False)
        self.find('.wake-form select').select_option('S003')
        expect(self.find('.wake-form')).to_contain_text('请回原会话续绑')
        expect(self.page.get_by_role('button',name='一键自动修复')).to_have_count(0)
        self.click('复制续绑指令')
        expect(self.find('.wake-result')).to_contain_text('已复制')
        self.assertIn('1101/S003',self.page.evaluate('navigator.clipboard.readText()'))
        self.demo.connections_by_home['S004']=dict(driver='codex',state='needs_repair',
                                                   reason='已主动停止',stopped=True,auto_repairable=False)
        self.find('.wake-form select').select_option('S004')
        expect(self.find('.wake-health')).to_contain_text('已暂停')
        expect(self.find('.wake-form button:visible')).to_have_count(1)
        self.shot('client-stopped')
        calls=[v for k,v in self.demo.log if k=='setup/wake']
        self.assertEqual([v['home'] for v in calls if v['action']=='repair'],['S002'])
        self.assertFalse(any(v['action'] in ('bind','trigger') for v in calls))

    def test_connection_observations_are_not_delivery_receipts(self):
        self.demo.connections_by_home['S001']=dict(driver='dot',state='ready',reason='云桥已订阅，未发消息')
        self.start()
        self.click('工作区设置')
        self.click('客户端与会话')
        form=self.find('.wake-form')
        status=form.locator('.wake-health')
        expect(status).to_contain_text('Dot')
        expect(form).to_contain_text('云桥已订阅，未发消息')
        expect(form.locator('button:visible')).to_have_text(['验证连通'])
        expect(form.locator('details')).to_have_count(0)
        self.shot('health-dot')
        self.page.set_viewport_size(dict(width=390,height=820))
        cases=[('opencode','OpenCode','reachable','可达'),('dsh','DS-H','busy','接收端忙碌'),
               ('codex','Codex','idle','接收端空闲'),('dot','Dot','auth_error','认证失败'),
               ('opencode','OpenCode','rate_limited','请求受限'),('codex','Codex','timeout','连接超时'),
               ('dsh','DS-H','unknown','状态未知')]
        for i,(driver,name,code,label) in enumerate(cases):
            home='S002' if i%2==0 else 'S001'
            reason='本次只检查连接，未发消息。' if i<3 else '未能确认接收端，请检查连接。'
            self.demo.connections_by_home[home]=dict(driver=driver,reason=reason,status=code,
                                                       state='ready' if i<3 else 'needs_repair')
            form.locator('select').select_option(home)
            expect(status).to_contain_text(label)
            expect(status).to_contain_text(name)
            expect(form).to_contain_text(reason)
            if driver=='dot':
                expect(form.locator('button:visible')).to_have_text(['验证连通'])
                expect(form.locator('details')).to_have_count(0)
            self.assertTrue(form.evaluate('e=>e.scrollWidth<=e.clientWidth'))
            self.shot('health-'+code)
        calls=[d['action'] for k,d in self.demo.log if k=='setup/wake']
        self.assertEqual(calls,['health']*(len(cases)+1))

    def test_reachable_receivers_with_configuration_warnings(self):
        self.demo.connections_by_home['S001']=dict(driver='codex',state='needs_repair',status='reachable',
                                                    reason='请从原会话核对启动配置。')
        self.start()
        self.click('工作区设置')
        self.click('客户端与会话')
        form=self.find('.wake-form')
        status=form.get_by_role('status',name='连接状态')
        expect(status).to_contain_text('连接可达，配置待核对')
        expect(status).not_to_contain_text('连接需处理')
        expect(form).to_contain_text('请从原会话核对启动配置。')
        expect(form.locator('.lamp.live')).to_have_count(0)
        verify=form.get_by_role('button',name='验证连通')
        verify.focus()
        self.page.keyboard.press('Enter')
        expect(verify).to_be_focused()
        self.page.set_viewport_size(dict(width=320,height=760))
        for code,caption in [('busy','接收端忙碌'),('idle','接收端空闲')]:
            self.demo.connections_by_home['S001'].update(driver='opencode',status=code)
            verify.click()
            expect(status).to_contain_text(caption+'，配置待核对')
            expect(form.locator('.clients')).to_be_hidden()
            self.assertTrue(form.evaluate('e=>e.scrollWidth<=e.clientWidth'))
        self.shot('config-check')
        self.assertTrue(all(d['action']=='health' for k,d in self.demo.log if k=='setup/wake'))

    def test_read_only_client_can_check_without_binding_or_repair(self):
        self.demo.readonly=True
        self.demo.connections_by_home['S001']=dict(driver='codex',state='needs_repair',status='reachable',
                                                    reason='请核对客户端配置。',auto_repairable=True)
        self.start()
        self.click('工作区设置')
        self.click('客户端与会话')
        form=self.find('.wake-form')
        expect(form).to_contain_text('请核对客户端配置。')
        expect(form.locator('button:visible')).to_have_text(['验证连通'])
        expect(form.locator('details')).to_have_count(0)

    def test_activity(self):
        self.start()
        node=self.find('.node[data-node=S001]')
        active_art=node.locator('.bongo-left')
        right=self.find('.node[data-node=S003] .bongo-right')
        snapshots=lambda:sum(v.get('op')=='snapshot' for k,v in self.demo.log)
        before=snapshots()
        self.demo.notify('presence',{'S001':'sleeping'})
        expect(node).to_have_attribute('data-presence','sleeping')
        self.demo.notify('presence',{'S001':'active'})
        expect(node).to_have_attribute('data-presence','active')
        expect(active_art).to_be_hidden()
        self.assertEqual(before,snapshots())
        # An idle card never types. Inspect the key-down mutations as well
        # as the released state, even on a slow browser or CI machine.
        self.find('.scene').evaluate("""scene=>{
            window.hits=[]
            new MutationObserver(changes=>{
                for(const c of changes)if(c.attributeName==='data-key')
                    hits.push([c.target.closest('.node').dataset.node,c.target.dataset.key])
                scene.dataset.hits=hits.length
            }).observe(scene,{subtree:true,attributes:true,attributeFilter:['data-key']})
        }""")
        self.demo.notify('file_changed',dict(pid=PROJECT,ref='Works/%E5%A3%B0%E9%9F%B3%E9%87%87%E9%9B%86%E8%A1%A8.md'))
        expect(self.find('.scene')).to_have_attribute('data-hits','1')
        expect(right).to_be_hidden()
        self.demo.notify('snapshot',dict(changed=['S001']))
        expect(self.find('.scene')).to_have_attribute('data-hits','2')
        expect(active_art).to_be_hidden()
        self.assertEqual(self.page.evaluate('hits'),[['S003','right-keys/UpArrow'],['S001','left-keys/KeyF']])
        self.page.emulate_media(reduced_motion='reduce')
        self.demo.notify('snapshot',dict(changed=['S002','S006']))
        self.demo.notify('presence',{'S001':'ended_error'})
        expect(node).to_have_attribute('data-presence','ended_error')
        self.assertEqual(self.page.evaluate('hits.length'),2)
        self.assertTrue(self.find('.art svg .paw').evaluate_all("els=>els.length>0&&els.every(e=>getComputedStyle(e).transform==='none')"))

    def test_new_work_after_drag(self):
        self.start()
        p=self.page
        node=self.find('.node[data-node=S004]')
        self.assertFalse(self.demo.people[3]['tasks'][0]['present'])
        before=node.locator('.art').bounding_box()
        x,y=before['x']+20,before['y']+20
        p.mouse.move(x,y)
        p.mouse.down()
        p.mouse.move(x-16,y+10,steps=4)
        with p.expect_response(lambda r:r.url.endswith('/api/rpc') and r.request.post_data_json.get('op')=='place'):
            p.mouse.up()
        moved=node.bounding_box()
        self.demo.people[3]['tasks'][0].update(present='Works/剪辑.md',work=PROJECT+'/Works/剪辑.md')
        self.demo.notify('snapshot',{'changed':['S004']})
        work=self.find('.node.work').filter(has_text='剪辑.md')
        expect(work).to_be_visible()
        self.assertEqual(node.bounding_box(),moved)
        self.assertAlmostEqual(work.bounding_box()['x'],moved['x'],delta=1)
        self.assertLess(abs(work.bounding_box()['y']-moved['y']),300)
        p.keyboard.press('f')
        self.check_nodes()
        self.shot('added-work')

    def test_first_workstation(self):
        person=self.demo.people[-1]
        person['focus']=''
        person['tasks'][0].update(id='ONBOARD',plan='',state='todo',title='入职核对的完整内容')
        self.start()
        card=self.find('.node[data-node=S006]')
        expect(card).to_contain_text('接入 S006')
        expect(card).not_to_contain_text('未指定焦点')
        connect=card.get_by_role('button',name='查看接入',exact=True)
        for skin in ['swiss-light','film-negative','vfd-console','slate-dark','warm-paper','pixel-studio','glass-aurora','terminal-amber']:
            self.find('.appearance select').select_option(skin)
            expect(self.find('#app')).to_have_attribute('data-skin',skin)
            contrast=connect.evaluate(r"""e=>{
              const color=getComputedStyle(e)
              const lum=rgb=>rgb.match(/\d+/g).map(ch=>Number(ch)/255)
                 .map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4)
                 .reduce((v,x,i)=>v+[.2126,.7152,.0722][i]*x,0)
              const a=lum(color.color), b=lum(color.backgroundColor)
              return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)
            }""")
            self.assertGreaterEqual(contrast,4.5)
        connect.click()
        expect(self.find('.wake-form select')).to_have_value('S006')
        expect(self.find('.wake-health')).to_contain_text('尚未绑定')
        self.assertEqual(next(v for k,v in self.demo.log if k=='setup/wake'),
                         {'action':'health','home':'S006','project_id':'1102'})
        self.click('关闭')
        card.get_by_text('展开 TODO',exact=False).click()
        expect(card.locator('.entry')).to_contain_text('入职核对的完整内容')

    def test_compact(self):
        self.start()
        for width,height in [(1024,720),(920,720),(720,800),(390,820)]:
            self.page.set_viewport_size(dict(width=width,height=height))
            self.click('任务清单')
            self.shot('list-'+str(width))
            self.find('.task-row').first.click()
            self.tool('对照')
            expect(self.find('.story')).to_contain_text('挪到清晨')
            self.shot('compare-'+str(width))
            if width<=960:
                self.assertEqual(self.find('.panel').bounding_box()['x'],0)
            self.assertTrue(self.find('.panel').evaluate('e=>e.scrollWidth<=e.clientWidth+1'))
            self.click('关闭')
            self.click('协作画板')
            self.click('全览 (F)')
            self.shot('board-'+str(width))

    def test_interactive_html(self):
        self.demo.readonly=True
        file='机位 & 时间.html'
        self.demo.html[file]="""<!doctype html><meta charset="utf-8">
          <section style="height:1400px">序章</section>
          <div id="part"><button>下一帧</button><output></output></div>
          <script>const frame=document.querySelector('output')
          frame.textContent='第 1 帧'
          document.querySelector('button').onclick=()=>frame.textContent='第 2 帧'</script>"""
        ref='Works/'+file+'#part'
        self.demo.people[2]['tasks'][0].update(present=ref,work=PROJECT+'/'+ref)
        self.start()
        self.find('.work').filter(has_text=file).locator(':scope > button').click()
        iframe=self.page.frame_locator('.panel iframe')
        expect(iframe.locator('output')).to_have_text('第 1 帧',timeout=2500)
        expect(iframe.locator('button')).to_be_in_viewport()
        iframe.locator('button').click()
        expect(iframe.locator('output')).to_have_text('第 2 帧')
        element=self.find('.panel iframe')
        self.assertEqual(element.get_attribute('sandbox'),'allow-scripts')
        for width,height in [(1440,900),(920,680),(480,740)]:
            self.page.set_viewport_size({'width':width,'height':height})
            gap=element.evaluate('e=>e.parentElement.getBoundingClientRect().bottom-e.getBoundingClientRect().bottom')
            self.assertLessEqual(gap,16)
            self.assertGreaterEqual(gap,0)
        self.assertIsNone(element.get_attribute('srcdoc'))
        self.assertTrue(element.get_attribute('src').endswith('#part'))
        self.assertEqual(iframe.locator('body').evaluate('e=>e.ownerDocument.defaultView.origin'),'null')
        call,=[v for k,v in self.demo.log if k=='preview/html']
        self.assertEqual(set(call),{'pid','ref','version'})
        self.assertEqual(call['version'],['v1'])
        self.assertEqual(call['pid'],[PROJECT])
        self.assertEqual(call['ref'],[(EXAMPLE/'Works'/file).as_uri()+'#part'])

    def test_open_work(self):
        self.demo.readonly=True
        for seat,ref in [(2,'Works/沿街听一遍.html'),(4,'https://example.org/show?q=1#part')]:
            task=self.demo.people[seat]['tasks'][0]
            task.update(present=ref,work=PROJECT+'/'+ref if seat==2 else ref)
        self.start()
        md,html,url=[self.find('.work').filter(has_text=name) for name in ['山谷来信','沿街听一遍','show?q=1']]
        expect(md.get_by_text('浏览器')).to_have_count(0)
        expect(url.get_by_text('文件夹')).to_have_count(0)
        def launch(scope,label):
            with self.page.expect_response(self.url+'/api/open') as response:
                scope.get_by_role('button',name=label,exact=True).click()
            self.assertTrue(response.value.ok)
        launch(html,'文件夹')
        launch(url,'浏览器')
        expect(self.find('.panel')).to_be_hidden()
        self.shot('open-card')
        html.locator(':scope > button').click()
        launch(self.find('.panel'),'所在文件夹')
        launch(self.find('.panel'),'浏览器打开')
        self.shot('open-html')
        self.click('关闭')
        md.locator(':scope > button').click()
        expect(self.find('.panel').get_by_text('浏览器打开')).to_have_count(0)
        launch(self.find('.panel'),'所在文件夹')
        calls=[data for path,data in self.demo.log if path=='open']
        self.assertEqual([d['mode'] for d in calls],['folder','browser','folder','browser','folder'])
        self.assertEqual(calls[0]['path'],calls[3]['path'])
        self.assertEqual(calls[1]['url'],'https://example.org/show?q=1#part')
        self.assertTrue(calls[-1]['path'].endswith('.md'))

    def test_readonly(self):
        self.demo.readonly=True
        self.start()
        expect(self.find('.readonly')).to_be_visible()
        self.find('.work').first.get_by_text('对照').click()
        expect(self.find('.md-preview')).to_be_visible()
        expect(self.find('.comment')).to_have_count(0)
        expect(self.find('.review-tools').get_by_role('button',name='编辑')).to_have_count(0)
        self.click('关闭')
        self.click('本地服务')
        expect(self.find('.service-row button')).to_have_count(0)
        self.click('Mint 提醒')
        expect(self.find('.reminders button')).to_have_count(0)
        self.click('CAT 圆桌')
        self.find('.room-list button').first.click()
        expect(self.find('.thread textarea')).to_have_count(0)
        self.shot('readonly')
        self.assertFalse(self.demo.mutations)
        self.assertFalse(any(v.get('op') in ['measure','place','feedback','cat_post'] for k,v in self.demo.log))

    def test_inline_intent_is_a_complete_source(self):
        self.start()
        previous=self.demo.rpc
        authors=[
            dict(staff='S001',task='T1',title='确定放映地点',drafts=[],stages=[],body='> 在河边见。\n\n已标出入口。'),
            dict(staff='S002',task='T1',title='勘景',drafts=[],stages=[],body='',comments=[
                dict(id='a1',at='2026-12-25T09:00:00+08:00',text='请确认阴雨天的备用入口。')])]
        self.demo.rpc=lambda op,v:authors if op=='intent' else previous(op,v)
        work=self.find('.work').filter(has_text='山谷来信')
        work.get_by_text('对照',exact=True).click()
        expect(self.find('.intent').first).to_contain_text('已标出入口')
        expect(self.find('.intent').last).to_contain_text('阴雨天的备用入口')
        expect(self.find('.intent .quiet')).to_have_count(0)
        expect(self.find('.audience input')).to_have_count(2)
        self.shot('intent-in-todo')
        self.click('关闭')
        authors[0].update(body='',plan='等放映地点确认。')
        authors[1].update(comments=[])
        work.get_by_text('对照',exact=True).click()
        expect(self.find('.intent').first).to_contain_text('等放映地点确认')
        expect(self.find('.intent').first).not_to_contain_text('暂无')
        expect(self.find('.intent').last).to_contain_text('暂无意图记录。')

    def test_inert_markdown(self):
        self.demo.text=NOTES+"""
<script>alert(1)</script>
![x](https://example.invalid/remote.png)
[click](javascript:alert(1))
<iframe src='https://example.invalid'></iframe>

~~old~~ **bold** and _emphasis_ with \x60inline\x60

> 完整正文，包含 \\#归因 和 \\[原话\\]

~~~js
\\#literal
^code-marker
<script>window.BAD=true</script>
~~~
"""
        self.start()
        self.work()
        article=self.find('.md-preview')
        expect(article.locator('img,iframe,script,a,[onclick]')).to_have_count(0)
        expect(article.locator('pre code')).to_contain_text('^code-marker')
        expect(article.locator('pre code')).to_contain_text(r'\#literal')
        expect(article).to_contain_text('完整正文，包含 #归因 和 [原话]')
        expect(article.locator('strong')).to_have_text('bold')
        expect(article.locator('em')).to_have_text('emphasis')
        expect(article.locator('del')).to_have_text('old')
        self.assertFalse(self.page.evaluate('window.BAD'))
        self.assertFalse(any('javascript:' in title for title in article.locator('button').evaluate_all('(bs)=>bs.map(b=>b.title)')))

    def test_single_document_tools(self):
        self.demo.text=NOTES+'\n\n'+'\n\n'.join('文稿第 '+str(i)+' 段' for i in range(80))
        self.start()
        self.click('任务清单')
        self.find('.task-row').first.click()
        doc=self.find('.reading>article')
        expect(doc).to_be_visible()
        expect(self.find('.panel [role=tab]')).to_have_count(0)
        expect(self.find('.review-tools button')).to_have_text(['对照','编辑','批注'])
        expect(self.find('.review-tools [aria-pressed=true]')).to_have_count(0)
        doc.evaluate('el=>{el.scrollTop=280; window.sourceArticle=el}')
        self.shot('read')
        for width in (1440,820,390,320):
            self.page.set_viewport_size(dict(width=width,height=800))
            for tool,selector in [('对照','.reading>details'),('批注','.annotations')]:
                self.tool(tool)
                side=self.find(selector)
                expect(side).to_be_visible()
                expect(doc).to_be_visible()
                expect(self.find('.review-tools [aria-pressed=true]')).to_have_text(tool)
                self.assertTrue(self.find('.doc-status').evaluate('e=>e.scrollWidth<=e.clientWidth'))
                self.assertTrue(doc.evaluate('el=>el===window.sourceArticle && el.scrollTop>0'))
                self.assertTrue(self.find('.reading').evaluate('e=>e.scrollWidth<=e.clientWidth && e.scrollHeight<=e.clientHeight+1'))
                if width<730:
                    a,c=doc.bounding_box(),side.bounding_box()
                    self.assertLessEqual(a['y']+a['height'],c['y']+1)
                    self.assertGreater(a['height'],240)
                    self.assertGreater(c['height'],240)
                if tool=='批注':
                    self.find('.comment textarea').fill('保留阅读位置。')
                    self.shot('annotate-'+str(width))
                self.tool(tool)
                expect(side).to_be_hidden()
                expect(self.find('.review-tools [aria-pressed=true]')).to_have_count(0)
        self.tool('批注')
        expect(self.find('.comment textarea')).to_have_value('保留阅读位置。')
        self.assertFalse(self.demo.comments)

    def test_list_outside_work_keeps_reference_and_task(self):
        ref=(Path.cwd()/'Checks/审阅稿 S070.md').as_posix()
        self.demo.people[3]['tasks'][0]['artifact_ref']=ref
        rpc=self.demo.rpc
        calls=[]
        def request(op,value):
            calls.append((op,value))
            if op=='preview' and value.get('ref')==ref:
                raise ValueError('此原件在登记库的 Works 之外，请复制原位置后在本机查看')
            result=rpc(op,value)
            if op=='intent':
                result[0]['body']='任务原文只在这里。'
            return result
        self.demo.rpc=request
        self.page.add_init_script("Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>window.copied=t}})")
        self.start()
        self.click('任务清单')
        self.find('.task-row').filter(has_text='S004').click()
        expect(self.find('.source-location code')).to_have_text(ref)
        self.assertIn('status of 400',self.issues.pop())
        expect(self.find('.source-location')).to_contain_text('登记库的 Works 之外')
        expect(self.find('.panel')).not_to_contain_text('外开')
        self.shot('location')
        self.click('复制原位置')
        expect(self.find('.source-location')).to_contain_text('已复制')
        self.assertEqual(self.page.evaluate('window.copied'),ref)
        self.click('查看任务正文')
        expect(self.find('.story')).to_contain_text('任务原文只在这里。')
        expect(self.find('.panel')).not_to_contain_text('挪到清晨')
        self.shot('location-task')
        self.assertIn(('intent',dict(task='S004/T1')),calls)
        self.click('←')
        expect(self.find('.source-location code')).to_have_text(ref)
        self.assertNotIn('open',[op for op,_ in calls])

if __name__=='__main__':
    unittest.main(verbosity=2)
