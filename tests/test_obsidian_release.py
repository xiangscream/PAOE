"""Plugin selection contracts. Fixtures exist only in memory."""
import json
import unittest

import obsidian_release as bundle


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
