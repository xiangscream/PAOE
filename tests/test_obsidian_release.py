"""Plugin selection contracts and the installed Windows entry point."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import obsidian_release as bundle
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


class PluginPackageTests(unittest.TestCase):
    def setUp(self):
        self.source = dict.fromkeys(bundle.CORE_FILES, b'fixture')
        for plugin in bundle.PLUGINS:
            root = 'Core/obsidian/' + plugin + '/'
            self.source[root + 'runtime.txt'] = b'main.js\nmanifest.json\nui/view.js'
            self.source[root + 'main.js'] = b'entry'
            self.source[root + 'manifest.json'] = json.dumps({'id': plugin, 'version': '1'}).encode()
            self.source[root + 'ui/view.js'] = b'view'
            self.source[root + 'dev.js'] = b'not shipped'

    def test_runtime_only_with_one_core(self):
        adapter = 'Core/code/paoe/adapters/dsh-wake/'
        self.source[adapter + 'index.mjs'] = b'entry'
        self.source['Core/code/paoe/scripts/verify.py'] = b'not shipped'
        for path in ('tests/foo.js', 'watch.test.mjs', 'node_modules/foo.js', '__pycache__/x.pyc'):
            self.source[adapter + path] = b'not shipped'
        files = bundle.plugin_files(self.source, {'python.exe': b'python', 'LICENSE.txt': b'license'})
        self.assertEqual({name.split('/')[0] for name in files}, set(bundle.PLUGINS))
        self.assertEqual(files['paoe-core/' + adapter + 'index.mjs'], b'entry')
        self.assertEqual(files['paoe-core/python/LICENSE.txt'], b'license')
        self.assertNotIn(b'not shipped', files.values())
        for plugin in bundle.PLUGINS:
            self.assertEqual(files[plugin + '/ui/view.js'], b'view')

    def test_missing_plugin_or_entry_fails(self):
        root = 'Core/obsidian/paoe-cat/'
        for name in ('main.js', 'manifest.json', 'runtime.txt'):
            with self.subTest(name=name), self.assertRaises(KeyError):
                bundle.plugin_files({k: v for k, v in self.source.items() if k != root + name}, {})
        self.source[root + 'manifest.json'] = b'{"id":"wrong","version":"1"}'
        with self.assertRaisesRegex(ValueError, 'invalid plugin entry'):
            bundle.plugin_files(self.source, {})

    def test_duplicate_and_local_files_rejected(self):
        root = 'Core/obsidian/paoe-dot/'
        for bad in ('main.js', 'Main.js', 'data.json', '../outside', 'private.key'):
            source = dict(self.source)
            source[root + bad] = b'bad'
            source[root + 'runtime.txt'] += b'\n' + bad.encode()
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                bundle.plugin_files(source, {})

    def test_wrong_offline_runtime_fails_before_unpacking(self):
        with self.assertRaisesRegex(ValueError, 'official'):
            bundle.embedded_python(b'not the pinned archive')
