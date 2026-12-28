"""Rendered checks for board identities, focus and local drag behaviour."""
from copy import deepcopy
from playwright.sync_api import expect
from board_scene import fill
from test_desktop import DesktopCase


class BoardLinks(DesktopCase):
    def test_all_identities_keep_their_picture(self):
        demo=self.demo
        base=demo.people[0]
        demo.people=[]
        for index in range(1,101):
            staff=f'S{index:03d}'
            demo.people.append(dict(base,staff=staff,id=staff,tasks=[]))
        for staff in ('rooter-001','S901','studio'):
            demo.people.append(dict(base,staff=staff,id=staff,tasks=[]))
        demo.readonly=True
        self.start()
        pics=self.find('.art .portrait')
        expect(pics).to_have_count(103)
        for skin in ('swiss-light','film-negative','vfd-console'):
            self.find('.appearance select').select_option(skin)
            expect(self.find('#app')).to_have_attribute('data-skin',skin)
            actual=pics.evaluate_all('''all=>all.map(x=>[
                x.closest('.art').dataset.staff,x.getAttribute('viewBox'),x.innerHTML])''')
            self.assertEqual([x[0] for x in actual[:100]],[f'S{i:03d}' for i in range(1,101)])
            self.assertTrue(all(x[1]=='0 0 40 48' for x in actual))
            self.assertEqual(len({x[2] for x in actual}),102)
            self.assertEqual(actual[100][-1],actual[34][-1])
            if skin=='swiss-light':
                original=actual
            else:
                self.assertEqual(actual,original)

    def test_many_links_share_only_the_right_branches(self):
        fill(self.demo)
        self.demo.readonly=True
        saved=deepcopy(self.demo.layout)
        self.start()
        stage=self.find('.stage').bounding_box()
        first=self.find('.node').first.bounding_box()
        self.assertLess(first['y']-stage['y'],50)
        self.assertLess(first['x']-stage['x'],50)
        self.page.keyboard.press('f')
        expect(self.find('.node')).to_have_count(78)
        expect(self.find('.work[data-owners]')).to_have_count(53)
        expect(self.find('.work:not([data-owners])')).to_contain_text('拍摄计划.md')
        self.assertTrue(self.find('.stage').evaluate("""stage=>{
            const area=stage.getBoundingClientRect()
            return [...stage.querySelectorAll('.node')].every(n=>{
              const b=n.getBoundingClientRect()
              return b.left>=area.left && b.top>=area.top && b.right<=area.right && b.bottom<=area.bottom
            })
        }"""))
        self.assertTrue(self.find('.wires').evaluate("""svg=>{
          const cards=[...svg.parentElement.querySelectorAll('.node')].map(n=>
            [n.offsetLeft,n.offsetTop,n.offsetLeft+n.offsetWidth,n.offsetTop+n.offsetHeight])
          for(const path of svg.querySelectorAll('path')){
            const length=path.getTotalLength()
            for(let k=1;k<length;k+=2){
              const {x,y}=path.getPointAtLength(k)
              if(cards.some(([l,t,r,b])=>x>l+.1&&x<r-.1&&y>t+.1&&y<b-.1))return false
            }
          }
          return true
        }"""))
        hot=self.find('.wires g.hot')
        wire=self.find('.wires')
        button=self.find('.wire-mode')
        person=self.find('[data-node=S080]')
        self.page.mouse.move(8,18)
        expect(button).to_have_text('连线：聚焦')
        expect(wire.locator('.agent-link').first).to_have_css('opacity','0.3')
        expect(wire.locator('.work-link').first).to_have_css('opacity','0.18')
        person.locator('.art').hover()
        expect(hot).to_have_count(7)
        expect(self.find('.work.related[data-owners=S080]')).to_have_count(3)
        expect(hot.first).to_have_css('opacity','1')
        expect(wire.locator('g:not(.hot)').first).to_have_css('opacity','0.06')
        expect(hot.locator('circle').first).to_have_css('display','inline')
        shared=self.find('.work').filter(has_text='拍摄计划.md')
        shared.hover()
        self.assertEqual(set(hot.evaluate_all('els=>els.map(e=>e.dataset.source)')),{'S001','S009','S046'})
        expect(hot.locator('.agent-wire')).to_have_count(0)
        mid=self.find('.work').filter(has_text='接待分工.md')
        mid.click(position={'x':6,'y':12})
        self.page.mouse.move(8,18)
        expect(hot).to_have_count(0)
        expect(self.find('[data-node=S080].seated.related')).to_have_count(1)
        expect(mid).to_have_attribute('data-owners','S080')
        button.click()
        expect(button).to_have_text('连线：全部')
        expect(wire.locator('g:not(.hot)').first).to_have_css('opacity','1')
        button.click()
        expect(button).to_have_text('连线：隐藏细线')
        expect(wire.locator('.work-link').first).to_have_css('display','none')
        expect(wire.locator('.agent-link').first).not_to_have_css('display','none')
        button.click()
        self.find('.stage').click(position={'x':2,'y':2})
        expect(hot).to_have_count(0)
        self.assertEqual(saved,self.demo.layout)
        self.assertFalse([v for _,v in self.demo.log if v.get('op') in ('measure','place')])
        for width in [1440,1024,880,650,390,340,320]:
            self.page.set_viewport_size({'width':width,'height':800})
            for _ in range(3):
                button.click()
                self.assertTrue(self.find('footer').evaluate('f=>f.scrollWidth<=f.clientWidth'),width)

    def test_pointer_and_keyboard_keep_the_same_endpoints(self):
        self.start()
        source=self.find('[data-node=S001]')
        path=self.find('.wires .agent-link[data-source=S001] path')
        source.locator('.art').click()
        self.page.mouse.move(8,18)
        self.assertTrue(path.evaluate("p=>p.parentNode.classList.contains('hot')"))
        self.find('.stage').click(position={'x':3,'y':3})
        expect(self.find('.wires .hot')).to_have_count(0)
        self.page.keyboard.press('Tab')
        source.locator('.ops button').first.focus()
        expect(self.find('.wires .hot.agent-link')).to_have_count(1)
        before=path.get_attribute('d')
        source.locator('.art').hover()
        self.page.mouse.down()
        self.page.mouse.move(552,369,steps=4)
        self.assertNotEqual(before,path.get_attribute('d'))
        with self.page.expect_response(lambda r:r.url.endswith('/api/rpc') and r.request.post_data_json.get('op')=='place'):
            self.page.mouse.up()
        self.assertTrue(source.evaluate('e=>e.getRootNode().getSelection().isCollapsed'))
        self.assertEqual(1,sum(v.get('op')=='place' for _,v in self.demo.log))

    def test_chat_identity_keeps_its_own_column(self):
        self.demo.messages.extend([
            dict(id='b',sender_id='S002',seq=2,body='石桥的晨雾还没散。'),
            dict(id='c',sender_id='human',seq=3,body='好，先去北坡。'),
        ])
        self.start()
        self.click('CAT 圆桌')
        self.find('.room-list button').first.click()
        faces=self.find('.thread-log .message-face')
        expect(faces).to_have_count(3)
        for skin in ['swiss-light','film-negative','vfd-console','pixel-studio',
                     'warm-paper','slate-dark','glass-aurora','terminal-amber']:
            self.find('.appearance select').select_option(skin)
            expect(self.find('#app')).to_have_attribute('data-skin',skin)
            expect(faces.locator('.bongo')).to_have_count(0)
            for width in (1440,720,390):
                self.page.set_viewport_size(dict(width=width,height=900))
                gaps=faces.evaluate_all("""async faces=>Promise.all(faces.map(async face=>{
                  const pic=face.querySelector('.portrait')
                  if(pic&&pic.getAttribute('viewBox')!=='0 0 16 16')throw Error('wrong CAT grid')
                  const text=face.nextElementSibling.getBoundingClientRect()
                  const slot=face.getBoundingClientRect()
                  const mark=face.firstElementChild.getBoundingClientRect()
                  return [slot.width,slot.height,Math.ceil(mark.width),text.left-Math.max(slot.right,mark.right)]
                }))""")
                for w,h,image,gap in gaps:
                    self.assertEqual((w,h),(42,42))
                    self.assertLessEqual(image,w)
                    self.assertGreaterEqual(gap,12)
                if (width==1440 and skin in ('swiss-light','film-negative')) or skin=='vfd-console':
                    self.shot('cat-'+skin+'-'+str(width))
            self.page.set_viewport_size(dict(width=1440,height=900))
        self.click('协作画板')
        self.assertEqual(self.find('.node .art').first.evaluate('e=>[e.offsetWidth,e.offsetHeight]'),[88,104])

    def test_pixel_paws_are_local_and_independent(self):
        self.start()
        cat=self.find('[data-node=S001] .bongo')
        keys=self.page.keyboard
        left=cat.locator('.bongo-left')
        right=cat.locator('.bongo-right')
        for image in (left,right):
            expect(image).to_be_hidden()
        rect=cat.bounding_box()
        cat.focus()
        keys.down('s')
        expect(left).to_be_visible()
        expect(right).to_be_hidden()
        expect(left).to_have_attribute('data-key','left-keys/KeyS')
        keys.down('ArrowLeft')
        keys.down('ArrowUp')
        keys.down('ArrowUp')
        expect(right).to_have_attribute('data-key','right-keys/UpArrow')
        expect(right).to_be_visible()
        self.assertEqual(cat.bounding_box(),rect)
        self.assertTrue(cat.evaluate('''c=>[...c.querySelectorAll('.paw')].every(p=>
            new DOMMatrix(getComputedStyle(p).transform).f===3)'''))
        self.shot('bongo-both')
        keys.up('ArrowUp')
        expect(right).to_have_attribute('data-key','right-keys/LeftArrow')
        keys.up('s')
        expect(left).to_be_hidden()
        expect(right).to_be_visible()
        self.find('.wire-mode').focus()
        expect(right).to_be_hidden()
        keys.up('ArrowLeft')
        keys.down('s')
        expect(left).to_be_hidden()
        keys.up('s')
        x,y=rect['x'],rect['y']+rect['height']/2
        self.page.mouse.move(x+rect['width']*.75,y)
        self.page.mouse.down()
        expect(left).to_have_attribute('data-key','left-keys/KeyF')
        expect(left).to_be_visible()
        self.page.mouse.up()
        expect(left).to_be_hidden()
        self.assertFalse(any(v.get('op')=='place' for _,v in self.demo.log))
        expect(cat.locator('.paw')).to_have_count(2)
