"""The original CAT directory, message ids and local drafts drive both layouts."""
from datetime import datetime, timedelta, timezone
from test_desktop import DesktopCase, expect
from fixture import Demo


def message(n, sender='S002', text=None, reply=''):
    time=datetime(2026,8,31,6,0,tzinfo=timezone(timedelta(hours=8)))+timedelta(minutes=n)
    return dict(id=f'm{n}',seq=n,sender_id=sender,reply_to=reply,created_at=time.isoformat(),
                body=text or f'机位 {n} 的收音记录。')


class RoundtableDemo(Demo):
    def __init__(self):
        super().__init__()
        self.rooms=[
            dict(id='r',title='山谷来信 · 拍摄调度',member_count=4,status='open',task_context={'project_id':'1101'}),
            dict(id='other',title='邮局采访提纲',member_count=3,status='open',task_context={'project_id':'1101'}),
            dict(id='print',title='春季影展 · 展签与印刷校对',member_count=5,status='pending_close',task_context={'project_id':'1102'}),
            dict(id='archive',title='石桥勘景记录',member_count=2,status='closed',task_context={'project_id':'1101'}),
        ]
        self.messages=[
            message(1,'S001','清晨只够拍两处。先在北坡等日出，还是先下到河谷？'),
            message(3,'human','先去北坡。石桥可以留到雾散的时候。','m1'),
            message(5,'S002','北坡的第一束光大约在 06:40 到。架好长焦后，还能赶上邮车过桥。'),
            message(7,'S003','我先去桥下收水声，再跟邮车走一段。'),
            message(9,'human','好，车过桥后别急着停，留十秒空镜。','m7'),
            message(10,'S001','今天的顺序就定为北坡、石桥、邮局。我去和邮递员确认出发时间。'),
        ]

    def rpc(self,op,v):
        if op=='cat':
            if not v['room']:
                return dict(rooms=[dict(room,message_count=len(self.messages) if room['id']=='r' else 1)
                                   for room in self.rooms])
            if v['room']!='r':
                return dict(messages=[message(1,'S003','从投递路线开始聊。')])
        return super().rpc(op,v)


