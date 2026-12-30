"""Independent checks for the System board highlight CLI, local file read and canvas signal."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
from vault_fixture import board_assets, canvas_host

CORE = Path(__file__).resolve().parents[2]
BOARD = Path(os.environ.get('BOARD_ROOT',CORE / 'runtime/system-board'))
sys.path.insert(0, str(BOARD))
import layout

SNAP = {
    'people': [
        {'pid': '2101', 'id': 'S901', 'staff': 'S901', 'role': '主笔', 'error': '', 'focus': 'copy', 'presence': 'active',
         'tasks': [
             {'id': 'copy', 'title': '第四章作品标题', 'state': 'doing', 'waiting': '', 'plan': '检查原稿', 'result': '',
              'present': 'Works/topic.md', 'artifact_ref': '', 'work': '2101/Works/topic.md',
              'links': [{'home': 'S902', 'task': 'copy', 'kind': 'assign'}]},
         ]},
        {'pid': '2101', 'id': 'S902', 'staff': 'S992', 'role': '校对', 'error': '', 'focus': 'copy', 'presence': 'active',
         'tasks': [{'id': 'copy', 'title': '校对目录', 'state': 'doing', 'waiting': '', 'plan': '检查标点', 'result': '',
                    'present': '', 'artifact_ref': '', 'work': '', 'links': []}]},
    ],
    'errors': {},
    'roots': {'2101': str(Path('.'))},
    'layout': {
        'S901': {'x': 100, 'y': 60},
        'S902': {'x': 600, 'y': 60},
        'work:2101/Works/topic.md': {'x': 100, 'y': 390},
    },
    'highlight': {'nodes': ['S901', 'work:2101/Works/topic.md'], 'note': '先看作品，再核对成员。'},
}


class HighlightTests(unittest.TestCase):
    def test_layout_cli_and_independent_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            script = folder / 'layout.py'
            shutil.copy2(BOARD / 'layout.py', script)
            install = folder/'installation.json'
            install.write_text(json.dumps({'data_root':str(folder/'data')}),encoding='utf8')
            state = folder/'data/runtime/system-board'
            env = {**os.environ, 'PYTHONIOENCODING': 'utf-8','PAOS_INSTALLATION_FILE':str(install)}
            run = lambda *args: subprocess.run(
                [sys.executable, '-B', str(script), *args],
                capture_output=True, text=True, encoding='utf8', env=env)

            result = run('highlight', 'S901', 'work:2101/Works/topic.md', 'S901', '--note', '先看这页\n再核对')
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = {'nodes': ['S901', 'work:2101/Works/topic.md'], 'note': '先看这页\n再核对'}
            self.assertEqual(json.loads((state / 'highlight.json').read_text('utf8')), expected)
            self.assertEqual(json.loads(result.stdout), expected)
            self.assertFalse((state / 'layout.json').exists())
            self.assertFalse((folder / 'highlight.json').exists())

            result = run('highlight', '--clear')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads((state / 'highlight.json').read_text('utf8')), {'nodes': [], 'note': ''})
            old='{"S901":{"x":17,"y":42}}'
            (folder/'layout.json').write_text(old,encoding='utf8')
            (folder/'highlight.json').write_text('{"nodes":["S901"]}',encoding='utf8')
            self.assertEqual(json.loads(run('layout').stdout)['S901']['x'],17)
            self.assertEqual(run('place','S901','--x','81','--y','91').returncode,0)
            self.assertEqual(json.loads(run('layout').stdout)['S901']['x'],81)
            self.assertEqual((folder/'layout.json').read_text('utf8'),old)
            self.assertEqual(json.loads((state/'highlight.json').read_text('utf8'))['nodes'],[])
            self.assertFalse((folder/'layout.lock').exists())

            for args in [['highlight'], ['highlight', '--clear', 'S901'], ['highlight', '--clear', '--note', 'x']]:
                bad = run(*args)
                self.assertNotEqual(bad.returncode, 0, args)

            custom = folder / 'other' / 'highlight.json'
            custom.parent.mkdir()
            self.assertEqual(layout.highlight(['S902'], '单看', path=custom),
                             {'nodes': ['S902'], 'note': '单看'})
            self.assertEqual(layout.highlight(clear=True, path=custom), {'nodes': [], 'note': ''})
            with self.assertRaises(ValueError):
                layout.highlight([], path=custom, clear=True, note='x')

    def test_canvas_highlight_and_dismissal(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = Path(tmp) / 'highlight.html'
            host.write_text('<!doctype html><body style="margin:0"><div id="root" style="height:100vh"></div></body>', encoding='utf8')
            files = board_assets(BOARD)
            # Parse the packaged desktop entry before mounting the test canvas.
            main_script = files['desktop/boot.js']
            layout_state = {k: dict(v) for k, v in SNAP['layout'].items()}
            ops = []

            def ask(op, value=None):
                ops.append(op)
                if op == 'measure':
                    for item in value:
                        row = layout_state.setdefault(item['id'], {})
                        row.update(item)
                    return layout_state
                if op == 'place':
                    row = layout_state.setdefault(value['id'], {})
                    row.update(x=value['x'], y=value['y'])
                    return layout_state
                if op == 'preview':
                    return {'pid': value['pid'], 'name': value['ref'].split('/').pop(),
                            'url': 'https://example.test/' + value['ref'], 'kind': 'txt',
                            'text': '作品正文', 'anchor': ''}
                return {}

            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                try:
                    context = browser.new_context(offline=True, viewport={'width': 1440, 'height': 900})
                    context.grant_permissions(['clipboard-read', 'clipboard-write'])
                    page = context.new_page()
                    errors = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    page.goto(host.as_uri())
                    parsed = page.evaluate("src=>{try{new Function('require','module','exports',src);return true}catch(e){return e.message}}", main_script)
                    self.assertIs(parsed, True, parsed)
                    page.expose_function('ask', ask)
                    canvas_host(page,files)
                    page.evaluate("""async snap=>{
                       const shadow=document.querySelector('#root').attachShadow({mode:'open'})
                       window.shadow=shadow;window.cleared=0
                       const cat=()=>'<svg viewBox="0 0 48 48" aria-hidden="true"><rect width="48" height="48" fill="#ddd"/></svg>'
                       window.board=await mountForTest(shadow,{ask:window.ask,drafts:localStorage,
                         methods:()=>({methods:async()=>[]}),refresh:()=>{},
                         highlightClear:()=>{window.cleared++}},{cat})
                       board.update(snap)
                    }""", SNAP)
                    page.wait_for_timeout(350)

                    def signal_state():
                        return page.evaluate("""()=>{
                          const n=shadow.querySelector('.highlight-note')
                          return {
                            nodes:[...shadow.querySelectorAll('.node.highlighted')].map(e=>e.dataset.node).sort(),
                            note:n.textContent, hidden:n.hidden, display:getComputedStyle(n).display,
                            pointer:n?getComputedStyle(n).pointerEvents:null,
                            outline:getComputedStyle(shadow.querySelector('[data-node="S901"]')).outlineStyle,
                            plain:getComputedStyle(shadow.querySelector('[data-node="S902"]')).outlineStyle,
                            cleared:window.cleared, selected:[...shadow.querySelectorAll('.node.selected')].map(e=>e.dataset.node).sort()
                          }
                        }""")

                    # First open uses highlight included in the snapshot, before any directory event.
                    s = signal_state()
                    self.assertEqual(s['nodes'], ['S901', 'work:2101/Works/topic.md'])
                    self.assertEqual(s['note'], SNAP['highlight']['note'])
                    self.assertFalse(s['hidden'])
                    self.assertEqual(s['pointer'], 'none')
                    self.assertNotEqual(s['outline'], 'none')
                    self.assertEqual(s['plain'], 'none')

                    # Directory-style live update reaches only the canvas highlight state.
                    page.evaluate("board.highlight({nodes:['S992'],note:'只看这一步'})")
                    s = signal_state()
                    self.assertEqual(s['nodes'], ['S902'])
                    self.assertEqual(s['note'], '只看这一步')
                    page.evaluate("board.highlight({nodes:[],note:''})")
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertEqual(s['cleared'], 0)

                    def restore():
                        page.evaluate("board.highlight({nodes:['S901','S902'],note:'按建议顺序阅读'})")
                        page.wait_for_timeout(20)

                    # Ctrl multi-select still works; a plain tap on the card exits the highlight.
                    restore()
                    page.locator('[data-node="S901"] .art').click()
                    page.wait_for_timeout(40)
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertEqual(s['cleared'], 1)
                    page.keyboard.down('Control')
                    page.locator('[data-node="S902"] .art').click()
                    page.keyboard.up('Control')
                    page.wait_for_timeout(40)
                    self.assertEqual(signal_state()['selected'], ['S901', 'S902'])
                    self.assertEqual(signal_state()['cleared'], 1)

                    # Dragging a card or panning free space preserves the highlight.
                    restore()
                    before = page.evaluate("()=>[shadow.querySelector('[data-node=\"S901\"]').style.left,shadow.querySelector('[data-node=\"S901\"]').style.top]")
                    box = page.locator('[data-node="S901"] .art').bounding_box()
                    page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
                    page.mouse.down()
                    page.mouse.move(box['x'] + box['width'] / 2 + 24, box['y'] + box['height'] / 2 + 14, steps=5)
                    page.mouse.up()
                    page.wait_for_timeout(150)
                    after = page.evaluate("()=>[shadow.querySelector('[data-node=\"S901\"]').style.left,shadow.querySelector('[data-node=\"S901\"]').style.top]")
                    self.assertNotEqual(after, before)
                    self.assertEqual(signal_state()['nodes'], ['S901', 'S902'])
                    restore()
                    transform = page.locator('.scene').evaluate('e=>e.style.transform')
                    blank = page.evaluate("""()=>{
                      const stage=shadow.querySelector('.stage'),r=stage.getBoundingClientRect()
                      for(let y=r.top+20;y<r.bottom-20;y+=20)for(let x=r.left+20;x<r.right-20;x+=20){
                        const e=shadow.elementFromPoint(x,y)
                        if(e&&!e.closest('[data-node]')&&!e.closest('.panel')&&!e.closest('header')&&!e.closest('footer'))return {x,y}
                      }
                    }""")
                    page.mouse.move(blank['x'], blank['y'])
                    page.mouse.down()
                    page.mouse.move(blank['x'] + 22, blank['y'] + 12, steps=5)
                    page.mouse.up()
                    page.wait_for_timeout(80)
                    self.assertNotEqual(page.locator('.scene').evaluate('e=>e.style.transform'), transform)
                    self.assertEqual(signal_state()['nodes'], ['S901', 'S902'])

                    # Selecting/copying text still works and does not dismiss on the selection drag.
                    restore()
                    page.evaluate('getSelection().removeAllRanges()')
                    rect = page.locator('[data-node="S901"] h2').evaluate("""e=>{
                      const r=document.createRange();r.selectNodeContents(e);return [...r.getClientRects()].map(x=>({x:x.x,y:x.y,w:x.width,h:x.height})).filter(x=>x.w>12)[0]
                    }""")
                    x1, y = rect['x'] + 2, rect['y'] + rect['h'] / 2
                    page.mouse.move(x1, y)
                    page.mouse.down()
                    page.mouse.move(rect['x'] + rect['w'] - 2, y, steps=6)
                    page.mouse.up()
                    page.keyboard.press('Control+C')
                    page.wait_for_timeout(60)
                    self.assertIn('第四章作品标题', page.evaluate('getSelection().toString()'))
                    self.assertEqual(signal_state()['nodes'], ['S901', 'S902'])

                    # A work preview still opens by clicking the file name, and its click dismisses.
                    restore()
                    page.locator('[data-node="work:2101/Works/topic.md"] > button').click()
                    page.locator('.panel').wait_for(state='visible')
                    self.assertIn('作品正文', page.locator('.panel').inner_text())
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertGreaterEqual(s['cleared'], 2)
                    page.get_by_text('关闭', exact=True).click()

                    # A plain click on free canvas dismisses too; it still closes an open panel.
                    restore()
                    page.mouse.click(blank['x'], blank['y'])
                    page.wait_for_timeout(50)
                    s = signal_state()
                    self.assertEqual(s['nodes'], [])
                    self.assertTrue(s['hidden'])
                    self.assertGreaterEqual(s['cleared'], 3)
                    self.assertEqual([op for op in ops if op not in ('measure', 'place', 'preview')], [])
                    self.assertFalse(errors, errors)
                    context.close()
                finally:
                    browser.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
