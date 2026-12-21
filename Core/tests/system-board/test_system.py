"""Exercise the public reader with six disposable vaults. Never open a native app."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

CORE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(CORE/'tests/board'))
from verify import fixture
sys.path.insert(0,str(CORE/'obsidian/system-board'))


class SystemBoard(unittest.TestCase):
    def setUp(self):
        env=os.environ.copy()
        self.addCleanup(lambda:os.environ.update(env))
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=fixture(Path(temp.name))
        from reader import Reader
        self.reader=Reader(self.root/'.paos/installation.json')
        self.a=self.root/'项目 2101'
        self.b=self.root/'项目 2102'
        self.c=self.root/'项目 2103'

    def test_disabled_vault_and_incremental(self):
        path=self.a/'Workstations/S901/TODO.md'
        path.write_text(path.read_text('utf8').replace('assign:S902/copy','assign:S911/copy'),encoding='utf8')
        self.c.rename(self.root/'offline')
        reader=self.reader
        first=reader.snapshot()
        self.assertIn('2103',first['errors'])
        self.assertEqual(len([v for v in reader.reads if v!='rooter-001']),10)
        task=reader.people['S901']['tasks'][0]
        self.assertEqual(task['links'][0]['home'],'S911')
        path.write_text(path.read_text('utf8').replace('检查原稿','重读改稿'),encoding='utf8')
        reader.snapshot(['S901','S901'])
        self.assertEqual(reader.reads,['S901'])
        self.assertEqual(reader.people['S901']['tasks'][0]['plan'],'重读改稿')
        self.assertEqual(reader.people['S902']['tasks'][0]['plan'],'检查标点')
        (self.root/'offline').rename(self.c)
        self.assertNotIn('2103',reader.snapshot()['errors'])
        (self.c/'Workstations/S921/TODO.md').write_text('invalid',encoding='utf8')
        reader.snapshot(['S921'])
        self.assertTrue(reader.people['S921']['error'])
        self.assertFalse(reader.people['S922']['error'])

    def test_documents(self):
        r=self.reader
        r.snapshot()
        source=self.b/'Works/topic.md'
        original=source.read_bytes()
        (self.c/'Works/预览.mp4').write_bytes(b'fixture')
        self.assertEqual(r.preview(dict(pid='2101',ref='2102/Works/topic.md#第四章'))['anchor'],'第四章')
        self.assertEqual(r.preview(dict(pid='2102',base='Works/topic.md',ref='shot.png'))['pid'],'2102')
        self.assertEqual(r.preview(dict(pid='2101',ref=(self.c/'Works/预览.mp4').as_uri()))['kind'],'mp4')
        for ref in ('Works/../TEAM.md','Works/%2e%2e/TEAM.md','javascript:hello','file://remote/share/x','Works/lost.md'):
            with self.assertRaises(ValueError):
                r.preview(dict(pid='2101',ref=ref))
        self.assertIn('第四章',r.request('member','S901'))
        self.assertEqual(source.read_bytes(),original)

    def test_layout(self):
        import layout
        path=self.root/'layout.json'
        rows=[dict(id=n,x=i*450,y=0,width=400,height=214,label=n,links=[]) for i,n in enumerate(('a','b'))]
        layout.patch(measured=rows,path=path)
        layout.patch(move=('a',-10,57),path=path)
        layout.patch(measured=rows,path=path)
        state=layout.layout(path)
        self.assertEqual(state['a']['x'],-10)
        self.assertEqual(state['b']['x'],450)
        self.assertTrue(state['a']['fixed'])
        self.assertIn('b',layout.near(state,'a'))


if __name__=='__main__':
    unittest.main()
