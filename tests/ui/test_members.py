"""Exercise the real appearance picker, roster drawer and return to a selected home."""
from test_desktop import DesktopCase, expect


class Members(DesktopCase):
    def roster(self):
        roles=['现场收音与声音剪辑','校对与发布','摄影指导','主创访谈','剪辑助理','后期调色','视觉设计','灯光与置景']
        for i in range(7,101):
            staff=f'S{i:03}'
            self.demo.people.append(dict(id=staff,staff=staff,pid='1101' if i<30 else '1102',
                                         tasks=[],role=roles[(i-7)%len(roles)],presence='sleeping',error='',focus=''))
        self.demo.people[10]['role']='展览导览与现场布置，负责统筹视觉设计、场地勘察、双语标牌校对与布展时的动线核查。'
        self.demo.active='vfd-console'
        self.start()
        self.click('成员')

    def test_all_members_from_first_to_last(self):
        self.roster()
        rows=self.find('.member-row')
        expect(rows).to_have_count(100)
        people=self.find('.member-list')
        images=people.locator('svg.portrait')
        expect(images).to_have_count(100)
        self.assertTrue(images.evaluate_all('''all=>new Set(all.map(n=>n.innerHTML)).size===100 &&
            all.every((n,i)=>n.getAttribute('viewBox')==='0 0 24 24' &&
                n.closest('.member-face').dataset.portrait===String(i+1))'''))
        expect(rows.first).to_contain_text('山谷来信')
        expect(rows.first).to_contain_text('项目统筹')
        expect(rows.nth(1)).to_contain_text('休眠 · 等待')
        expect(people.locator('.bongo')).to_have_count(0)
        for w,h in [(1440,900),(720,480),(390,730),(320,525)]:
            self.page.set_viewport_size(dict(width=w,height=h))
            for row in (rows.first,rows.last):
                row.scroll_into_view_if_needed()
                expect(row).to_be_in_viewport(ratio=1)
            self.assertTrue(people.evaluate("""e=>{
                const r=e.getBoundingClientRect()
                return r.bottom===e.closest('.panel').getBoundingClientRect().bottom &&
                    r.height>=innerHeight-160 && e.scrollWidth<=e.clientWidth
            }"""))
            rows.first.scroll_into_view_if_needed()
            self.shot('members-'+str(w))
        rows.last.click()
        expect(self.find('[data-node="S100"]')).to_be_in_viewport()
        expect(self.find('.panel')).to_be_hidden()

    def test_search_and_live_status_keep_position(self):
        self.roster()
        q=self.find('.members input')
        rows=self.find('.member-row')
        q.fill('春季影展')
        expect(rows).to_have_count(73)
        q.fill('S0')
        expect(rows).to_have_count(99)
        row=rows.nth(73)
        row.focus()
        top=self.find('.member-list').evaluate('e=>e.scrollTop')
        self.assertGreater(top,0)
        self.demo.notify('presence',{'S074':'active'})
        expect(row).to_contain_text('活跃')
        expect(row).to_be_focused()
        self.demo.people[73].update(role='现场统筹',presence='active')
        self.demo.notify('snapshot',{'changed':['S074']})
        expect(row).to_contain_text('现场统筹')
        expect(row).to_be_focused()
        self.assertEqual(self.find('.member-list').evaluate('e=>e.scrollTop'),top)
        q.fill('不存在的名称')
        expect(self.find('.member-list')).to_have_text('未找到成员')
        q.press('Escape')
        expect(q).to_have_value('')
        q.fill('校对展签')
        expect(rows).to_have_count(1)
        q.press('ArrowDown')
        expect(rows.first).to_be_focused()
        self.page.keyboard.press('Enter')
        expect(self.find('[data-node=S005] .detail')).to_be_visible()

    def test_picker_keyboard_dismiss_apply_and_small_screens(self):
        self.start()
        select=self.find('.appearance select')
        self.click('成员')
        q=self.find('.members input')
        q.fill('S002')
        select.click()
        expect(select.locator('.skin-chip[style]')).to_have_count(8)
        self.shot('picker-open')
        position=self.find('.scene').evaluate('e=>e.style.transform')
        self.page.keyboard.press('ArrowDown')
        self.page.keyboard.press('Escape')
        expect(q).to_be_visible()
        self.assertFalse(any(path=='skins/active' for path,_ in self.demo.log))
        select.click()
        self.page.keyboard.press('Home')
        self.page.keyboard.press('ArrowDown')
        self.page.keyboard.press('Enter')
        expect(self.find('#app')).to_have_attribute('data-skin','film-negative')
        expect(q).to_have_value('S002')
        expect(self.find('.members .member-face')).to_have_attribute('data-portrait','2')
        expect(self.find('.members svg.pixel-head')).to_be_visible()
        self.assertEqual(self.find('.scene').evaluate('e=>e.style.transform'),position)
        self.click('关闭')
        for width,height in [(720,450),(390,650),(320,360)]:
            self.page.set_viewport_size(dict(width=width,height=height))
            select.click()
            self.page.keyboard.press('End')
            option=select.locator('option').last
            expect(option).to_be_in_viewport(ratio=1)
            self.page.keyboard.press('Escape')
        self.assertEqual([d['id'] for path,d in self.demo.log if path=='skins/active'],['film-negative'])

    def test_retired_view_absent_from_navigation_and_settings(self):
        self.start()
        self.click('更多操作')
        expect(self.find('.panel')).to_be_visible()
        expect(self.page.get_by_text('旧版记录')).to_have_count(0)
        self.click('关闭')
        self.click('工作区设置')
        expect(self.find('.settings-section')).not_to_have_count(0)
        expect(self.page.get_by_text('旧版记录')).to_have_count(0)
