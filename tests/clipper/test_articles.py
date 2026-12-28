"""Exercise the shipped expression against offline DOM fixtures in Chromium.

No live account, remote request, private page state or browser permissions are
needed. A separate check_extension.py covers active-tab injection and delivery.
"""
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright

EXTENSION = Path(__file__).resolve().parents[2] / 'Core/extension/paoe-clipper'
EXTRACT = (EXTENSION / 'content/extract.js').read_text('utf8')
TEXT = '先看远景，听到脚步再切到近处。'
XHS = 'https://www.xiaohongshu.com/explore/0123456789abcdef12345678?xsec_token=fixture-only'
BILI = 'https://www.bilibili.com/video/BV1234567890?p=2&t=3'
NOTE = f"""<title>其他笔记</title><p>相邻推荐</p>
    <div class="author-wrapper"><a class="username">其他人</a></div>
    <div class="swiper-slide"><img data-src="https://sns-webpic.xhscdn.com/outside"></div>
    <article id="noteContainer">
      <div class="author-wrapper"><a class="username">街头录音室</a>
        <img data-src="https://sns-webpic.xhscdn.com/avatar"></div>
      <h1 id="detail-title">转场的那一秒，先让声音走在前面</h1>
      <div id="detail-desc">{TEXT}<br>下一段留给路口的车。<br>
          <a id="hash-tag">#现场声音</a> <a id="hash-tag">#剪辑</a> <a class="tag">#剪辑</a></div>
      <div class="media-container">
        <img data-src="https://sns-webpic.xhscdn.com/scene-a">
        <img data-src="https://sns-webpic.xhscdn.com/scene-a">
        <img src="data:,lazy" data-src="//sns-webpic.xhscdn.com/scene-b">
        <img data-src="https://xhscdn.com.example.org/not-a-photo">
        <img data-src="https://example.org/not-a-photo">
        <img data-src="https://127.0.0.1/private">
        <img data-src="http://image.xhscdn.com/insecure">
      </div>
    </article>
    <section class="comments">不属于正文</section>"""
VIDEO = f"""<title>视频站</title>
    <h1 class="video-title">城市的清晨，从第一班车开始</h1>
    <a class="up-name">声音地图</a><div class="basic-desc-info">{TEXT}</div>
    <section id="v_tag"><a class="tag-link">剪辑</a><a class="tag-link">环境声</a></section>
    <video id="recommendation"></video>
    <div id="bilibili-player"><video id="player"></video></div>
    <script>
      document.getElementById('recommendation').currentTime=3
      document.getElementById('player').currentTime=57.4
    </script>"""


def read_fixture(page, address, html):
    """No request leaves Playwright, even for a malformed fixture."""
    def answer(route):
        if route.request.is_navigation_request() and route.request.url == address:
            route.fulfill(content_type='text/html; charset=utf-8', body=html)
        else:
            route.abort()
    page.route('**/*', answer)
    try:
        page.goto(address)
        return page.evaluate(EXTRACT)
    finally:
        page.unroute('**/*', answer)


