"""Offline coverage for one approved note, from detail to local frames."""
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import test_intake_and_rsi as intake

API = intake.INTAKE
KEY = 'xiaohongshu:sample01'
URL = 'https://v.xhscdn.com/test.mp4?signature=private'


class Reply(BytesIO):
    status = 200
    headers = {}


@unittest.skipUnless(sys.platform == 'win32', 'Windows desktop')
class Repair(unittest.TestCase):
    def setUp(self):
        app = intake.PluginTests()
        self.addCleanup(app.doCleanups)
        app.setUp()
        self.api = app.api
        self.backend, self.ctx = app.server.plugins.loaded['paoe-intake']
        self.video = self.backend.xhs_video
        saved = self.api(API+'add', dict(input='https://www.xiaohongshu.com/explore/sample01',
                                         note='原手写稿', title='视频'))
        self.folder = Path(saved['asset_dir'])
        self.file = self.folder/'asset.json'
        self.day = Path(saved['exm_file'])
        self.cover = self.folder/'derived/cover.jpg'
        self.cover.write_bytes(b'\xff\xd8\xffposter')
        item = json.loads(self.file.read_text('utf8'))
        item.update(cover_file='derived/cover.jpg', author='原作者', body_status='ready',
                    capture_status='complete')
        for field in ('note_type','video_status','video_file'):
            item.pop(field, None)
        self.file.write_text(json.dumps(item),encoding='utf8')
        self.originals = {f:f.read_bytes() for f in (self.day,self.folder/'note.md',self.cover)}
        self.detail = dict(note_type='video',video_url=URL,author='原作者')
        self.window = self.enterContext(patch.object(self.backend.sync,'resume_profile'))
        self.enterContext(patch.object(self.backend.sync,'pause'))
        self.reader = self.enterContext(patch.object(self.backend.sync,'_collection',return_value=self.detail))
        self.remote = self.enterContext(patch.object(self.video,'build_opener')).return_value.open

    def repair(self, status):
        receipt = self.api(API+'refresh-video',dict(asset_ids=[KEY,KEY]))
        self.assertEqual(len(receipt['video_results']),1)
        self.assertEqual(receipt['video_results'][0]['video_status'],status)
        self.assertNotIn('private',str(receipt))
        self.assertNotIn('private',self.file.read_text('utf8'))
        self.assertEqual(self.originals,{f:f.read_bytes() for f in self.originals})
        return receipt

    def test_status_and_no_replay(self):
        self.assertEqual(self.api(API+'state')['items'][0]['capture_status'],'partial')
        for code,expected in [(403,'forbidden'),(410,'expired'),(404,'unavailable')]:
            self.remote.side_effect=HTTPError(URL,code,'private',{},None)
            self.assertEqual(self.repair(expected)['pending_ids'],[KEY])
        self.remote.side_effect=None
        self.remote.return_value=Reply(self.cover.read_bytes())
        self.repair('unavailable')
        self.assertFalse((self.folder/self.video.FILE).exists())
        self.assertEqual(self.api(API+'state')['items'][0]['capture_status'],'partial')
        self.detail.clear()
        self.detail.update(note_type='normal')
        self.assertFalse(self.repair('no_video')['pending_ids'])
        self.assertEqual(self.remote.call_count,4)

    def test_scope_and_wrong_author(self):
        self.api(API+'refresh-video',dict(asset_ids=[KEY,'bilibili:BV0000000001']),status=400)
        self.window.assert_not_called()
        self.detail['author']='另一人'
        self.repair('unavailable')
        self.detail.update(author='原作者',video_url='https://notxhscdn.com/path.mp4')
        self.repair('unavailable')
        self.remote.assert_not_called()

    @unittest.skipUnless(shutil.which('ffmpeg'),'local video decoder')
    def test_frames_and_idempotence(self):
        movie=self.folder/'sample.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=blue:s=64x48:r=10',
                        '-t','0.5','-c:v','mpeg4',movie],check=True)
        content=movie.read_bytes()
        self.remote.return_value=Reply(content[:32])
        self.repair('unavailable')
        self.remote.return_value=Reply(content)
        result=self.repair('ready')
        self.assertEqual(result['refreshed_ids'],[KEY])
        self.assertEqual((self.folder/self.video.FILE).read_bytes(),content)
        self.assertEqual(self.api(API+'state')['items'][0]['capture_status'],'complete')
        before=self.file.read_bytes()
        # A local sync client can keep a second name for the same file.
        (self.folder/'sync-copy').hardlink_to(self.folder/self.video.FILE)
        self.reader.reset_mock()
        self.window.reset_mock()
        self.assertEqual(self.repair('ready')['refreshed_ids'],[])
        self.assertEqual(before,self.file.read_bytes())
        self.window.assert_not_called()
        self.reader.assert_not_called()

    @unittest.skipUnless(shutil.which('ffmpeg'),'local video decoder')
    def test_register_local_mp4_with_old_cover_only_record(self):
        movie=self.folder/self.video.FILE
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=green:s=64x48:r=10',
                        '-t','0.5','-c:v','mpeg4',movie],check=True)
        before=(movie.stat().st_mtime_ns,movie.read_bytes())
        self.assertEqual(self.repair('ready')['refreshed_ids'],[KEY])
        self.assertEqual(self.repair('ready')['skipped'],1)
        self.assertEqual(before,(movie.stat().st_mtime_ns,movie.read_bytes()))
        item=json.loads(self.file.read_text('utf8'))
        self.assertEqual([d['path'] for d in item['derived'] if d['kind']=='video'],[self.video.FILE])
        self.window.assert_not_called()
        self.reader.assert_not_called()
        self.remote.assert_not_called()

    def test_keep_unverified_local_file_without_opening_the_browser(self):
        movie=self.folder/self.video.FILE
        movie.write_bytes(b'preserve')
        before=self.file.read_bytes()
        self.assertEqual(self.repair('unavailable')['pending_ids'],[KEY])
        self.assertEqual(before,self.file.read_bytes())
        self.assertEqual(movie.read_bytes(),b'preserve')
        self.window.assert_not_called()
        self.remote.assert_not_called()

    def test_cover_only_new_video(self):
        key='xiaohongshu:sample02'
        self.reader.side_effect=[dict(rows=[dict(id='sample02',title='有封面')]),
                                 dict(desc='正文',note_type='video',images=[])]
        self.api(API+'sync',dict(platform='xiaohongshu',limit=1))
        r=self.api(API+'hydrate',dict(asset_ids=[key]))
        self.assertEqual(r['items'][0]['body_status'],'ready')
        self.assertEqual(r['items'][0]['capture_status'],'partial')
        self.assertEqual(r['items'][0]['video_status'],'unavailable')

    def test_unavailable_not_same_as_no_video(self):
        self.detail.clear()
        self.detail['unavailable']='未找到收藏'
        self.assertEqual(self.repair('unavailable')['pending_ids'],[KEY])
        self.assertEqual(json.loads(self.file.read_text('utf8'))['capture_status'],'partial')
        self.remote.assert_not_called()

    def test_partial_response_rejected_even_if_first_frames_decode(self):
        self.remote.return_value=Reply(b'part')
        self.remote.return_value.status=206
        self.remote.return_value.headers={'Content-Length':'4','Content-Range':'bytes 0-3/12000'}
        with patch.object(self.video,'playable',return_value=True) as decoder:
            self.repair('unavailable')
            decoder.assert_not_called()
        self.assertFalse((self.folder/self.video.FILE).exists())

    def test_literal_cli_and_login_failure(self):
        from importlib import import_module
        from io import StringIO
        with patch.object(sys, 'path', [str(intake.ROOT), *sys.path]):
            module = import_module('paoe-intake.cli')
        self.reader.side_effect = self.backend.sync.NeedsLogin('请完成登录')
        argv = ['cli.py','--installation-file',str(self.ctx.installation),'refresh-video','--asset-id',KEY]
        with patch.object(sys,'argv',argv), patch('sys.stdout',new_callable=StringIO) as log:
            self.assertEqual(module.main(),2)
        data=json.loads(log.getvalue())
        self.assertTrue(data['needs_login'])
        self.assertEqual(data['pending_ids'],[KEY])
        self.assertEqual(data['video_results'][0]['video_status'],'unavailable')
        self.remote.assert_not_called()


