"""Current installation contracts retained from D3.2 without the removed Core."""
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from paos_installation import InstallationProblem,write_installation_descriptor,load_installation_descriptor
from paos_backup import BackupError, create_backup, restore_backup
from paos_registry import ProjectRegistry,RegistryProblem


class InstallationFilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.install=self.root/'installation.json'
        self.source=self.root/'source';self.source.mkdir()
        self.data=self.root/'data';self.data.mkdir()
        self.lib=self.root/'library-roots.json'

    def configure(self,**kwargs):
        return write_installation_descriptor(self.install,source_root=str(self.source),
            library_roots_config=str(self.lib),**kwargs)

    def test_new_install_requires_data_root(self):
        with self.assertRaises(InstallationProblem) as e:self.configure()
        self.assertEqual(e.exception.code,'installation_data_root_missing')
        self.assertFalse(self.install.exists())

    def test_source_change_preserves_data_and_home(self):
        self.configure(data_root=str(self.data),rooter_home=str(self.root/'rooter'))
        self.source=self.root/'sourceB';self.configure()
        value=load_installation_descriptor(self.install)
        self.assertEqual(Path(value['data_root']),self.data)
        self.assertEqual(Path(value['rooter_home']),self.root/'rooter')

    def test_blank_data_root_does_not_overwrite(self):
        self.configure(data_root=str(self.data));before=self.install.read_bytes()
        with self.assertRaises(InstallationProblem):self.configure(data_root='')
        self.assertEqual(before,self.install.read_bytes())

    def test_corrupt_descriptor_does_not_overwrite(self):
        self.install.write_text('{broken',encoding='utf-8')
        with self.assertRaises(InstallationProblem):self.configure(data_root=str(self.data))
        self.assertEqual(self.install.read_text(),'{broken')

    def test_missing_registry_read_creates_nothing(self):
        missing=self.root/'missing'/'data';self.configure(data_root=str(missing))
        with self.assertRaises(RegistryProblem):ProjectRegistry(self.install).read('3002')
        self.assertFalse(missing.exists())

    def test_source_checkout_is_never_registry_fallback(self):
        decoy=self.source/'private-data'/'project-registry'/'projects';decoy.mkdir(parents=True)
        (decoy/'3002.json').write_text('{}',encoding='utf-8')
        self.configure(data_root=str(self.data))
        with self.assertRaises(RegistryProblem) as e:ProjectRegistry(self.install).read('3002')
        self.assertEqual(e.exception.code,'project_not_registered')

    def test_backup_restore_uses_registered_data_not_checkout(self):
        (self.data/'fact.txt').write_text('canonical',encoding='utf-8')
        archive=self.root/'backup.zip'
        create_backup(self.source,archive,data_root=self.data)
        target=self.root/'restored';restore_backup(self.source,archive,data_root=target)
        self.assertEqual((target/'fact.txt').read_text(),'canonical')
        self.assertFalse((self.source/'private-data').exists())

    def test_snapshot_survives_checkpoint_during_archive(self):
        for mode, name in [('WAL', 'events.sqlite3'), ('DELETE', '收藏 #1.sqlite')]:
            with self.subTest(mode=mode):
                root = self.root / mode
                live = root / 'data'
                live.mkdir(parents=True)
                archive = root / 'backup.zip'
                restored = root / 'restore'
                (live / 'note.txt').write_bytes(b'unchanged')
                with closing(sqlite3.connect(live / name, isolation_level=None)) as writer:
                    self.assertEqual(writer.execute('PRAGMA journal_mode=' + mode).fetchone()[0], mode.lower())
                    writer.execute('CREATE TABLE sample(id INTEGER)')
                    writer.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                    writer.execute('INSERT INTO sample VALUES (1)')
                    write = zipfile.ZipFile.write
                    checkpoints = []

                    def after_main(z, path, arcname, *args, **kwargs):
                        write(z, path, arcname, *args, **kwargs)
                        if arcname == 'private-data/' + name:
                            # A live writer checkpoints after the main entry has been sealed.
                            writer.execute('INSERT INTO sample VALUES (2)')
                            checkpoints.append(writer.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0])

                    with patch.object(zipfile.ZipFile, 'write', after_main):
                        manifest = create_backup(self.source, archive, data_root=live)
                    self.assertEqual(checkpoints, [0])
                    self.assertEqual(writer.execute('SELECT count(*) FROM sample').fetchone()[0], 2)
                restore_backup(self.source, archive, data_root=restored)
                with closing(sqlite3.connect(restored / name)) as db:
                    self.assertEqual(db.execute('PRAGMA quick_check').fetchall(), [('ok',)])
                    self.assertEqual(db.execute('SELECT id FROM sample').fetchall(), [(1,)])
                self.assertEqual((restored / 'note.txt').read_bytes(), b'unchanged')
                with zipfile.ZipFile(archive) as z:
                    entries = [i for i in z.infolist() if i.filename.startswith('private-data/')]
                    self.assertCountEqual([i.filename for i in entries],
                                          ['private-data/' + name, 'private-data/note.txt'])
                    self.assertEqual(manifest['total_bytes'], sum(i.file_size for i in entries))
                    self.assertEqual(manifest['file_count'], 2)

    def test_uncommitted_write_and_rollback_journal_stay_out_of_backup(self):
        archive = self.root / 'backup.zip'
        name = 'live.sqlite3'
        restored = self.root / 'restored'
        with closing(sqlite3.connect(self.data / name, isolation_level=None)) as writer:
            writer.execute('PRAGMA journal_mode=DELETE')
            writer.execute('CREATE TABLE sample(id INTEGER)')
            writer.execute('INSERT INTO sample VALUES (1)')
            writer.execute('BEGIN IMMEDIATE')
            writer.execute('INSERT INTO sample VALUES (2)')
            self.assertTrue((self.data / (name + '-journal')).exists())
            create_backup(self.source, archive, data_root=self.data)
            writer.execute('ROLLBACK')
        restore_backup(self.source, archive, data_root=restored)
        self.assertFalse((restored / (name + '-journal')).exists())
        with closing(sqlite3.connect(restored / name)) as db:
            self.assertEqual(db.execute('SELECT id FROM sample').fetchall(), [(1,)])

    def test_bad_database_does_not_publish_a_partial_backup(self):
        (self.data / 'broken.sqlite3').write_bytes(b'not a sqlite database')
        with self.assertRaises(BackupError):
            create_backup(self.source, self.root / 'backup.zip', data_root=self.data)
        self.assertFalse((self.root / 'backup.zip').exists())

    def test_backup_cli_uses_installation_data(self):
        self.configure(data_root=str(self.data))
        (self.data/'fact.txt').write_text('canonical',encoding='utf-8')
        decoy=self.source/'private-data';decoy.mkdir();(decoy/'wrong.txt').write_text('decoy')
        archive=self.root/'backup.zip'
        env=dict(os.environ,PAOS_INSTALLATION_FILE=str(self.install),PYTHONIOENCODING='utf-8')
        r=subprocess.run([sys.executable,str(ROOT/'scripts/paos_backup.py'),'backup','--repo-root',str(self.source),'--output',str(archive)],env=env,capture_output=True,text=True,encoding='utf-8',timeout=10)
        self.assertEqual(r.returncode,0,r.stderr)
        with zipfile.ZipFile(archive) as z:
            self.assertIn('private-data/fact.txt',z.namelist())
            self.assertFalse(any('wrong.txt' in name for name in z.namelist()))

    def test_db_suffix_sqlite_uses_snapshot_and_non_sqlite_db_copies_safely(self):
        archive = self.root / 'backup_db.zip'
        restored = self.root / 'restored_db'
        db_path = self.data / 'state.db'
        plain_db = self.data / 'plain.db'
        plain_db.write_bytes(b'not-a-sqlite-header-plain-data')
        with closing(sqlite3.connect(db_path)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('PRAGMA wal_autocheckpoint=0')
            writer.execute('CREATE TABLE items(v INTEGER)')
            writer.execute('INSERT INTO items VALUES (1), (2)')
            writer.commit()
            create_backup(self.source, archive, data_root=self.data)
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            self.assertIn('private-data/state.db', names)
            self.assertIn('private-data/plain.db', names)
            self.assertFalse(any(n.endswith(('-wal', '-shm', '-journal')) for n in names))
        restore_backup(self.source, archive, data_root=restored)
        with closing(sqlite3.connect(restored / 'state.db')) as db:
            self.assertEqual(db.execute('SELECT v FROM items ORDER BY v').fetchall(), [(1,), (2,)])
        self.assertEqual((restored / 'plain.db').read_bytes(), b'not-a-sqlite-header-plain-data')

    def test_unreadable_db_header_cannot_fall_back_to_copying_wal(self):
        db = self.data / 'live.db'
        output = self.root / 'inconsistent.zip'
        with closing(sqlite3.connect(db)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute('CREATE TABLE committed(v)')
            with patch.object(Path, 'open', side_effect=PermissionError('header unreadable')):
                with self.assertRaisesRegex(BackupError, 'live.db'):
                    create_backup(self.source, output, data_root=self.data)
        self.assertFalse(output.exists())

    def test_transient_sqlite_busy_retries_and_persistent_lock_fails_bounded(self):
        import paos_backup
        db_path = self.data / 'retry.sqlite'
        with closing(sqlite3.connect(db_path)) as writer:
            writer.execute('CREATE TABLE t(v INTEGER)')
            writer.execute('INSERT INTO t VALUES (7)')
            writer.commit()

        # 1) Transient busy: first 2 attempts hit SQLITE_BUSY, 3rd succeeds
        calls = {'n': 0}
        archive_ok = self.root / 'retry_ok.zip'
        real_connect = sqlite3.connect

        class _FlakyConn:
            def __init__(self, inner, fail_times):
                self._inner = inner
                self._fail_times = fail_times
            def backup(self, target, **kwargs):
                calls['n'] += 1
                prog = kwargs.get('progress')
                if calls['n'] <= self._fail_times and prog is not None:
                    prog(sqlite3.SQLITE_BUSY, 1, 1)
                return self._inner.backup(target, **kwargs)
            def close(self):
                return self._inner.close()

        def flaky_connect(dsn, *args, **kwargs):
            conn = real_connect(dsn, *args, **kwargs)
            if isinstance(dsn, str) and dsn.endswith('?mode=ro'):
                return _FlakyConn(conn, fail_times=2)
            return conn

        calls['n'] = 0
        with patch.object(paos_backup, 'BACKUP_BUSY_BACKOFF_SECONDS', (0.01, 0.01, 0.01)):
            with patch.object(paos_backup.sqlite3, 'connect', side_effect=flaky_connect):
                create_backup(self.source, archive_ok, data_root=self.data)
        self.assertEqual(calls['n'], 3)
        self.assertTrue(archive_ok.exists())

        # 2) Persistent busy: exhausts bounded retries and raises BackupError without leaving zip
        def always_busy_connect(dsn, *args, **kwargs):
            conn = real_connect(dsn, *args, **kwargs)
            if isinstance(dsn, str) and dsn.endswith('?mode=ro'):
                return _FlakyConn(conn, fail_times=99)
            return conn

        calls['n'] = 0
        archive_fail = self.root / 'retry_fail.zip'
        with patch.object(paos_backup, 'BACKUP_BUSY_BACKOFF_SECONDS', (0.01, 0.01)):
            with patch.object(paos_backup.sqlite3, 'connect', side_effect=always_busy_connect):
                with self.assertRaises(BackupError):
                    create_backup(self.source, archive_fail, data_root=self.data)
        self.assertEqual(calls['n'], 3)
        self.assertFalse(archive_fail.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows Directory Junction check')
    def test_windows_junction_boundary_enforced_without_admin(self):
        outside = self.root / 'outside_secret'
        outside.mkdir()
        (outside / 'secret.txt').write_text('top-secret', encoding='utf-8')

        # 1) data_root itself is a Directory Junction -> must be rejected (no admin needed for mklink /J)
        root_junc = self.root / 'data_junction'
        r1 = subprocess.run(['cmd', '/c', 'mklink', '/J', str(root_junc), str(outside)], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        with self.assertRaises(BackupError):
            create_backup(self.source, self.root / 'junc_root.zip', data_root=root_junc)

        # 2) Nested Directory Junction inside data_root -> skipped and outside bytes never enter archive
        (self.data / 'legit.txt').write_text('ok', encoding='utf-8')
        nested_junc = self.data / 'escaped'
        r2 = subprocess.run(['cmd', '/c', 'mklink', '/J', str(nested_junc), str(outside)], capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        archive = self.root / 'junc_nested.zip'
        manifest = create_backup(self.source, archive, data_root=self.data)
        self.assertIn('escaped', manifest['skipped_links'])
        with zipfile.ZipFile(archive) as z:
            self.assertIn('private-data/legit.txt', z.namelist())
            self.assertFalse(any('secret.txt' in n for n in z.namelist()))


if __name__=='__main__':unittest.main()