class Articles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()
        cls.page = cls.browser.new_page()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def test_current_article_only(self):
        note = read_fixture(self.page, XHS, NOTE)
        self.assertEqual(note['input'], XHS)
        self.assertEqual(note['author'], '街头录音室')
        self.assertEqual(note['title'], '转场的那一秒，先让声音走在前面')
        self.assertIn(TEXT + '\n下一段', note['excerpt'])
        self.assertNotIn('不属于正文', note['excerpt'])
        self.assertEqual(note['images'], ['https://sns-webpic.xhscdn.com/scene-a',
                                         'https://sns-webpic.xhscdn.com/scene-b'])
        self.assertEqual(note['tags'], ['现场声音', '剪辑'])

    def test_profile_card_opens_the_same_note_as_explore(self):
        # A collection click keeps the /user/profile/<owner> prefix.
        address = XHS.replace('/explore/', '/user/profile/test-author/')
        note = read_fixture(self.page, address, NOTE)
        self.assertEqual(note['input'], address)
        self.assertEqual(note['excerpt'], read_fixture(self.page, XHS, NOTE)['excerpt'])
        self.assertNotIn('images', read_fixture(self.page, 'https://www.xiaohongshu.com/user/profile/test-author', NOTE))

    def test_open_note_ignores_old_modal_comments_and_looping_slides(self):
        html = """<article id="noteContainer" hidden><div id="detail-desc">旧内容</div></article>
        <div class="note-detail-mask"><section class="note-container">
          <section class="comments"><div class="note-text">路人评论<a class="tag">#评论</a></div></section>
          <div class="note-content"><h1 class="title">教程</h1><div id="detail-desc">第一步</div></div>
          <div class="media-container">
            <div class="swiper-slide swiper-slide-duplicate"><img data-src="https://xhscdn.com/last"></div>
            <div class="swiper-slide"><img data-src="https://xhscdn.com/first"></div>
            <div class="swiper-slide"><img data-src="https://xhscdn.com/last"></div>
          </div>
        </section></div>"""
        note = read_fixture(self.page, XHS, html)
        self.assertEqual((note['title'], note['excerpt'], note['tags']), ('教程', '第一步', []))
        self.assertEqual(note['images'], ['https://xhscdn.com/first', 'https://xhscdn.com/last'])

    def test_picture_note_preserves_gallery_without_using_comment_as_text(self):
        html = """<article id="noteContainer">
          <div class="note-content"><h1 id="detail-title">一张图</h1></div>
          <section class="comments"><div class="note-text">这不是原文</div></section>
          <div class="note-images"><img data-src="https://xhscdn.com/single"></div>
        </article>"""
        note = read_fixture(self.page, XHS, html)
        self.assertEqual(note['excerpt'], '')
        self.assertEqual(note['images'], ['https://xhscdn.com/single'])

    def test_modal_wins_over_background_and_comments_on_an_older_layout(self):
        html = """<div class="note-container"><h1 id="detail-title">背景推荐</h1></div>
        <div class="note-detail-mask">
          <div class="note-container">
            <div class="comments"><p class="note-text"><a class="tag">#评论</a></p></div>
            <h1 id="detail-title">当前笔记</h1>
            <p id="detail-desc">正文<a class="tag">#正文标签</a></p>
          </div>
        </div>"""
        clip = read_fixture(self.page, XHS, html)
        self.assertEqual(clip['title'], '当前笔记')
        self.assertEqual(clip['tags'], ['正文标签'])
        self.assertIn('正文', clip['excerpt'])

    def test_discovery_item_handles_unicode_and_slider_limit(self):
        url = XHS.replace('/explore/', '/discovery/item/')
        gallery = ''.join(f'<img data-src="https://xhscdn.com/img{i}">' for i in range(66))
        markup = '<div class="note-text">' + '字'*3999 + '🍉末尾</div>'
        note = read_fixture(self.page, url, markup + f'<div class="note-slider">{gallery}</div>')
        self.assertEqual(note['excerpt'], '字'*3999 + '🍉')
        self.assertEqual(len(note['images']), 64)

    def test_missing_content_is_not_a_successful_read(self):
        note = read_fixture(self.page, XHS, '<title>笔记</title><p>请先登录</p>')
        self.assertEqual(note['excerpt'], '')
        self.assertFalse(note['images'])
        self.assertFalse(note['author'])

    def test_bilibili_main_player_and_part(self):
        video = read_fixture(self.page, BILI, VIDEO)
        self.assertEqual(video['author'], '声音地图')
        self.assertEqual(video['title'], '城市的清晨，从第一班车开始')
        self.assertEqual(video['tags'], ['剪辑', '环境声'])
        self.assertEqual(video['excerpt'], TEXT)
        self.assertEqual(video['part'], 2)
        self.assertEqual(video['timestamp_sec'], 57)
        self.assertNotIn('part', read_fixture(self.page, BILI.split('?')[0], VIDEO))

    def test_ordinary_pages_do_not_get_platform_fields(self):
        item = read_fixture(self.page, 'https://example.org/explore/demo', NOTE)
        self.assertEqual(item['excerpt'], '相邻推荐')
        self.assertFalse({'tags', 'images', 'part', 'author'} & item.keys())


if __name__ == '__main__':
    unittest.main()
