"""Exercise explicit user selection, interrupted imports and legacy rows offline."""
from playwright.sync_api import expect
from test_desktop import DesktopCase
from plugin_fixture import Plugins


class Candidates(DesktopCase):
    fixture=Plugins

    def test_cover_only_archive_can_request_one_video(self):
        item=self.demo.assets[1]
        item.update(capture_status='complete',transcript_status='text_ready')
        self.start()
        self.click('收藏与路由')
        self.find('.asset-main').filter(has_text='视频未核实').click()
        expect(self.find('.panel')).to_contain_text('已含正文')
        self.click('补采视频')
        expect(self.find('.panel')).to_contain_text('视频已保存')
        expect(self.find('.panel')).to_contain_text('复制视频位置')
        self.assertEqual([d for path,d in self.demo.log if path.endswith('/refresh-video')],
                         [dict(asset_ids=[item['asset_id']])])
        self.shot('video-ready')

    def open_candidates(self):
        for item in self.demo.assets[:2]:
            item.update(intake_stage='candidate',exm_ref='')
        self.start()
        self.click('收藏与路由')
        expect(self.find('.asset-row')).to_have_count(len(self.demo.assets))
        self.fields=self.find('.asset-check input')
        self.approve=self.page.get_by_role('button',name='读取正文并归档')
        self.requests=lambda:[data for path,data in self.demo.log if path.endswith('/hydrate')]

    def test_manual_selection_and_interrupted_login(self):
        self.open_candidates()
        self.demo.need_login=True
        expect(self.approve).to_be_disabled()
        expect(self.fields).to_have_count(2)
        expect(self.find('.asset-check :checked')).to_have_count(0)
        expect(self.find('.asset-row:has(.asset-check) .asset-target')).to_have_count(0)
        expect(self.find('.asset-row:not(:has(.asset-check)) .asset-target').first).to_be_visible()
        self.find('.asset-main').first.click()
        uses=self.find('.panel details').filter(has_text='查看可能的用途')
        expect(uses.locator('p').first).to_be_hidden()
        uses.locator('summary').click()
        expect(uses.locator('p').first).to_be_visible()
        self.assertFalse(any(k.endswith('/add') for k,v in self.demo.log))
        expect(self.find('.panel')).to_contain_text('尚未归档')
        expect(self.find('.panel .trajectory')).to_have_count(0)
        self.click('关闭')
        self.click('只看待选 · 2')
        expect(self.find('.asset-row')).to_have_count(2)
        self.fields.first.check()
        self.fields.last.check()
        self.shot('intake-candidates')
        self.assertFalse(self.requests())
        self.approve.click()
        expect(self.find('.intake-feedback')).to_contain_text('请先在专用窗口登录')
        expect(self.fields).to_have_count(1)
        expect(self.fields.first).to_be_checked()
        self.shot('intake-paused')
        ids=[i['asset_id'] for i in self.demo.assets[:2]]
        self.assertEqual(self.requests(),[dict(asset_ids=ids)])
        self.demo.need_login=False
        self.approve.click()
        expect(self.fields).to_have_count(0)
        expect(self.find('.asset-row')).to_have_count(5)
        self.assertEqual(self.requests(),[dict(asset_ids=ids),dict(asset_ids=ids[1:])])

    def test_filter_excludes_hidden_rows_and_no_implicit_approval(self):
        self.open_candidates()
        self.fields.first.check()
        self.page.get_by_label('按来源筛选').select_option('xiaohongshu')
        expect(self.approve).to_be_disabled()
        self.fields.first.check()
        self.click('清空选择')
        expect(self.approve).to_be_disabled()
        self.fields.first.check()
        self.approve.click()
        expect(self.fields).to_have_count(0)
        self.assertEqual(self.requests(),[dict(asset_ids=[self.demo.assets[1]['asset_id']])])
        self.assertEqual(self.demo.assets[0]['intake_stage'],'candidate')

    def test_select_all_follows_current_filter_until_explicit_approval(self):
        # The same search also matches an archived row and another source.
        self.demo.assets[0]['title']='展签 · 视频'
        self.demo.assets[3]['title']='展签 · 原件'
        card=self.demo.assets[1]
        self.demo.assets.extend(dict(card,asset_id='xiaohongshu:'+str(i),item_id=str(i),
            title='展签 · 参考 '+str(i),intake_stage='candidate',exm_ref='') for i in range(1,10))
        self.demo.assets.append(dict(card,asset_id='xiaohongshu:other',title='另一个专题',
                                     intake_stage='candidate',exm_ref=''))
        self.open_candidates()
        p=self.page
        all_rows=p.get_by_role('button',name='全选当前待选')
        search=p.get_by_label('查找收藏')
        search.fill('展签')
        p.get_by_label('按来源筛选').select_option('xiaohongshu')
        self.click('只看待选 · 10')
        self.fields.last.check()
        all_rows.press('Enter')
        expect(self.find('.asset-check :checked')).to_have_count(10)
        expect(all_rows).to_be_disabled()
        expect(self.find('.intake-selection')).to_contain_text('已选 10 条')
        self.shot('select-ten')
        self.fields.first.uncheck()
        expect(all_rows).to_be_enabled()
        self.click('清空选择')
        expect(self.find('.asset-check :checked')).to_have_count(0)
        all_rows.click()
        search.fill('找不到这一条')
        expect(all_rows).to_be_disabled()
        expect(self.approve).to_be_disabled()
        search.fill('展签')
        expect(self.find('.asset-check :checked')).to_have_count(0)
        self.click('只看待选 · 10')
        p.get_by_label('按来源筛选').select_option('')
        expect(self.find('.asset-row')).to_have_count(12)
        all_rows.click()
        expect(self.find('.asset-check :checked')).to_have_count(11)
        p.get_by_label('按来源筛选').select_option('xiaohongshu')
        expect(self.find('.asset-check :checked')).to_have_count(10)
        self.assertFalse(self.requests())
        ids=[item['asset_id'] for item in self.demo.assets if item['platform']=='xiaohongshu'
             and '展签' in item['title']]
        self.approve.click()
        expect(self.find('.asset-check')).to_have_count(0)
        self.assertEqual(self.requests(),[dict(asset_ids=ids)])
        self.assertEqual(self.demo.assets[0]['intake_stage'],'candidate')
        self.assertEqual(self.demo.assets[-1]['intake_stage'],'candidate')

    def test_select_all_never_splits_an_oversized_batch(self):
        card=self.demo.assets[1]
        self.demo.assets.extend(dict(card,asset_id='xiaohongshu:'+str(i),item_id=str(i),
            intake_stage='candidate',exm_ref='') for i in range(99))
        self.open_candidates()
        self.click('全选当前待选')
        expect(self.find('.asset-check :checked')).to_have_count(101)
        expect(self.find('.intake-selection')).to_contain_text('单次最多 100 条')
        expect(self.approve).to_be_disabled()
        self.fields.first.uncheck()
        expect(self.approve).to_be_enabled()
        self.assertFalse(self.requests())

    def test_toview_and_auto_archive_choice(self):
        self.open_candidates()
        self.click('选择收藏夹')
        expect(self.find('dialog[open]')).to_have_count(1)
        self.page.keyboard.press('Control+k')
        expect(self.find('dialog[open]')).to_contain_text('同步即归档')
        self.page.get_by_label('稍后再看').check()
        self.click('保存选择')
        expect(self.find('.intake-feedback')).to_contain_text('2 个收藏夹')
        self.assertEqual(self.demo.config,['11','toview'])
        self.assertFalse(self.requests())

    def fail_after_writing(self,route,change):
        calls=[]
        def fail(request):
            calls.append(request.request.post_data_json)
            change()
            request.fulfill(status=400,json={'ok':False,'message':"缺少字段 'rows'"})
        self.page.route('**/api/plugins/paoe-intake/'+route,fail)
        return calls

    def check_error(self):
        expect(self.find('.intake-feedback')).to_contain_text("缺少字段 'rows'")
        expect(self.find('.intake-feedback')).to_contain_text('已重读本机收藏')
        # Chromium logs the deliberately injected HTTP 400 even when the UI
        # has handled it. Never silence unrelated browser messages.
        self.assertEqual(len(self.issues),1)
        self.assertIn('status of 400',self.issues.pop())

    def test_second_page_error_keeps_first_twenty(self):
        card=self.demo.assets[1]
        self.demo.assets.clear()
        self.start()
        self.click('收藏与路由')
        expect(self.find('.asset-list')).to_contain_text('添加一条')
        def save_page():
            self.demo.assets.extend(dict(card,asset_id='xiaohongshu:'+str(i),item_id=str(i),
                title='展签设计 · '+str(i),intake_stage='candidate',exm_ref='') for i in range(20))
        self.click('检查登录')
        calls=self.fail_after_writing('sync',save_page)
        self.click('抓取小红书收藏')
        self.check_error()
        expect(self.find('.asset-row')).to_have_count(20)
        expect(self.find('.asset-check :checked')).to_have_count(0)
        self.assertEqual(calls,[dict(platform='xiaohongshu')])
        self.assertEqual(sum(k.endswith('intake/state') for k,_ in self.demo.log),2)
        self.shot('second-page-error')

    def test_partial_promotion_before_error(self):
        self.open_candidates()
        self.fields.first.check()
        self.fields.last.check()
        def archive_one():
            self.demo.assets[0].update(intake_stage='archived',exm_ref='Intake/学习记录.md')
        calls=self.fail_after_writing('hydrate',archive_one)
        self.approve.click()
        self.check_error()
        expect(self.fields).to_have_count(1)
        expect(self.fields.first).to_be_checked()
        self.assertEqual(calls,[dict(asset_ids=[item['asset_id'] for item in self.demo.assets[:2]])])

    def test_first_sync_confirms_visible_folder_selection(self):
        self.demo.config.clear()
        self.start()
        self.click('收藏与路由')
        self.click('同步 B 站收藏')
        expect(self.find('dialog[open]')).to_have_count(1)
        self.page.get_by_label('吃的').check()
        self.assertFalse([r for r in self.demo.log if r[0].endswith('/sync')])
        self.click('保存并同步')
        expect(self.find('.intake-feedback')).to_contain_text('跳过 2 条')
        self.assertEqual(self.demo.config,['14'])
        self.assertEqual([d for k,d in self.demo.log if k.endswith('/sync')],[dict(platform='bilibili')])

    def test_readonly_can_inspect_but_not_promote(self):
        self.demo.readonly=True
        self.open_candidates()
        self.click('只看待选 · 2')
        expect(self.find('.asset-row')).to_have_count(2)
        expect(self.page.get_by_role('button',name='全选当前待选')).to_have_count(0)
        expect(self.approve).to_have_count(0)
        expect(self.fields).to_have_count(0)
        self.assertFalse(self.requests())
