"""The desktop renders a local demo ticket. Never contact a real account."""
from playwright.sync_api import expect
from test_desktop import DesktopCase
from plugin_fixture import Plugins


class LocalLogin(Plugins):
    def __init__(self):
        super().__init__()
        self.need_login=True
        self.attempt=0
        self.replies=[]
        self.ttl=180
        self.saved=False
        self.expired=False

    def plugin(self,key,route,query,data):
        if key=='paoe-intake':
            if route=='state':
                state=super().plugin(key,route,query,data)
                state['accounts']['bilibili'].update(has_saved_login=self.saved,needs_login=self.expired)
                return state
            if route=='sync' and self.expired:
                return dict(added=0,skipped=0,needs_login=True,platform='bilibili',
                            message='登录已过期，请重新扫码。')
            if route=='bilibili/qr/start':
                self.attempt+=1
                return dict(url='https://example.invalid/login?fake_ticket='+str(self.attempt),
                            login_id='local-'+str(self.attempt),expires_in=self.ttl)
            if route=='bilibili/qr/poll':
                status=self.replies.pop(0)
                if status=='confirmed':self.need_login=False
                return dict(status=status)
            if route=='bilibili/folders' and self.need_login:
                return dict(needs_login=True,message='请先扫码',folders=[])
        return super().plugin(key,route,query,data)