class Page(unittest.TestCase):
    @unittest.skipUnless(intake.find_spec('playwright'),'offline browser')
    def test_select_only_matching_player_after_click(self):
        from playwright.sync_api import sync_playwright
        from importlib import import_module
        with patch.object(sys,'path',[str(intake.ROOT),*sys.path]):
            sync=import_module('paoe-intake.sync')
        html="""<button>编辑资料</button><button role=tab aria-selected=true>收藏</button>
        <section class="note-item"><a class="cover" href="/explore/sample01">卡片</a>
        <div class="author-name">作者</div></section>
        <script>
        document.querySelector('a').onclick=e=>{
          e.preventDefault();
          history.pushState({},'',e.target.href);
          const panel=document.createElement('div');
          panel.id='noteContainer';
          panel.innerHTML='<div id="detail-desc">正文</div><div class="author-name">作者</div>'+
              '<video></video><button aria-label="关闭">关</button>';
          Object.defineProperty(panel.querySelector('video'),'readyState',{value:4});
          panel.querySelector('button').onclick=()=>{panel.remove();history.replaceState({},'','/user/profile/me')};
          document.body.append(panel);
        };
        </script>"""
        code=sync._GUARD+"const step='start';"+sync._XHS_NOTE % '"sample01"'
        # The clock is local to this synthetic page. No platform request.
        with sync_playwright() as pw:
            browser=pw.chromium.launch()
            try:
                page=browser.new_page()
                page.route('**/*',lambda r:r.fulfill(content_type='text/html; charset=utf-8',body=html))
                page.goto('https://www.xiaohongshu.com/user/profile/me')
                page.evaluate("""() => {
                  performance.getEntriesByType=()=>window.entries;
                  window.entry=(name,initiatorType='video')=>({name,startTime:performance.now(),responseStatus:206,initiatorType});
                  const timer=window.setTimeout;window.setTimeout=(fn,ms)=>timer(fn,Math.min(ms,40));
                }""")
                def get(setup):
                    page.evaluate("()=>{"+setup+"}")
                    return page.evaluate('async()=>{'+code+'}')
                first=get("""window.entries=[entry('https://v.xhscdn.com/old.mp4')];
                    setTimeout(()=>entries.push(entry('https://v.xhscdn.com/a.mp4')),15)""")
                self.assertEqual(first['video_url'],'https://v.xhscdn.com/a.mp4')
                for sources in ["[entry('https://v.xhscdn.com/b.mp4','link')]",
                                "[entry('https://v.xhscdn.com/a.mp4'),entry('https://v.xhscdn.com/b.mp4')]"]:
                    result=get("window.entries=[];setTimeout(()=>window.entries="+sources+",15)")
                    self.assertEqual(result['note_type'],'video')
                    self.assertFalse(result.get('video_url'))
                checked=get("""window.__INITIAL_STATE__={note:{noteDetailMap:{sample01:{note:{
                      noteId:'sample01',type:'video', video:{media:{stream:{h264:[{masterUrl:'https://v.xhscdn.com/direct.mp4'}]}}}
                    }}}}}""")
                self.assertEqual(checked['video_url'],'https://v.xhscdn.com/direct.mp4')
                wrong=get("window.__INITIAL_STATE__.note.noteDetailMap.sample01.note.noteId='other02'")
                self.assertFalse(wrong.get('video_url'))
            finally:
                browser.close()
