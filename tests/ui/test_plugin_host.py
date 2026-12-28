"""The same shell must be usable without any optional package."""
from playwright.sync_api import expect
from test_desktop import DesktopCase


class HostTests(DesktopCase):
    def install(self,key,name,module,slots):
        self.demo.plugins[key]=dict(id=key,name=name,version='1',description=name,frontend='index.js',
                                    styles=['style.css'],slots=slots,enabled=True)
        self.demo.plugin_files[f'plugins/{key}/index.js']=module.encode()
        self.demo.plugin_files[f'plugins/{key}/style.css']=b'button {font-size:17px}'

    def test_switches_and_unload(self):
        self.install('desk','样例',"""export default ({registerRailView,registerCornerWidget,registerSettingsSection})=>{
          registerRailView({title:'测试入口',icon:'archive',render(el,host){
            el.append(host.button('样例原件',()=>host.openDoc({title:'试读',text:'## 标题'})))
          }})
          registerCornerWidget({title:'角落',render(el,host){
            el.textContent='就绪'
            host.onEvent('update',e=>el.textContent=e.body)
          }})
          registerSettingsSection({title:'设置',render(el){el.textContent='可选设置'}})
        }""",['rail','corner','settings'])
        self.install('broken','出错示例',"""export default ()=>{throw Error('未能安装测试插件')}""",['rail'])
        self.start()
        corner=self.find('.plugin-corner')
        expect(corner).to_have_text('就绪')
        self.demo.notify('plugin:desk:update',{'body':'收到'})
        expect(corner).to_have_text('收到')
        self.click('测试入口')
        expect(self.find('.plugin-rail button')).to_have_css('font-size','17px')
        self.click('样例原件')
        expect(self.find('.md-preview')).to_contain_text('标题')
        self.click('关闭')
        self.click('工作区设置')
        expect(self.find('.plugin-fault')).to_have_text('未能安装测试插件')
        expect(self.find('.plugin-settings')).to_have_text('可选设置')
        self.page.get_by_role('switch',name='关闭样例').click()
        for key in ['.plugin-corner','.plugin-settings','[aria-label="测试入口"]']:
            expect(self.find(key)).to_have_count(0)
        self.page.get_by_role('switch',name='启用样例').click()
        expect(corner).to_have_text('就绪')
        self.click('协作画板')
        expect(self.find('.work')).to_have_count(3)
        self.click('任务清单')
        expect(self.find('.task-row').first).to_be_visible()
        self.page.keyboard.press('Control+k')
        self.find('dialog.jump input').fill('测试入口')
        self.page.keyboard.press('Enter')
        expect(self.find('.plugin-rail button')).to_be_visible()
