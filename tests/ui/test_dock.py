"""Solo and shared shelves are a view of existing work links, never a new object."""
from copy import deepcopy
from playwright.sync_api import expect
from test_desktop import DesktopCase
from fixture import WORK, PROJECT


class Dock(DesktopCase):
    def boxes(self):
        return self.find('.node').evaluate_all("""nodes=>Object.fromEntries(nodes.map(n=>
            [n.dataset.node,[n.offsetLeft,n.offsetTop,n.offsetWidth,n.offsetHeight]]))""")

    def single(self):
        self.demo.people=self.demo.people[2:4]
        self.demo.people[0]['tasks'][0]['links']=[]
        self.start()
        self.author=self.find('[data-node=S003]')
        self.result=self.find('.work')
        expect(self.result).to_have_attribute('data-owners','S003')

    def grab(self,work,dx,dy):
        r=work.bounding_box()
        self.page.mouse.move(r['x']+7,r['y']+8)
        self.page.mouse.down()
        self.page.mouse.move(r['x']+7+dx,r['y']+8+dy,steps=5)

    def drop(self):
        with self.page.expect_response(lambda r:r.url.endswith('/api/rpc') and
                                       r.request.post_data_json.get('op')=='place'):
            self.page.mouse.up()

    def near(self,work,owner,dx=8,dy=20):
        a,r=owner.bounding_box(),work.bounding_box()
        self.grab(work,a['x']-r['x']+dx,a['y']+a['height']-r['y']+dy)

    def test_attach_again_then_pull_away(self):
        self.single()
        work=self.result
        key=work.get_attribute('data-node')
        initial=self.boxes()
        self.grab(work,124,117)
        self.drop()
        expect(self.find('.work-link')).to_have_count(1)
        self.assertTrue(self.demo.layout[key]['fixed'])
        self.grab(work,-110,-96)
        expect(self.find('.dock-preview')).to_be_visible(timeout=1200)
        self.assertTrue(self.demo.layout[key]['fixed'])
        self.drop()
        expect(self.find('.dock-preview')).to_have_count(0)
        expect(work).to_have_attribute('data-owners','S003')
        self.assertFalse(self.demo.layout[key]['fixed'])
        self.assertEqual(initial,self.boxes())
        self.page.reload()
        expect(work).to_have_attribute('data-owners','S003')
        self.assertEqual(initial,self.boxes())
        self.grab(work,90,76)
        expect(self.find('.work-link')).to_have_count(1)
        self.drop()
        expect(self.find('.work[data-owners]')).to_have_count(0)
        loose=self.boxes()
        self.page.reload()
        expect(self.find('.work-link')).to_have_count(1)
        self.assertEqual(loose,self.boxes())

    def test_return_at_second_author_then_drag_off_the_wide_end(self):
        self.demo.people=self.demo.people[:2]
        key='work:'+PROJECT+'/'+WORK
        self.demo.layout={'S001':dict(x=0,y=0,fixed=True),'S002':dict(x=475,y=0,fixed=True),
                          key:dict(x=455,y=418,fixed=True)}
        self.demo.active='vfd-console'
        self.start()
        work=self.find('.work')
        preview=self.find('.dock-preview')
        expect(self.find('.work-link')).to_have_count(2)
        self.near(work,self.find('[data-node=S002]'))
        expect(preview).to_be_visible()
        self.assertEqual(preview.evaluate('e=>e.offsetWidth'),875)
        self.shot('shared-near')
        self.drop()
        expect(work).to_have_attribute('data-owners','S001 S002')
        expect(self.find('.work-link')).to_have_count(0)
        self.page.reload()
        expect(work).to_have_attribute('data-owners','S001 S002')
        self.assertEqual(self.boxes()[key][:3],[0,self.boxes()['S001'][3],875])
        self.shot('shared-attached')
        r=work.bounding_box()
        x=r['x']+r['width']-7
        self.page.mouse.move(x,r['y']+8)
        self.page.mouse.down()
        self.page.mouse.move(x,r['y']+130,steps=6)
        detached=work.bounding_box()
        self.assertLess(abs(detached['x']+detached['width']-x),10)
        self.drop()
        expect(self.find('.work-link')).to_have_count(2)
        self.assertTrue(self.demo.layout[key]['fixed'])
        self.shot('shared-released')
        self.assertEqual(len([v for _,v in self.demo.log if v.get('op')=='place']),2)

    def test_other_agent_no_target_and_cancel_does_not_write(self):
        self.single()
        self.grab(self.result,45,120)
        self.drop()
        expect(self.find('.work-link')).to_have_count(1)
        before=self.boxes()
        self.near(self.result,self.find('[data-node=S004]'))
        expect(self.find('.dock-preview')).to_have_count(0)
        r=self.author.bounding_box()
        self.page.mouse.move(r['x']+15,r['y']+r['height']+28,steps=6)
        expect(self.find('.dock-preview')).to_be_visible()
        self.page.keyboard.press('Escape')
        self.page.mouse.up()
        expect(self.find('.dock-preview')).to_have_count(0)
        self.assertEqual(self.boxes(),before)
        self.assertEqual(len([v for _,v in self.demo.log if v.get('op')=='place']),1)

    def test_return_by_a_corner_over_the_middle_of_the_author(self):
        self.single()
        self.grab(self.result,70,125)
        self.drop()
        expect(self.find('.work-link')).to_have_count(1)
        # The pointer is inside the landing strip. The card edges are
        # almost half a card away because we grabbed its left corner.
        self.near(self.result,self.author,dx=184,dy=11)
        expect(self.find('.dock-preview')).to_be_visible(timeout=900)
        self.drop()
        expect(self.result).to_have_attribute('data-owners','S003')
        self.result.evaluate('node=>Promise.all(node.getAnimations().map(a=>a.finished))')
        self.assertAlmostEqual(self.result.bounding_box()['x'],self.author.bounding_box()['x'],delta=.2)

    def test_a_fixed_obstacle_prevents_the_preview(self):
        self.demo.people=self.demo.people[:3]
        self.demo.layout={'S001':dict(x=0,y=0,fixed=True),'S002':dict(x=475,y=0,fixed=True),
                          'S003':dict(x=475,y=265,fixed=True),
                          'work:'+PROJECT+'/'+WORK:dict(x=0,y=440,fixed=True)}
        self.start()
        work=self.find('.work').filter(has_text='山谷来信')
        self.near(work,self.find('[data-node=S001]'))
        expect(self.find('.dock-preview')).to_have_count(0)
        self.drop()
        self.assertIsNone(work.get_attribute('data-owners'))
        self.assertEqual(self.boxes()['S003'][:2],[475,265])

    def test_reduced_motion_and_zoom_on_a_narrow_screen(self):
        self.page.emulate_media(reduced_motion='reduce')
        self.page.set_viewport_size(dict(width=620,height=740))
        self.demo.people=self.demo.people[2:3]
        self.demo.people[0]['tasks'][0]['links']=[]
        self.start()
        self.find('.zoom-dock button').first.click()
        work=self.find('.work')
        self.grab(work,30,107)
        self.drop()
        expect(self.find('.work-link')).to_have_count(1)
        self.near(work,self.find('[data-node=S003]'))
        expect(self.find('.dock-preview')).to_be_visible()
        self.drop()
        expect(work).to_have_attribute('data-owners','S003')
        self.assertFalse(work.evaluate('w=>w.getAnimations().length'))
        node=self.find('[data-node=S003]').bounding_box()
        self.assertAlmostEqual(work.bounding_box()['y'],node['y']+node['height'],delta=.2)

    def test_small_grab_and_read_only_do_not_repin(self):
        self.single()
        self.grab(self.result,6,4)
        self.page.mouse.up()
        self.demo.readonly=True
        self.page.reload()
        expect(self.result).to_have_attribute('data-owners','S003')
        self.grab(self.result,100,85)
        self.page.mouse.up()
        expect(self.find('.dock-preview')).to_have_count(0)
        expect(self.result).to_have_attribute('data-owners','S003')
        self.assertFalse([v for _,v in self.demo.log if v.get('op')=='place'])

    def test_shared_tray_for_three_and_individual_outputs(self):
        people=self.demo.people=self.demo.people[:3]
        people[2]['tasks'].append(dict(people[0]['tasks'][0],id='T2',links=[]))
        self.demo.layout={p['id']:dict(x=i*475,y=0,fixed=True) for i,p in enumerate(people)}
        self.start()
        main=self.find('.work').filter(has_text='山谷来信')
        expect(main).to_have_attribute('data-owners','S001 S002 S003')
        expect(self.find('.work')).to_have_count(2)
        expect(self.find('.work-link')).to_have_count(0)
        rows=self.boxes()
        self.assertEqual(rows['work:'+PROJECT+'/'+WORK][:3],[0,rows['S001'][3],1350])
        self.assertEqual(rows['S003'][0]+rows['S003'][2],1350)
        main.hover()
        expect(self.find('.related')).to_have_count(3)
        self.shot('dock-three')
        self.work()
        self.click('关闭')
        self.assertEqual(rows,self.boxes())

    def test_drag_owner_keeps_its_work_without_writing_a_second_position(self):
        self.single()
        def drag(node,x,y,dx,dy):
            r=node.bounding_box()
            p=self.page
            p.mouse.move(r['x']+x,r['y']+y)
            p.mouse.down()
            p.mouse.move(r['x']+x+dx,r['y']+y+dy,steps=5)
            if node==self.author:
                owner,work=self.author.bounding_box(),self.result.bounding_box()
                self.assertAlmostEqual(owner['x'],work['x'],delta=.1)
                self.assertAlmostEqual(owner['y']+owner['height'],work['y'],delta=.1)
            with p.expect_response(lambda r:r.url.endswith('/api/rpc') and r.request.post_data_json.get('op')=='place'):
                p.mouse.up()
        drag(self.author,30,85,24,45)
        expect(self.result).to_have_attribute('data-owners','S003')
        self.assertEqual(len([1 for _,v in self.demo.log if v.get('op')=='place']),1)
        attached=self.boxes()
        self.page.reload()
        expect(self.result).to_have_attribute('data-owners','S003')
        self.assertEqual(attached,self.boxes())
        drag(self.result,6,10,90,64)
        expect(self.find('.work[data-owners]')).to_have_count(0)
        expect(self.find('.work-link')).to_have_count(1)
        placed=self.boxes()
        self.page.reload()
        expect(self.find('.work-link')).to_have_count(1)
        self.assertEqual(placed,self.boxes())
        self.assertEqual(len([1 for _,v in self.demo.log if v.get('op')=='place']),2)

    def test_unrelated_middle_seat_never_becomes_an_author(self):
        self.demo.people=self.demo.people[:3]
        self.demo.layout=dict(S001=dict(x=0,y=0,fixed=True),S002=dict(x=950,y=0,fixed=True),
                              S003=dict(x=475,y=0,fixed=True))
        self.start()
        work=self.find('.work').filter(has_text='山谷来信')
        work.hover()
        sources=self.find('.work-link.hot').evaluate_all('els=>els.map(e=>e.dataset.source)')
        self.assertEqual(set(sources),{'S001','S002'})
        self.assertIsNone(work.get_attribute('data-owners'))
        self.assertEqual(work.evaluate('n=>n.offsetWidth'),400)
        expect(self.find('[data-node=S003].related')).to_have_count(0)
        self.shot('dock-nonadjacent')
        self.near(work,self.find('[data-node=S001]'),dy=8)
        expect(self.find('.dock-preview')).to_have_count(0)
        self.page.mouse.up()
        expect(self.find('.work-link[data-source=S002]')).to_have_count(1)

    def test_existing_positions_survive_detour_and_todo_expansion(self):
        self.single()
        before=self.boxes()
        saved=deepcopy(self.demo.layout)
        self.author.get_by_text('展开 TODO',exact=False).click()
        expect(self.author.locator('.detail')).to_be_visible()
        a=self.author.bounding_box()
        self.assertAlmostEqual(self.result.bounding_box()['y'],a['y']+a['height'],delta=.1)
        self.author.get_by_text('收起 TODO',exact=False).click()
        self.click('任务清单')
        self.click('协作画板')
        self.assertEqual(self.boxes(),before)
        for key,pos in saved.items():
            for field in ('x','y','fixed'):
                self.assertEqual(self.demo.layout[key][field],pos[field])
        self.assertFalse([1 for _,v in self.demo.log if v.get('op')=='place'])
