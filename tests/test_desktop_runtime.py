"""Desktop selection contracts and the installed Windows entry point."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import desktop_release as bundle
from check_distribution import check_home_entry


@unittest.skipUnless(os.name == 'nt', 'Windows launcher')
class EntryTests(unittest.TestCase):
    def test_project_output_cannot_mask_a_failed_launcher(self):
        with tempfile.TemporaryDirectory(prefix="PAOE 入口 ") as tmp:
            entry = Path(tmp) / "test.cmd"
            entry.write_text('@echo {"ok":true,"project":{"id":"3003"}}\n@exit /b 7\n', encoding='ascii')
            env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR')}
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                check_home_entry(Path(tmp), "& '.\\test.cmd'", env)
            self.assertEqual(failure.exception.returncode, 7)

    def test_successful_launcher_must_return_the_original_project(self):
        with tempfile.TemporaryDirectory(prefix="PAOE 入口 ") as tmp:
            entry = Path(tmp) / "test.cmd"
            entry.write_text('@echo {"ok":true,"project":{"id":"3002"}}\n@exit /b 0\n', encoding='ascii')
            env = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR')}
            with self.assertRaisesRegex(ValueError, 'installed project'):
                check_home_entry(Path(tmp), "& '.\\test.cmd'", env)


class DesktopRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.source = dict.fromkeys(bundle.CORE_FILES, b'fixture')
        for component in bundle.SERVICES:
            root = 'Core/runtime/' + component + '/'
            self.source[root + 'runtime.txt'] = b'service.py\nui/view.js'
            self.source[root + 'service.py'] = b'entry'
            self.source[root + 'ui/view.js'] = b'view'
            self.source[root + 'dev.js'] = b'not shipped'

    def test_runtime_only_with_one_core(self):
        adapter = 'Core/code/paoe/adapters/dsh-wake/'
        self.source[adapter + 'index.mjs'] = b'entry'
        self.source['Core/code/paoe/scripts/verify.py'] = b'not shipped'
        for path in ('tests/foo.js', 'watch.test.mjs', 'node_modules/foo.js', '__pycache__/x.pyc'):
            self.source[adapter + path] = b'not shipped'
        files = bundle.runtime_files(self.source, {'python.exe': b'python', 'LICENSE.txt': b'license'})
        self.assertEqual({name.split('/')[0] for name in files}, set(bundle.SERVICES) | {'paoe-core'})
        self.assertEqual(files['paoe-core/' + adapter + 'index.mjs'], b'entry')
        self.assertEqual(files['paoe-core/python/LICENSE.txt'], b'license')
        self.assertNotIn(b'not shipped', files.values())
        for component in bundle.SERVICES:
            self.assertEqual(files[component + '/ui/view.js'], b'view')

    def test_missing_component_or_entry_fails(self):
        root = 'Core/runtime/paoe-cat/'
        for name in ('service.py', 'runtime.txt'):
            with self.subTest(name=name), self.assertRaises(KeyError):
                bundle.runtime_files({k: v for k, v in self.source.items() if k != root + name}, {})

    def test_duplicate_and_local_files_rejected(self):
        root = 'Core/runtime/paoe-dot/'
        for bad in ('service.py', 'Service.py', 'data.json', '../outside', 'private.key'):
            source = dict(self.source)
            source[root + bad] = b'bad'
            source[root + 'runtime.txt'] += b'\n' + bad.encode()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                bundle.runtime_files(source, {})

    def test_wrong_offline_runtime_fails_before_unpacking(self):
        with self.assertRaisesRegex(ValueError, 'official'):
            bundle.embedded_python(b'not the pinned archive')
