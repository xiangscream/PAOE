"""Desktop polish regressions. Requests and records stay in this test instance."""
import base64
from urllib.parse import parse_qs, urlsplit
from playwright.sync_api import expect
from test_desktop import DesktopCase
from plugin_fixture import Plugins


class Details(DesktopCase):
    fixture=Plugins

    def test_protected_media_waits_for_local_recheck_and_keeps_the_selection(self):
        item=self.demo.assets[0]
        cover='derived/cover.png'
        photo='derived/images/001.png'
        item.update(cover_file=cover,intake_stage='candidate',exm_ref='',
                    image_issues={cover:'protected',photo:'protected'})
        plugin=self.demo.plugin
        def with_album(key,route,query,data):
            result=plugin(key,route,query,data)
            if key=='paoe-intake' and route=='item':result['derived']=[cover,photo]
            return result
        self.demo.plugin=with_album
        self.start()
        images=[]
        png=base64.b64decode(self.page.evaluate("document.createElement('canvas').toDataURL().split(',')[1]"))
        def image(route):
            images.append(parse_qs(urlsplit(route.request.url).query)['file'][0])
            route.fulfill(content_type='image/png',body=png)
        self.page.route('**/api/plugins/paoe-intake/media?*',image)
        self.click('收藏与路由')
        expect(self.find('.image-notice')).to_contain_text('1 张封面暂不可读')
        expect(self.find('.asset-cover[role=img]')).to_have_accessible_name('封面 · 受保护')
        self.find('.asset-main').first.click()
        expect(self.find('.panel')).to_contain_text('封面受保护')
        self.find('.panel .attachments summary').click()
        expect(self.find('.gallery-cell')).to_contain_text('图 1 · 受保护')
        self.shot('cover-protected')
        self.click('关闭')
        self.click('只看待选 · 1')
        self.find('.asset-check input').check()
        expect(self.find('.asset-cover img')).to_have_count(0)
        self.assertFalse(images)
        item['image_issues']={}
        self.click('重新检查')
        expect(self.find('.image-notice')).to_be_hidden()
        self.find('.asset-cover img').evaluate('img=>img.decode()')
        self.assertEqual(images,[cover])
        expect(self.find('.asset-check input')).to_be_checked()
        self.assertFalse(any(k.endswith(('/sync','/hydrate')) for k,_ in self.demo.log))

    def test_explicit_cover_repair_uses_visible_ids_and_keeps_pending_selection(self):
        item=self.demo.assets[1]
        cover='derived/cover.webp'
        item.update(cover_file=cover,intake_stage='candidate',exm_ref='',image_issues={cover:'protected'})
        self.demo.assets.append(dict(item,asset_id='xiaohongshu:another9',title='另一条收藏'))
        plugin=self.demo.plugin
        repairs=[]
        def restore(key,route,query,data):
            if route=='xiaohongshu/covers':
                repairs.append(data)
                item.update(image_issues={},cover_preview=True)
                return dict(requested=1,restored=1)
            return plugin(key,route,query,data)
        self.demo.plugin=restore
        self.start()
        png=base64.b64decode(self.page.evaluate("""()=>{
            const c=document.createElement('canvas'),g=c.getContext('2d')
            g.fillStyle='#365e51';g.fillRect(0,0,300,150)
            g.fillStyle='white';g.font='40px sans-serif';g.fillText('TEST',100,100)
            return c.toDataURL().split(',')[1]
        }"""))
        self.page.route('**/api/plugins/paoe-intake/cover-preview?*',
                        lambda r:r.fulfill(content_type='image/png',body=png))
        self.click('收藏与路由')
        self.find('input[aria-label="查找收藏"]').fill(item['title'])
        self.find('.asset-check input').check()
        self.page.set_viewport_size(dict(width=390,height=840))
        self.shot('repair-before')
        self.assertFalse(repairs)
        self.click('从小红书补封面')
        expect(self.find('.image-notice')).to_be_hidden()
        self.find('.asset-cover img').evaluate('img=>img.decode()')
        expect(self.find('.asset-check input')).to_be_checked()
        self.assertEqual(repairs,[dict(asset_ids=[item['asset_id']])])
        self.shot('repair-after')
        self.find('.asset-main').click()
        self.find('.asset-hero img').evaluate('img=>img.decode()')
        self.assertFalse(any(k.endswith(('/sync','/hydrate')) for k,_ in self.demo.log))

    def test_delayed_cover_and_text_state(self):
        items=self.demo.assets
        items[0].update(cover_file='derived/cover.png',transcript_status='ready',distill_status='pending')
        items[1].update(transcript_status='text_ready',distill_status='distilled')
        self.start()
        held=[]
        media='**/api/plugins/paoe-intake/media?*'
        self.page.route(media,lambda route:held.append(route))
        with self.page.expect_request(media):
            self.click('收藏与路由')
        rows=self.find('.asset-row')
        expect(rows.first).to_contain_text('已含字幕')
        expect(rows.first).to_contain_text('待深读')
        expect(rows.nth(1)).to_contain_text('已含正文')
        expect(rows.nth(1)).to_contain_text('已深读')
        expect(self.find('.asset-list')).not_to_contain_text('note.md')
        expect(self.find('.asset-list .trajectory')).to_have_count(0)
        expect(self.find('.asset-cover')).to_have_count(len(items))
        expect(self.find('.asset-cover img')).to_have_count(1)
        before=rows.evaluate_all('rows=>rows.map(row=>row.getBoundingClientRect().toJSON())')
        png=base64.b64decode(self.page.evaluate("""()=>{
           const canvas=document.createElement('canvas')
           canvas.width=20;canvas.height=120
           const g=canvas.getContext('2d');g.fillRect(0,0,20,120)
           return canvas.toDataURL().split(',')[1]
        }"""))
        def release_image(index):
            self.assertEqual(len(held),1)
            route=held.pop()
            request=urlsplit(route.request.url)
            self.assertEqual(parse_qs(request.query),
                             dict(asset_id=[items[index]['asset_id']],file=['derived/cover.png']))
            self.assertEqual(request.netloc,urlsplit(self.url).netloc)
            route.fulfill(content_type='image/png',body=png)
        release_image(0)
        self.find('.asset-cover img').evaluate('img=>img.decode()')
        after=rows.evaluate_all('rows=>rows.map(row=>row.getBoundingClientRect().toJSON())')
        self.assertEqual(before,after)
        # Use a different note that just acquired a cover so Chromium cannot
        # satisfy the request from the first row's decoded image.
        items[1]['cover_file']='derived/cover.png'
        with self.page.expect_request(media):
            rows.nth(1).click(position=dict(x=5,y=6))
        expect(self.find('.panel .asset-cover img')).to_have_count(1)
        tray=self.find('.asset-actions')
        before=tray.bounding_box()
        release_image(1)
        self.find('.panel .asset-cover img').evaluate('img=>img.decode()')
        self.assertEqual(before,tray.bounding_box())
        self.click('学习轨迹 ↗')
        expect(self.find('.md-preview')).to_contain_text('清晨先到石桥')

    def test_loading_has_content_geometry_and_respects_reduced_motion(self):
        self.start()
        self.page.emulate_media(reduced_motion='reduce')
        for title,route,location,row,snapshot in [
                ('收藏与路由','paoe-intake/state','.asset-list','.asset-row','intake'),
                ('方法与演进','paoe-rsi/overview','.method-list','.method-row','methods')]:
            held=[]
            self.page.route('**/api/plugins/'+route,lambda route:held.append(route))
            self.click(title)
            group=self.find(location+' .skeleton')
            expect(group).to_be_visible()
            expect(group).to_have_css('animation-name','none')
            a=group.locator('.skeleton-row').first.bounding_box()
            self.shot(snapshot+'-loading')
            held.pop().continue_()
            expect(group).to_have_count(0)
            expect(self.find(row).first).to_be_visible()
            b=self.find(row).first.bounding_box()
            for field in ['width','height','x','y']:
                self.assertAlmostEqual(a[field],b[field],delta=2,msg=title+' '+field)

    def test_only_one_modal_even_with_late_folder_response(self):
        self.start()
        held=[]
        self.page.route('**/api/plugins/paoe-intake/bilibili/folders',lambda route:held.append(route))
        self.click('收藏与路由')
        self.click('选择收藏夹')
        dialog=self.find('dialog[open]')
        expect(dialog.locator('.skeleton')).to_be_visible()
        self.page.keyboard.press('Escape')
        self.click('＋ 手动投递')
        held.pop().continue_()
        for page,button in [(None,None),(None,'绑定浏览器插件'),('方法与演进','＋ 记一条摩擦'),
                            ('工作区设置','配置向导')]:
            if page:
                self.click(page)
            if button:
                self.click(button)
            expect(dialog).to_have_count(1)
            self.page.keyboard.press('Control+k')
            expect(dialog).to_have_count(1)
            expect(self.find('dialog.jump')).not_to_be_visible()
            self.page.keyboard.press('Escape')
            expect(dialog).to_have_count(0)

    def test_two_line_brief_and_long_scroll(self):
        self.demo.brief['items']=self.demo.brief['items'][:2]
        issue=self.demo.brief['items'][0]
        issue.update(title='回到 PAOE，先看一条摘录能不能接回原来的想法',
                     summary='上次你说，高光亮了，切回来还是得想下一步。试用画板里有一段声音地图的摘录。先看第七秒，你上次想让街道先开口，这里正好能看见开头怎么写。')
        self.start()
        self.find('.brief-handle').click()
        writer=self.page.get_by_label('下一句话草稿')
        writer.fill('保留五秒街声。先给我看旁白从哪里进，再看另一条。')
        pane=self.find('.brief-copy')
        original=writer.bounding_box()
        for skin in ['swiss-light','film-negative','vfd-console','slate-dark','warm-paper','pixel-studio','glass-aurora','terminal-amber']:
            self.find('.appearance select').select_option(skin)
            expect(self.find('#app')).to_have_attribute('data-skin',skin)
            self.assertTrue(pane.evaluate('e=>e.scrollHeight<=e.clientHeight+1'),skin)
            self.assertEqual(writer.bounding_box(),original)
            if skin in ('swiss-light','film-negative'):
                self.shot('return-'+skin)
        issue['summary']*=8
        self.demo.notify('plugin:paoe-guapi-corner:brief',self.demo.brief)
        expect(self.find('.brief-copy p')).to_have_text(issue['summary'])
        self.assertTrue(pane.evaluate('e=>{e.scrollTop=e.scrollHeight;return e.scrollTop>0}'))
        self.assertEqual(writer.bounding_box(),original)
        expect(writer).to_have_value('保留五秒街声。先给我看旁白从哪里进，再看另一条。')

    def test_empty_groups_and_full_row_navigation(self):
        for member in self.demo.people:
            for task in member['tasks']:
                task.update(needs_review=False,state='doing',waiting='')
        self.start()
        self.click('任务清单')
        expect(self.find('.task-group')).to_have_count(1)
        expect(self.find('.task-group')).not_to_contain_text('待你拍板')
        self.shot('list-view-no-empty')
        self.find('.task-row').first.click(position=dict(x=3,y=5))
        expect(self.find('.panel')).to_be_visible()
        self.click('关闭')
        self.click('记忆检索')
        self.find('.search-hit').first.click(position=dict(x=2,y=7))
        expect(self.find('.md-preview')).to_contain_text('清晨先到石桥')