class Roundtable(DesktopCase):
    fixture=RoundtableDemo

    def open_room(self):
        self.start()
        self.click('CAT 圆桌')
        self.find('.room-choice').first.click()
        expect(self.find('.thread-log .entry').first).to_be_visible()

    def posted(self):
        return [d['value'] for path,d in self.demo.log if path=='rpc' and d['op']=='cat_post']

    def test_quote_across_pages_and_return(self):
        self.demo.messages=[message(i) for i in range(1,760)]+[message(760,'human','从第一次勘景说起。','m2')]
        self.open_room()
        rows=self.find('.thread-log .entry')
        expect(rows).to_have_count(50)
        self.assertEqual(rows.first.get_attribute('data-seq'),'711')
        self.page.set_viewport_size(dict(width=390,height=645))
        expect(rows.last).to_be_in_viewport()
        self.find('.quoted-message').click()
        source=self.find('[data-seq="2"]')
        expect(source).to_be_in_viewport()
        self.assertTrue(self.find('.return-message').evaluate("""b=>
            b.getBoundingClientRect().bottom <= b.closest('.room-body').querySelector('.thread-log').getBoundingClientRect().top
        """))
        self.click('回到第 760 条')
        expect(rows.last).to_be_in_viewport()
        self.click('查找消息')
        q=self.find('.message-search input')
        q.fill('#3')
        target=self.find('[data-seq="3"]')
        expect(target).to_be_in_viewport()
        expect(self.find('.message-search small')).to_have_text('1 / 1')
        q.fill('第一')
        expect(rows.last).to_be_in_viewport()
        q.fill('机位 11')
        expect(self.find('.message-search small')).to_have_text('1 / 11')
        q.press('Enter')
        expect(self.find('.message-search small')).to_have_text('2 / 11')
        q.press('Shift+Enter')
        expect(self.find('.message-search small')).to_have_text('1 / 11')
        q.press('Escape')
        self.click('最新')
        expect(rows.last).to_be_in_viewport()
        self.assertFalse(self.posted())

    def test_reading_position_and_context_do_not_move(self):
        self.demo.messages=[message(i) for i in range(1,80)]
        self.open_room()
        rows=self.find('.thread-log .entry')
        log=self.find('.thread-log')
        log.evaluate('e=>e.scrollTop=0')
        old=rows.first
        expect(old).to_have_attribute('data-seq','30')
        old_top=old.bounding_box()['y']
        self.find('.older').click()
        row=self.find('[data-seq="30"]')
        self.assertLessEqual(abs(old_top-row.bounding_box()['y']),1)
        row.get_by_text('回复',exact=True).click()
        self.find('.thread textarea').fill('原地看第 30 条')
        before=log.evaluate('e=>e.scrollTop')
        old_content=row.locator('.line').element_handle()
        self.demo.messages.append(message(80))
        self.click('刷新原房')
        expect(rows).to_have_count(80)
        self.assertTrue(row.locator('.line').evaluate('(e,old)=>e===old',old_content))
        self.assertEqual(log.evaluate('e=>e.scrollTop'),before)
        expect(self.find('.reply-line')).to_contain_text('第 30 条')
        self.click('最新')
        expect(rows.last).to_be_in_viewport()
        self.assertFalse(self.posted())

    def test_large_reply_draft_keyboard_and_copy(self):
        full='山谷来信\n'+'请保留原始素材。'*95+'最后一句'
        self.demo.messages=[message(1,'S001',full),message(2,'S003','\n'.join(str(n) for n in range(15)))]
        self.open_room()
        expect(self.find('.folded')).to_have_count(2)
        self.page.context.grant_permissions(['clipboard-write','clipboard-read'],origin=self.url)
        # Windows writes CRLF on the native clipboard. Check the app's exact
        # text first and compare the round trip with native line endings.
        self.page.evaluate("""()=>{
            const write=navigator.clipboard.writeText.bind(navigator.clipboard)
            navigator.clipboard.writeText=text=>{window.copied=text;return write(text)}
        }""")
        self.find('.entry .message-actions .icon-button').first.click()
        self.assertEqual(self.page.evaluate('window.copied'),full)
        self.assertEqual(self.page.evaluate('navigator.clipboard.readText()').replace('\r\n','\n'),full)
        self.click('查找消息')
        self.find('.message-search input').fill('最后一句')
        expect(self.find('.entry[data-seq="1"] .line mark')).to_have_text('最后一句')
        expect(self.find('.entry[data-seq="1"] .line mark')).to_be_in_viewport()
        self.click('关闭查找')
        self.click('收起')
        self.find('.reply').first.click()
        area=self.find('.composer textarea')
        area.fill('先记在这里。')
        area.press('Escape')
        expect(self.find('.reply-line')).to_be_hidden()
        expect(area).to_have_value('先记在这里。')
        self.find('.reply').first.click()
        area.press('Enter')
        area.dispatch_event('keydown',dict(key='Enter',ctrlKey=True,isComposing=True))
        self.assertEqual(self.posted(),[])
        area.press('Control+Enter')
        expect(self.find('.composer')).to_contain_text('已在原房间读到')
        post,=self.posted()
        self.assertFalse(post['notify'])
        self.assertEqual(post['reply'],'m1')
        self.assertEqual(post['room'],'r')
        expect(area).to_have_value('')

    def test_skin_and_size_matrix(self):
        self.demo.active='film-negative'
        self.open_room()
        for skin in ['film-negative','swiss-light','vfd-console','terminal-amber','pixel-studio',
                     'glass-aurora','slate-dark','warm-paper']:
            self.find('.appearance select').select_option(skin)
            expect(self.find('#app')).to_have_attribute('data-skin',skin)
            for w,h in [(1440,900),(840,600),(390,730),(320,570)]:
                self.page.set_viewport_size(dict(width=w,height=h))
                expect(self.find('.thread')).to_be_visible()
                self.assertTrue(self.find('.cat-columns').evaluate("""e=>
                    ['.thread-log','.thread','.room-body','.composer','.thread-heading'].every(sel=>{
                       const b=e.querySelector(sel)
                       return b.scrollWidth<=b.clientWidth+1
                    })"""), (w,h,skin))
                expect(self.find('.composer .primary')).to_be_in_viewport(ratio=1)
                if w==1440 or (skin in ['film-negative','vfd-console'] and w<=390):
                    self.shot(f'round-{skin}-{w}')
            self.page.set_viewport_size(dict(width=1440,height=900))
        self.assertFalse(self.posted())

    def test_refresh_after_removing_the_quoted_message(self):
        self.demo.messages=[message(i) for i in range(1,80)]
        self.open_room()
        row=self.find('[data-seq="56"]')
        row.scroll_into_view_if_needed()
        row.get_by_text('回复',exact=True).click()
        area=self.find('.composer textarea')
        area.fill('保留我写的内容')
        self.demo.messages.pop(55)
        self.click('刷新原房')
        expect(row).to_have_count(0)
        expect(self.find('.reply-line')).to_contain_text('原消息暂不可见')
        expect(self.find('.composer .primary')).to_be_disabled()
        expect(area).to_have_value('保留我写的内容')
        self.click('取消回复')
        self.demo.rooms[0]['status']='closed'
        self.click('刷新原房')
        expect(self.find('.composer')).to_contain_text('讨论已结束')
        area.press('Control+Enter')
        self.assertFalse(self.posted())
        expect(area).to_have_value('保留我写的内容')

    def test_keyboard_send_notifies_only_after_explicit_choice(self):
        self.demo.messages=[message(1)]
        self.open_room()
        notice=self.page.get_by_label('同时提醒房内参与者')
        area=self.find('.composer textarea')
        notice.check()
        area.fill('这条请大家看。')
        area.press('Control+Enter')
        expect(area).to_have_value('')
        expect(notice).not_to_be_checked()
        area.fill('@S001 仅记录。')
        area.press('Control+Enter')
        expect(area).to_have_value('')
        self.assertEqual([p['notify'] for p in self.posted()],[True,False])

    def test_back_and_reopen_keep_room_drafts_separate(self):
        self.page.set_viewport_size(dict(width=390,height=712))
        self.open_room()
        self.find('.reply').last.click()
        draft=self.find('.composer textarea')
        draft.fill('给第一间房的草稿')
        self.click('返回房间列表')
        rooms=self.find('.room-choice')
        q=self.page.get_by_placeholder('查找房间')
        q.fill('邮局')
        rooms.nth(1).click()
        expect(draft).to_have_value('')
        draft.fill('第二间')
        self.click('返回房间列表')
        expect(q).to_have_value('邮局')
        q.fill('')
        rooms.first.click()
        expect(draft).to_have_value('给第一间房的草稿')
        expect(self.find('.reply-line')).to_contain_text('第 10 条')
        self.click('返回房间列表')
        rooms.last.click()
        expect(draft).to_have_count(0)
        expect(self.find('.thread')).to_contain_text('已结束')
        self.assertFalse(self.posted())
