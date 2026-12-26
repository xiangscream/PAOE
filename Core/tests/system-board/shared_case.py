"""Two actual task new pointers, independent recipients, unchanged Markdown."""
import subprocess
import sys
from playwright.sync_api import expect
from vault_fixture import SOURCE, save


def check_shared(p, reader, root, capture):
    folder = root / '项目 2101/Works'
    work = folder / '发言.md'
    draft = folder / '一份原话.md'
    work.write_text('# 第一次交给同事校稿\n\n打开 Obsidian 就能接着改。\n\n^work-1\n',encoding='utf8')
    draft.write_text('# 共同校稿\n\n> 我想把标题改短。\n',encoding='utf8')

    def task(*args):
        subprocess.run([sys.executable,'-B','-X','utf8',str(SOURCE/'scripts/paos.py'),
                        '--installation-file',str(reader.install),'--json','task',*args],
                       check=True,stdout=subprocess.PIPE,encoding='utf8')

    for who in ('S901','S902'):
        task('new',who,'--title','和同事打磨开头','--next','校稿','--note',str(draft),'--present','Works/发言.md')
    task('log','S901','T1','--quote','先把标题说清楚','--body','已把主语放回标题。')
    task('log','S902','T1','--quote','让人看见我当时说的话','--body','我把开头改成了决定，下一句再交代原因。')
    originals = [f.read_bytes() for f in (work,draft)]
    marks = [s for s in draft.read_text(encoding='utf8').splitlines() if s.startswith('^') and len(s)==33]
    assert len(marks)==2
    p.set_viewport_size(dict(width=1024,height=930))

    def compare():
        snap=reader.snapshot()
        snap['people']=[a for a in snap['people'] if a['id'] in ('S901','S902')]
        snap['layout']={'S901':dict(x=0,y=0),'S902':dict(x=480,y=0),
                        'work:2101/Works/发言.md':dict(x=0,y=255)}
        save(reader.layout_file,snap['layout'])
        p.evaluate('data=>{board.update(data);board.focusTarget("S901")}',snap)
        card=p.locator('[data-node="work:2101/Works/发言.md"]')
        card.get_by_text('对照',exact=True).click()
        expect(p.locator('.reading>details')).to_contain_text('下一句再交代原因')
        expect(p.locator('.reading .jumps')).to_be_visible()

    compare()
    main=p.locator('.reading>article')
    side=p.locator('.reading>details')
    capture(p,'shared')
    assert side.locator('.story').count()==1, 'The same document was displayed twice'
    expect(main.locator('h3').first).to_have_text('第一次交给同事校稿')
    assert '^work-1' not in main.inner_text() and not any(m in side.inner_text() for m in marks)
    expect(side.locator('.byline')).to_contain_text('S901')
    expect(side.locator('.byline')).to_contain_text('S902')
    assert originals==[f.read_bytes() for f in (work,draft)]
    p.get_by_text('关闭',exact=True).click()
    # Force scrolling on both sides of the last exchange. Neither the leading
    # examples nor the trailing appendix is a new reply.
    note=draft.read_text(encoding='utf8')
    lead,turns=note.split('## ',1)
    draft.write_text(lead+'## 初稿\n\n句内 x^2 和 ^inline 继续显示。\n\n~~~text\n^example\n~~~\n\n'
                     +'校对记录。\n'*16+'\n## '+turns+'\n## 参考材料\n\n'+'旧资料说明。\n'*22,encoding='utf8')
    originals[1]=draft.read_bytes()
    compare()
    expect(side.get_by_text('让人看见我当时说的话',exact=True)).to_be_in_viewport()
    expect(side.get_by_text('我把开头改成了决定，下一句再交代原因。',exact=True)).to_be_in_viewport()
    assert side.evaluate("""n=>{
        const top=n.querySelector('summary').getBoundingClientRect().bottom
        const last=n.querySelectorAll('blockquote.line')
        const quote=last[last.length-1]
        return quote.getBoundingClientRect().top>=top &&
          quote.nextElementSibling.getBoundingClientRect().bottom<=n.getBoundingClientRect().bottom
    }""")
    side.get_by_text('最初',exact=True).click()
    expect(side.get_by_text('我想把标题改短。',exact=True)).to_be_in_viewport()
    assert 'x^2 和 ^inline' in side.inner_text() and '^example' in side.inner_text()
    side.get_by_text('最近',exact=True).click()
    expect(side.get_by_text('让人看见我当时说的话',exact=True)).to_be_in_viewport()
    checks=p.locator('.audience input')
    expect(checks).to_have_count(2)
    for i in (0,1):
        checks.nth(i).check()
        expect(checks.nth(1-i)).not_to_be_checked()
        checks.nth(i).uncheck()
    p.get_by_text('关闭',exact=True).click()
    twin=folder/'另一份原话.md'
    twin.write_bytes(originals[1])
    todo=root/'项目 2101/Workstations/S902/TODO.md'
    todo.write_text(todo.read_text(encoding='utf8').replace(draft.as_posix(),twin.as_posix()),encoding='utf8')
    compare()
    expect(side.locator('.story')).to_have_count(2)
    expect(side.locator('select option')).to_have_count(2)
    capture(p,'distinct')
    assert originals==[f.read_bytes() for f in (work,draft)] and twin.read_bytes()==originals[1]
    p.get_by_text('关闭',exact=True).click()
    print('PASS two new tasks, one shared draft, distinct recipients, latest exchange, block IDs and identical separate files')
