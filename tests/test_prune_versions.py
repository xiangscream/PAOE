"""History maintenance is deliberately isolated from live profiles."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "Core/code/paoe/scripts"
sys.path.insert(0, str(SCRIPTS))
from paos_content import changes_db, db_path, pack, read_change, record_version, save_snapshot


class PruneVersions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "Data"
        self.path = db_path(self.data)
        self.install = self.root / "installation.json"
        self.install.write_text(json.dumps(dict(schema="paos-installation/v1",
            source_root=str(SCRIPTS.parent), data_root=str(self.data),
            library_roots_config=str(self.data / 'library-roots.json'))), encoding="utf-8")

    def call(self, *args, ok=True):
        proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', SCRIPTS / 'paos.py',
                               '--json', 'data', 'prune-versions', *args], capture_output=True,
                              cwd=self.root, env=dict(os.environ, PAOS_INSTALLATION_FILE=str(self.install)),
                              encoding='utf-8')
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        return json.loads(proc.stdout) if ok else proc.stderr

    def populate(self):
        with changes_db(self.data) as db:
            for i in range(16):
                body = str(i).encode() + b'x' * 65536
                record_version(db, 'note', hashlib.sha256(body).hexdigest(), 'original', 'watcher', body=body)
            for kind, origin in [('artifact', 'stage'), ('mint_cat', 'cat')]:
                body = kind.encode()
                record_version(db, kind, hashlib.sha256(body).hexdigest(), kind, origin, body=body)
            # Both pending and complete stages can point to bytes from an earlier
            # ordinary save; neither necessarily has a second change event.
            for flag in (0, 1):
                body = b'reserved' + bytes([flag])
                version = hashlib.sha256(body).hexdigest()
                save_snapshot(db, version, body)
                db.execute('INSERT INTO stages VALUES(?,?,?,?,?)',
                           ('S001', str(flag), '{}', pack({'work': {'version': version}}), flag))
            db.execute("INSERT INTO consumers VALUES('S001',5,'proof')")
        return self.path.read_bytes()

    def test_prune_keeps_stages_events_and_cursors_and_is_repeatable(self):
        before = self.populate()
        self.call(ok=False)
        dry = self.call('--keep-stages', '--dry-run', '--vacuum')
        self.assertEqual((dry['would_remove'], dry['removed'], dry['kept']), (16, 0, 4))
        self.assertEqual(self.path.read_bytes(), before)
        done = self.call('--keep-stages', '--vacuum')
        self.assertTrue(done['vacuumed'])
        self.assertEqual(done['removed'], 16)
        self.assertLess(done['after_bytes'], done['before_bytes'] // 2)
        self.assertEqual(read_change(self.data, 1)['after']['state'], 'not_captured')
        self.assertEqual(read_change(self.data, 17)['after']['body'], 'artifact')
        self.assertEqual(read_change(self.data, 18)['after']['body'], 'mint_cat')
        with changes_db(self.data, notify=False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM changes').fetchone()[0], 18)
            self.assertEqual(db.execute('SELECT through_seq FROM consumers').fetchone()[0], 5)
            self.assertEqual(db.execute('SELECT count(*) FROM stages').fetchone()[0], 2)
        self.assertEqual(self.call('--keep-stages')['removed'], 0)

    def test_invalid_stage_stops_before_delete(self):
        self.populate()
        with changes_db(self.data) as db:
            db.execute("UPDATE stages SET sources='[]'")
        self.call('--keep-stages', ok=False)
        with changes_db(self.data, notify=False) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM versions').fetchone()[0], 20)

    def test_empty_install_does_not_create_database(self):
        self.assertEqual(self.call('--keep-stages', '--dry-run')['would_remove'], 0)
        self.assertFalse(self.path.exists())
