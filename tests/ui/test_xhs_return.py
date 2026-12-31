"""Offline panel return paths. All account, login and collection replies are fixtures."""
from pathlib import Path
from playwright.sync_api import expect
from plugin_fixture import Plugins
from test_desktop import DesktopCase


BASE='**/api/plugins/paoe-intake/'
CONFIRM='xiaohongshu/confirm'
YES=dict(ok=True,platform='xiaohongshu',logged_in=True,needs_login=False,message='小红书已登录，可以同步收藏')
NO=dict(ok=True,platform='xiaohongshu',logged_in=False,needs_login=True,message='请在专用窗口确认登录')


class XhsReturn(DesktopCase):
    fixture=Plugins

    def open_panel(self):
        self.posts=[]
        self.page.on('request',lambda r:self.posts.append((r.url.split('paoe-intake/')[1],r.post_data_json))
                     if r.method=='POST' and '/api/plugins/paoe-intake/' in r.url else None)
        self.start()
        self.click('收藏与路由')
        self.channel=self.find('.channel').filter(has_text='小红书')
        self.status=self.channel.locator('.channel-title [role=status]')
        self.sync=self.channel.get_by_role('button',name='抓取小红书收藏')
        expect(self.find('.asset-row').first).to_be_visible()

    def return_events(self):
        self.page.evaluate("""()=>{
          window.dispatchEvent(new Event('focus'))
          document.dispatchEvent(new Event('visibilitychange'))
          window.dispatchEvent(new Event('focus'))
        }""")

    def test_manual_once_with_existing_window_and_no_sync(self):
        self.demo.assets[1].update(intake_stage='candidate',exm_ref='')
        self.open_panel()
        self.return_events()
        expect(self.status).to_have_text('登录待确认')
        expect(self.sync).to_have_count(0)
        self.assertFalse(self.posts)
        self.shot('xhs-pending')
        self.find('.asset-check input').first.check()
        check=self.channel.get_by_role('button',name='检查登录')
        position=check.bounding_box()
        check.click()
        expect(self.status).to_have_text('已登录')
        expect(self.sync).to_be_visible()
        self.assertEqual(check.bounding_box(),position)
        expect(self.find('.asset-check input').first).to_be_checked()
        self.return_events()
        self.shot('xhs-confirmed')
        self.click('协作画板')
        self.click('收藏与路由')
        expect(self.status).to_have_text('已登录')
        self.assertEqual(self.posts,[(CONFIRM,{})])
        self.sync.click()
        expect(self.find('.intake-feedback')).to_contain_text('跳过 2 条')
        self.assertEqual(self.posts,[(CONFIRM,{}),('sync',dict(platform='xiaohongshu'))])

    def test_early_return_and_duplicate_focus_only_check_once(self):
        self.open_panel()
        launch=[]
        self.page.route(BASE+'login',lambda route:launch.append(route))
        with self.page.expect_request(BASE+'login'):
            self.click('打开小红书登录')
        expect(self.channel).to_contain_text('正在打开')
        self.return_events()
        self.assertEqual(self.posts,[('login',dict(platform='xiaohongshu'))])
        launch[0].fulfill(json=dict(ok=True,launched=True,logged_in=False))
        expect(self.status).to_have_text('已登录')
        self.return_events()
        self.assertEqual(self.posts,[('login',dict(platform='xiaohongshu')),(CONFIRM,{})])

    def test_hidden_no_check_then_return_too_soon_manual_retry(self):
        self.open_panel()
        self.page.route(BASE+CONFIRM,lambda r:r.fulfill(json=NO),times=1)
        self.click('打开小红书登录')
        expect(self.channel).to_contain_text('完成登录')
        self.page.evaluate("Object.defineProperty(document,'hidden',{configurable:true,value:true})")
        self.return_events()
        self.assertEqual(len(self.posts),1)
        self.page.evaluate("delete document.hidden")
        self.return_events()
        expect(self.status).to_have_text('登录未确认')
        expect(self.channel).to_contain_text(NO['message'])
        expect(self.sync).to_have_count(0)
        self.shot('xhs-retry')
        self.return_events()
        self.assertEqual(len(self.posts),2)
        self.click('检查登录')
        expect(self.status).to_have_text('已登录')
        expect(self.find('.login-note')).to_have_count(0)
        self.assertEqual([p for p,_ in self.posts],['login',CONFIRM,CONFIRM])

    def test_no_return_after_leaving_or_failed_launch(self):
        self.open_panel()
        self.page.route(BASE+'login',lambda r:r.fulfill(json=dict(ok=True,launched=False,message='未打开专窗')),times=1)
        self.click('打开小红书登录')
        expect(self.channel).to_contain_text('未打开专窗')
        self.return_events()
        self.click('打开小红书登录')
        expect(self.channel).to_contain_text('完成登录')
        self.click('协作画板')
        self.return_events()
        self.click('收藏与路由')
        expect(self.status).to_have_text('登录待确认')
        self.return_events()
        self.click('检查登录')
        expect(self.status).to_have_text('已登录')
        self.assertEqual([p for p,_ in self.posts],['login','login',CONFIRM])

    def test_reopen_does_not_clear_confirmed_and_busy_is_not_logout(self):
        self.demo.xhs_logged_in=True
        self.open_panel()
        self.click('打开小红书窗口')
        expect(self.channel.get_by_role('button',name='打开小红书窗口')).to_be_visible()
        self.return_events()
        expect(self.status).to_have_text('已登录')
        self.page.route(BASE+CONFIRM,lambda r:r.fulfill(status=400,json=dict(
            ok=False,error='桌面或命令行正在采集，请等本次完成')))
        with self.page.expect_response(BASE+CONFIRM) as reply:
            self.click('检查登录')
        self.assertEqual(reply.value.status,400)
        expect(self.channel).to_contain_text('正在采集')
        # Only the above intentional 400 may appear in the browser console.
        self.assertEqual(len(self.issues),1)
        self.assertIn('status of 400',self.issues.pop())
        expect(self.status).to_have_text('已登录')
        self.assertEqual([p for p,_ in self.posts],['login',CONFIRM])

    def test_remount_late_pending_snapshot_does_not_replace_confirmation(self):
        self.open_panel()
        checks=[]
        states=[]
        self.page.route(BASE+CONFIRM,lambda route:checks.append(route))
        self.page.route(BASE+'state',lambda route:states.append(route))
        with self.page.expect_request(BASE+CONFIRM):
            self.click('检查登录')
        expect(self.channel).to_contain_text('检查中')
        self.click('协作画板')
        with self.page.expect_request(BASE+'state'):
            self.click('收藏与路由')
        stale=self.demo.plugin('paoe-intake','state',{}, {})
        with self.page.expect_response(BASE+CONFIRM) as reply:
            checks[0].fulfill(json=YES)
        reply.value.finished()
        states[0].fulfill(json={'ok':True,**stale})
        expect(self.status).to_have_text('已登录')
        self.assertEqual(self.posts,[(CONFIRM,{})])

    def test_switch_during_confirmation_shares_one_reply(self):
        self.open_panel()
        checks=[]
        self.page.route(BASE+CONFIRM,lambda r:checks.append(r))
        self.click('打开小红书登录')
        expect(self.channel).to_contain_text('完成登录')
        with self.page.expect_request(BASE+CONFIRM):
            self.click('检查登录')
        self.click('协作画板')
        self.click('收藏与路由')
        expect(self.channel).to_contain_text('检查中')
        self.return_events()
        checks[0].fulfill(json=YES)
        expect(self.status).to_have_text('已登录')
        expect(self.sync).to_be_visible()
        self.return_events()
        self.assertEqual([p for p,_ in self.posts],['login',CONFIRM])

    def test_readonly_load_never_checks(self):
        self.demo.readonly=True
        self.open_panel()
        self.return_events()
        expect(self.find('.channels')).not_to_be_visible()
        expect(self.find('.channel button')).to_have_count(0)
        self.assertFalse(self.posts)

    def test_status_updates_fit_narrow_windows(self):
        self.open_panel()
        p=self.page
        # The login repair ships independently of the candidate artwork.
        skins = self.find('.appearance select option').evaluate_all('items=>items.map(o=>o.value)')
        self.assertIn('film-negative', skins)
        for skin in skins:
            p.set_viewport_size(dict(width=1440,height=900))
            self.find('.appearance select').select_option(skin)
            expect(self.find('#app')).to_have_attribute('data-skin',skin)
            p.set_viewport_size(dict(width=390,height=844))
            self.page.route(BASE+CONFIRM,lambda r:r.fulfill(json=NO),times=1)
            self.click('检查登录')
            expect(self.channel).to_contain_text(NO['message'])
            self.click('检查登录')
            expect(self.sync).to_be_visible()
            self.assertTrue(self.channel.evaluate("""e=>[...e.querySelectorAll('button')].every(b=>{
                const r=b.getBoundingClientRect()
                return r.left>=0 && r.right<=innerWidth && b.scrollWidth<=b.clientWidth
            })"""))
            self.shot('xhs-'+skin+'-narrow')
        self.assertEqual([p for p,_ in self.posts],[CONFIRM]*(2*len(skins)))

    def test_confirmed_reopen_and_inconclusive_check(self):
        self.demo.xhs_logged_in=True
        self.open_panel()
        self.click('打开小红书窗口')
        expect(self.channel).to_contain_text('专窗已打开')
        self.shot('reopened')
        notice='未确认小红书登录，请在专用窗口检查本人入口或安全验证。'
        self.page.route(BASE+CONFIRM,lambda r:r.fulfill(json=dict(YES,confirmed=False,message=notice)))
        self.click('检查登录')
        expect(self.channel).to_contain_text('本次未确认')
        expect(self.status).to_have_text('上次检查已登录')
        expect(self.sync).to_be_visible()
        self.shot('uncertain')
        self.page.set_viewport_size(dict(width=360,height=800))
        self.channel.scroll_into_view_if_needed()
        self.shot('uncertain-360')
        self.assertTrue(self.channel.evaluate('el=>el.scrollWidth<=el.clientWidth'))

    def test_double_click_sends_one_open(self):
        self.open_panel()
        launch=[]
        self.page.route(BASE+'login',lambda route:launch.append(route))
        with self.page.expect_request(BASE+'login'):
            self.channel.get_by_role('button',name='打开小红书登录').dblclick()
        launch[0].fulfill(json=dict(ok=True,launched=True))
        expect(self.channel).to_contain_text('完成登录')
        self.assertEqual(self.posts,[('login',dict(platform='xiaohongshu'))])

    def test_busy_launch_and_private_error(self):
        self.open_panel()
        busy='正在采集，请稍后再试'
        locked='小红书专窗被占用，请关闭专用窗口后重试'
        pending='小红书专窗未就绪，请稍后再试'
        cases=[(400,locked,locked),(400,pending,pending),(400,busy,busy),
               (500,str(Path.cwd()/'private/token=secret'),'未能打开小红书专窗')]
        for code,raw,shown in cases:
            self.page.route(BASE+'login',lambda r:r.fulfill(status=code,json=dict(ok=False,error=raw)),times=1)
            self.click('打开小红书登录')
            expect(self.channel).to_contain_text(shown)
            expect(self.channel).not_to_contain_text('secret')
            self.assertIn('status of '+str(code),self.issues.pop())
            self.return_events()
            self.shot('launch-'+str(code))
        self.assertEqual([p for p,_ in self.posts],['login']*len(cases))