class Login(DesktopCase):
    fixture=LocalLogin

    def open_page(self):
        self.start()
        self.click('收藏与路由')
        expect(self.find('.asset-row').first).to_be_visible()
        self.modal=self.find('.intake-login[open]')
        self.code=self.modal.locator('canvas')
        self.page.clock.install(time='2026-01-01T10:00:00Z')
        self.page.clock.pause_at('2026-01-01T10:01:00Z')

    def requests(self,path):
        return [payload for name,payload in self.demo.log if name.endswith('/'+path)]

    def test_saved_authorization_prioritizes_sync_until_rejected(self):
        self.demo.saved=True
        self.open_page()
        channel=self.find('.channel').first
        expect(channel).to_contain_text('已登录 · 本机记录')
        expect(channel).not_to_contain_text('可直接同步')
        expect(channel.get_by_role('button')).to_have_text(['同步 B 站收藏','选择收藏夹','重新扫码'])
        self.shot('saved-session')
        self.demo.expired=True
        self.click('同步 B 站收藏')
        expect(channel).to_contain_text('需要重新登录')
        expect(channel).not_to_contain_text('可直接同步')
        expect(channel.get_by_role('button').first).to_have_text('扫码登录 B 站')
        expect(self.modal).to_have_count(0)
        self.shot('expired-session')
        self.assertFalse(self.requests('login') or self.requests('qr/start'))
        self.assertEqual(self.requests('sync'),[{'platform':'bilibili'}])

    def test_folder_rejection_updates_account_even_if_dismissed(self):
        self.demo.saved=True
        self.open_page()
        self.click('选择收藏夹')
        expect(self.find('dialog[open]')).to_contain_text('请先扫码')
        self.page.keyboard.press('Escape')
        channel=self.find('.channel').first
        expect(channel).to_contain_text('需要重新登录')
        expect(channel).not_to_contain_text('可直接同步')
        self.assertFalse(self.requests('qr/start') or self.requests('sync'))

    def test_scan_confirms_once_without_automatically_syncing(self):
        self.open_page()
        self.demo.replies=['scanned','confirmed']
        self.click('扫码登录 B 站')
        expect(self.code).to_be_visible()
        self.assertEqual(self.requests('qr/start'),[{}])
        self.assertNotIn('fake_ticket',self.page.content())
        self.assertNotIn('local-1',self.page.content())
        self.shot('qr-offline')
        self.page.clock.run_for(1999)
        self.assertEqual(self.requests('qr/poll'),[])
        self.page.clock.run_for(1)
        expect(self.modal).to_contain_text('请在手机上确认')
        self.page.clock.run_for(2000)
        expect(self.modal).to_have_count(0)
        expect(self.find('.channels')).to_contain_text('重新扫码')
        self.page.clock.fast_forward(200000)
        self.assertEqual(self.requests('qr/poll'),[{'login_id':'local-1'}]*2)
        self.assertEqual(len(self.requests('paoe-intake/state')),2)
        self.assertFalse(self.requests('login') or self.requests('sync'))

    def test_expiry_refresh_close_and_delayed_confirmation(self):
        self.open_page()
        self.demo.replies=['expired']
        self.click('选择收藏夹')
        self.find('dialog[open]').get_by_role('button',name='扫码登录 B 站').click()
        expect(self.code).to_be_visible()
        expect(self.find('dialog[open]')).to_have_count(1)
        self.page.clock.run_for(2000)
        expect(self.modal).to_contain_text('已失效')
        expect(self.code).to_have_count(0)
        self.demo.ttl=3
        self.click('刷新二维码')
        expect(self.code).to_be_visible()
        held=[]
        poll='**/api/plugins/paoe-intake/bilibili/qr/poll'
        self.page.route(poll,lambda r:held.append(r))
        with self.page.expect_request(poll):
            self.page.clock.run_for(2000)
        self.page.clock.run_for(1000)
        expect(self.modal).to_contain_text('已失效')
        self.click('刷新二维码')
        expect(self.code).to_be_visible()
        self.assertEqual(held[0].request.post_data_json,{'login_id':'local-2'})
        with self.page.expect_response(poll):
            held[0].fulfill(json={'ok':True,'status':'confirmed'})
        self.page.clock.run_for(500)
        expect(self.code).to_be_visible()
        self.page.keyboard.press('Escape')
        expect(self.modal).to_have_count(0)
        self.page.clock.fast_forward(181000)
        self.assertEqual(len(held),1)
        self.assertEqual(len(self.requests('paoe-intake/state')),1)
        self.assertFalse(self.requests('sync'))

    def test_close_while_starting_and_verification_interruption(self):
        self.open_page()
        held=[]
        start='**/api/plugins/paoe-intake/bilibili/qr/start'
        self.page.route(start,lambda request:held.append(request))
        with self.page.expect_request(start):
            self.click('扫码登录 B 站')
        self.click('关闭')
        with self.page.expect_response(start):
            held[0].fulfill(json={'ok':True,'login_id':'closed','url':'offline','expires_in':10})
        self.page.clock.fast_forward(11000)
        self.assertFalse(self.requests('qr/poll'))
        self.page.route('**/api/plugins/paoe-intake/sync',lambda r:r.fulfill(
            json=dict(ok=True,added=0,skipped=0,interrupted=True,platform='bilibili',message='请在客户端完成验证')))
        self.click('同步 B 站收藏')
        expect(self.find('.intake-feedback')).to_contain_text('请在客户端完成验证')
        self.assertEqual(len(held),1)
        expect(self.find('dialog[open]')).to_have_count(0)

    def test_reauth_preserves_checked_candidates_and_waits_for_new_approval(self):
        self.demo.assets[0].update(intake_stage='candidate',exm_ref='')
        self.open_page()
        self.demo.replies=['confirmed']
        submissions=[]
        def interrupt(route):
            submissions.append(route.request.post_data_json)
            route.fulfill(json=dict(ok=True,interrupted=True,needs_login=True,platform='bilibili',
                promoted=0,pending_ids=submissions[-1]['asset_ids'],message='登录已过期，请重新扫码。'))
        self.page.route('**/api/plugins/paoe-intake/hydrate',interrupt)
        self.click('全选当前待选')
        self.click('读取正文并归档')
        expect(self.find('.intake-feedback')).to_contain_text('登录已过期')
        self.click('扫码登录 B 站')
        expect(self.code).to_be_visible()
        self.page.clock.run_for(2000)
        expect(self.find('.channels')).to_contain_text('重新扫码')
        expect(self.find('.asset-check :checked')).to_have_count(1)
        self.assertEqual(submissions,[{'asset_ids':[self.demo.assets[0]['asset_id']]}])
        self.assertFalse(self.requests('sync'))

    def test_no_login_entry_in_readonly_view(self):
        self.demo.readonly=True
        self.open_page()
        expect(self.find('.channels button')).to_have_count(0)
        self.assertFalse(self.requests('qr/start'))

    def test_unverified_subtitles_do_not_look_ready(self):
        self.demo.assets[0].update(transcript_status='unverified',transcript_reason='这份旧字幕还没核对到当前分集，暂不引用。')
        self.open_page()
        row=self.find('.asset-row').first
        expect(row).to_contain_text('字幕待核')
        expect(row).not_to_contain_text('已含字幕')
        row.click()
        expect(self.find('.panel')).to_contain_text('这份旧字幕还没核对到当前分集，暂不引用。')
        self.shot('subtitle-check')

    def test_bili_access_diagnostics_preserve_saved_login(self):
        self.demo.saved=True
        self.open_page()
        for reason in ['访问受限（HTTP 403）','访问受限（HTTP 412）','请求过多（HTTP 429）','网络连接失败','需要验证（-352）']:
            message='B 站收藏列表：'+reason
            self.page.route('**/api/plugins/paoe-intake/sync',lambda r:r.fulfill(
                status=400,json=dict(ok=False,error=message)),times=1)
            self.click('同步 B 站收藏')
            expect(self.find('.intake-feedback')).to_contain_text(message)
            expect(self.find('.channel').first).to_contain_text('已登录 · 本机记录')
            self.assertIn('status of 400',self.issues.pop())
            if '412' in reason:self.shot('blocked-412')
        self.assertFalse(self.requests('qr/start'))

    def test_qr_error_shows_safe_reason_only(self):
        self.open_page()
        self.page.route('**/api/plugins/paoe-intake/bilibili/qr/start',lambda r:r.fulfill(
            status=400,json=dict(ok=False,error='B 站扫码：请求过多（HTTP 429）',message='ticket=private')))
        self.click('扫码登录 B 站')
        expect(self.modal).to_contain_text('请求过多（HTTP 429）')
        expect(self.modal).not_to_contain_text('private')
        self.assertIn('status of 400',self.issues.pop())

    def test_folder_rate_limit_keeps_saved_login(self):
        self.demo.saved=True
        self.open_page()
        message='B 站收藏列表：请求过多（HTTP 429）'
        self.page.route('**/api/plugins/paoe-intake/bilibili/folders',lambda r:r.fulfill(
            status=400,json=dict(ok=False,error=message)))
        self.click('选择收藏夹')
        expect(self.find('dialog[open]')).to_contain_text(message)
        self.assertIn('status of 400',self.issues.pop())
        self.page.keyboard.press('Escape')
        expect(self.find('.channel').first).to_contain_text('已登录 · 本机记录')
