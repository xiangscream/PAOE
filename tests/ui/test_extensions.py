"""Verify optional views using disposable metadata and no external traffic."""
from playwright.sync_api import expect
from test_desktop import DesktopCase
from plugin_fixture import Plugins


class Extensions(DesktopCase):
    fixture=Plugins

    def test_method_choices_fit_the_pane_with_counts_and_keyboard_focus(self):
        original=self.demo.overview
        def catalog():
            data=original()
            for kind,count in [('workflows',12),('skills',26),('tools',28)]:
                data[kind]=[dict(data[kind][0],id=str(i)) for i in range(count)]
            data['frictions']['total']=107
            return data
        self.demo.overview=catalog
        self.start()
        self.click('方法与演进')
        choices=self.find('.method-tabs')
        expect(choices.locator('.code')).to_have_text(['12','26','28','107'])
        for width in [390,320,440,1024]:
            self.page.set_viewport_size(dict(width=width,height=820))
            with self.subTest(width=width):
                self.assertTrue(choices.evaluate("""nav=>{
                  const bounds=nav.getBoundingClientRect()
                  return nav.scrollWidth<=nav.clientWidth && [...nav.children].every(button=>{
                    const rect=button.getBoundingClientRect()
                    return rect.left>=bounds.left && rect.right<=bounds.right+1 &&
                           button.scrollWidth<=button.clientWidth && rect.height>=32
                  })
                }"""))
        self.page.set_viewport_size(dict(width=320,height=820))
        choices.get_by_role('button',name='工具',exact=True).focus()
        self.page.keyboard.press('Tab')
        last=choices.get_by_role('button',name='摩擦与改进',exact=True)
        expect(last).to_be_focused()
        self.page.keyboard.press('Enter')
        expect(last).to_have_attribute('aria-pressed','true')
        expect(self.find('.issues .method-row').first).to_be_visible()
        self.shot('methods-short')

    def test_read_methods_and_record(self):
        self.start()
        self.click('方法与演进')
        rows=self.find('.method-row')
        expect(rows).to_have_count(4)
        expect(self.find('.method-tabs button').first).to_contain_text('4')
        self.shot('rsi-methods')
        self.shot('rsi-methods-v2')
        query=self.page.get_by_label('查找方法或摩擦')
        query.fill('时间码')
        expect(rows).to_have_count(1)
        rows.first.click()
        expect(self.find('.md-preview')).to_contain_text('准备原片')
        self.shot('rsi-original')
        self.click('关闭')
        query.fill('')
        expect(self.find('.method-tools select')).to_be_hidden()
        expect(self.find('.method-list')).not_to_contain_text('已退役')
        self.click('技能')
        expect(rows.first).to_contain_text('近 30 天')
        self.shot('rsi-skills')
        self.click('工具')
        expect(self.find('.methods-page')).not_to_contain_text('file:///')
        self.shot('rsi-tools')
        self.page.get_by_label('按维护者筛选').select_option('S003')
        expect(rows).to_have_count(1)
        expect(rows.first).to_contain_text('FFmpeg')
        rows.first.click()
        expect(self.find('.tool-fields')).to_contain_text('输入与输出')
        self.page.get_by_text('核验说明',exact=True).click()
        expect(self.find('.tool-note').first).to_contain_text('file:///example/Media%20Lab')
        self.page.get_by_text('目录原文',exact=True).click()
        expect(self.find('.tool-note pre')).to_be_visible()
        self.shot('rsi-tool-detail')
        self.click('关闭')
        self.click('摩擦与改进')
        self.shot('rsi-frictions')
        self.click('未标状态 2')
        expect(rows).to_have_count(2)
        self.click('＋ 记一条摩擦')
        self.shot('rsi-add')
        form=self.find('dialog.issue-form')
        form.get_by_label('标题').fill('定位后希望保留原件标题')
        form.get_by_label('经过').fill('从文稿回到画板时难以区分同名文件。')
        self.click('记入摩擦表')
        expect(rows.first).to_contain_text('定位后希望保留')
        self.assertEqual(6,len(self.demo.records))

    def test_clip_and_sources(self):
        self.start()
        self.click('收藏与路由')
        rows=self.find('.asset-row')
        expect(rows).to_have_count(5)
        self.shot('intake-hub')
        self.shot('intake-hub-v2')
        self.click('选择收藏夹')
        self.page.get_by_label('外景与运镜').check()
        self.shot('intake-folders')
        self.click('保存选择')
        expect(self.find('.intake-feedback')).to_contain_text('2 个收藏夹')
        self.assertEqual(self.demo.config,['11','12'])
        self.click('同步 B 站收藏')
        expect(self.find('.intake-feedback')).to_contain_text('跳过 2 条')
        self.click('检查登录')
        self.demo.need_login=True
        self.click('抓取小红书收藏')
        expect(self.find('.login-note')).to_contain_text('请先在专用窗口登录')
        self.click('打开小红书登录')
        expect(self.find('.login-note')).to_contain_text('完成登录')
        self.click('绑定浏览器插件')
        pair=self.page.get_by_label('本机配对串')
        expect(pair).to_have_attribute('type','password')
        self.shot('intake-pair')
        self.page.evaluate("navigator.clipboard.writeText=async text=>{window.copied=text}")
        self.click('复制配对串')
        expect(self.find('dialog.intake-form')).to_contain_text('已复制')
        self.assertTrue(self.page.evaluate('window.copied').endswith('/fixture'))
        self.click('关闭')
        expect(pair).to_have_count(0)
        self.find('.asset-main').first.click()
        expect(self.find('.panel')).to_contain_text('P2 · 0:57')
        self.shot('intake-original')
        with self.page.expect_response('**/api/plugins/paoe-intake/folder'):
            self.click('所在文件夹')
        self.assertEqual([{'asset_id':self.demo.assets[0]['asset_id']}],
                         [v for k,v in self.demo.log if k.endswith('/folder')])
        with self.page.expect_response('**/api/open'):
            self.click('P2 · 0:57 ↗')
        self.assertIn('p=2&t=57',next(d['url'] for k,d in self.demo.log if k=='open'))
        self.click('学习轨迹 ↗')
        expect(self.find('.md-preview')).to_contain_text('清晨先到石桥')
        self.click('关闭')
        self.click('＋ 手动投递')
        self.page.get_by_label('链接或本地视频路径').fill('https://example.org/field')
        self.page.get_by_label('标题（选填）').fill('镜头同步方法')
        self.page.get_by_label('关联项目').select_option('1101')
        self.page.get_by_label('同时加入建议列表').check()
        self.shot('intake-add')
        self.click('保存到收藏')
        expect(rows.first).to_contain_text('镜头同步方法')
        delivery,=[d for path,d in self.demo.log if path.endswith('/add')]
        self.assertEqual(delivery['project_hint'],'1101')
        self.assertIs(delivery['route_to_guapi'],True)
        self.page.get_by_label('查找收藏').fill('声音采集')
        expect(rows).to_have_count(1)

    def test_copy_local_position(self):
        self.demo.readonly=True
        self.start()
        self.page.evaluate("navigator.clipboard.writeText=async text=>{window.copied=text}")
        self.click('收藏与路由')
        self.find('.asset-main').last.click()
        expect(self.find('.panel')).to_contain_text('石桥清晨.mp4')
        self.click('复制视频位置')
        self.assertEqual(self.page.evaluate('window.copied'),self.demo.assets[-1]['original_ref'])
        self.click('复制 0:07 定位链接')
        self.assertTrue(self.page.evaluate('window.copied').endswith('#t=7'))
        expect(self.find('.panel').get_by_text('浏览器打开')).to_have_count(0)
        self.assertFalse([p for p,d in self.demo.log if p=='open' or p.endswith('/folder')])
        self.shot('local-clip')

    def test_brief_is_a_suggestion(self):
        self.start()
        toggle=self.find('.brief-handle')
        expect(toggle).to_contain_text('4 条建议')
        self.shot('guapi-collapsed')
        position=self.find('.scene').evaluate('e=>e.style.transform')
        toggle.click()
        self.click('火力全开')
        expect(self.find('.mode')).to_have_attribute('aria-pressed','true')
        self.shot('guapi-full-power')
        self.shot('guapi-hierarchy-v2')
        self.find('.appearance select').select_option('film-negative')
        expect(self.find('#app')).to_have_attribute('data-skin','film-negative')
        self.shot('guapi-hierarchy-v2-negative')
        expect(self.find('.brief-select')).to_have_count(3)
        expect(self.find('.brief-copy h2')).to_contain_text('石桥')
        expect(self.find('.suggestion-meta kbd')).to_have_count(2)
        reply=self.page.get_by_label('下一句话草稿')
        expect(reply).to_have_value('')
        reply.press('Tab')
        expect(reply).to_have_value(self.demo.brief['items'][0]['suggested_reply'])
        self.shot('guapi-accepted')
        reply.fill('保留我自己的意见')
        new=[dict(i,title='改动后的标题') if i['id']=='a' else i for i in self.demo.brief['items']]
        self.demo.notify('plugin:paoe-guapi-corner:brief',dict(items=new,enabled_full_power=True))
        expect(self.find('.brief-feed')).to_contain_text('改动后的标题')
        expect(reply).to_be_focused()
        expect(reply).to_have_value('保留我自己的意见')
        self.assertEqual(position,self.find('.scene').evaluate('e=>e.style.transform'))
        bounds=reply.bounding_box()
        self.find('.brief-select').nth(1).click()
        self.assertEqual(bounds,reply.bounding_box())
        expect(self.find('.brief-copy h2')).to_be_focused()
        reply.press('Escape')
        expect(reply).to_have_attribute('placeholder','写下你的想法…')
        self.find('.brief-select').first.click()
        expect(reply).to_have_value('保留我自己的意见')
        self.click('收起建议')
        toggle.click()
        expect(reply).to_have_value('保留我自己的意见')
        self.click('定位节点')
        expect(self.find('.linked-task')).to_contain_text('确认外景拍摄计划')
        self.click('查看原稿 ↗')
        expect(self.find('.md-preview')).to_be_visible()
        self.click('关闭')
        self.find('.brief-select').last.click()
        self.click('查看原稿 ↗')
        expect(self.find('.panel')).to_contain_text('原件身份与覆盖实证')
        self.assertEqual([v for k,v in self.demo.log if k.endswith('/brief') and v],[{'enabled_full_power':True}])
        self.assertFalse(self.demo.mutations)

    def test_withdrawn_replies_stay_with_their_authoring_context(self):
        self.start()
        # Board nodes can precede the first brief response. Keyboard users
        # cannot focus the collapsed control until it becomes visible.
        toggle=self.find('.brief-handle')
        expect(toggle).to_be_visible()
        toggle.press('Enter')
        expect(self.find('.mode')).to_be_focused()
        writer=self.page.get_by_label('下一句话草稿')
        writer.fill('我只想给石桥这段提意见')
        self.demo.notify('plugin:paoe-guapi-corner:brief',
                         dict(items=self.demo.brief['items'][1:],enabled_full_power=False))
        expect(self.find('.brief-actions')).to_be_hidden()
        expect(writer).to_be_focused()
        self.find('.brief-select').first.press('Enter')
        expect(writer).to_have_value('')
        self.find('.brief-select').filter(has_text='石桥').press('Enter')
        expect(writer).to_have_value('我只想给石桥这段提意见')
        expect(self.find('.brief-actions')).to_be_hidden()
        writer.fill('')
        expect(self.find('.brief-copy h2')).to_contain_text('声音采集表')
        self.click('收起建议')
        expect(self.find('.brief-handle')).to_be_focused()
        self.assertFalse(self.demo.mutations)

    def test_preview_no_writes(self):
        self.demo.readonly=True
        self.start()
        self.click('工作区设置')
        expect(self.find('.settings-section')).not_to_have_count(0)
        expect(self.page.get_by_role('switch')).to_have_count(0)
        self.click('方法与演进')
        self.click('摩擦与改进')
        expect(self.page.get_by_text('＋ 记一条摩擦')).to_have_count(0)
        self.click('收藏与路由')
        expect(self.find('.asset-main')).to_have_count(5)
        expect(self.find('.channels button,.intake-head button')).to_have_count(0)
        self.find('.asset-main').first.click()
        expect(self.page.get_by_text('复制母本位置')).to_be_visible()
        expect(self.find('.panel').get_by_text('所在文件夹')).to_have_count(0)
        self.click('关闭')
        self.click('协作画板')
        self.find('.brief-handle').click()
        self.click('火力全开')
        self.assertFalse([p for p,d in self.demo.log if p.startswith('plugins/') and d])

    def test_reconnect_keeps_own_draft(self):
        self.start()
        self.find('.brief-handle').click()
        writer=self.page.get_by_label('下一句话草稿')
        writer.fill('核对清晨收音')
        self.demo.notify('disconnect',{})
        expect(self.find('.connection')).to_contain_text('连接中断')
        self.demo.brief['items'][0]['title']='离线时更新的建议'
        expect(self.find('.connection')).to_be_hidden(timeout=6500)
        expect(self.find('.brief-feed')).to_contain_text('离线时更新的建议',timeout=1500)
        expect(writer).to_have_value('核对清晨收音')
        self.assertEqual(len([v for k,v in self.demo.log if k.endswith('/brief')]),2)

    def test_switch_packages(self):
        self.start()
        self.click('工作区设置')
        switches=self.page.get_by_role('switch')
        expect(switches).to_have_count(3)
        self.shot('plugins-settings')
        for key,slot in [('收藏与路由','[aria-label="收藏与路由"]'),('方法与演进','[aria-label="方法与演进"]'),
                         ('瓜皮信息角','.brief-handle')]:
            self.page.get_by_role('switch',name='关闭'+key).click()
            expect(self.find(slot)).to_have_count(0)
            self.page.get_by_role('switch',name='启用'+key).click()
            expect(self.find(slot)).to_have_count(1)
        self.click('协作画板')
        expect(self.find('.work')).to_have_count(3)

    def test_method_search_only_includes_active_catalog(self):
        overview=self.demo.overview
        def catalog():
            data=overview()
            for key in ('skills','workflows'):
                data[key].append(dict(data[key][0],title='旧版远景工作法',status='retired'))
                data[key].append(dict(data[key][0],title='旧版远景实验',status='draft'))
            return data
        self.demo.overview=catalog
        self.start()
        self.click('方法与演进')
        for name in ['工作流','技能']:
            self.click(name)
            expect(self.find('.method-row')).to_have_count(4)
            self.page.get_by_label('查找方法或摩擦').fill('旧版远景')
            expect(self.find('.method-row')).to_have_count(0)
