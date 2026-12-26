"""Offline tests for Obsidian detection, official download and runtime deployment."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "code" / "paoe" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import paos_obsidian_setup as setup  # noqa: E402
import paos_setup  # noqa: E402

INSTALLER = b"MZ" + b"synthetic-installer-bytes"


class FakeResponse:
    def __init__(self, payload: bytes):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            data, self.payload = self.payload, b""
            return data
        data, self.payload = self.payload[:size], self.payload[size:]
        return data


def release_metadata(version: str, payload: bytes = INSTALLER) -> dict:
    asset = f"Obsidian-{version}.exe"
    return {
        "tag_name": "v" + version,
        "draft": False,
        "prerelease": False,
        "assets": [{
            "name": asset,
            "browser_download_url": f"https://github.com/obsidianmd/obsidian-releases/releases/download/v{version}/{asset}",
            "size": len(payload),
        }],
    }


class DetectTests(unittest.TestCase):
    def test_detect_priority_and_exe_preference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path_dir, program, local = root / "path", root / "program", root / "local"
            locations = [path_dir, program / "Obsidian", local / "Programs" / "Obsidian"]
            for folder in locations:
                folder.mkdir(parents=True)
                (folder / "Obsidian.exe").write_bytes(b"MZ")
            env = {"PATH": str(path_dir), "ProgramFiles": str(program), "LOCALAPPDATA": str(local)}
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(setup.detect(), {"found": True, "path": str(path_dir / "Obsidian.exe"), "source": "PATH"})
                (path_dir / "Obsidian.exe").unlink()
                self.assertEqual(setup.detect()["source"], "ProgramFiles")
                (program / "Obsidian" / "Obsidian.exe").unlink()
                self.assertEqual(setup.detect()["source"], "LocalAppData")
                (local / "Programs" / "Obsidian" / "Obsidian.exe").unlink()
                self.assertEqual(setup.detect(), {"found": False, "path": None, "source": None})
            (path_dir / "Obsidian.com").write_bytes(b"MZ")
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(setup.detect()["path"], str(path_dir / "Obsidian.com"))
            (path_dir / "Obsidian.exe").write_bytes(b"MZ")
            with patch.dict(os.environ, {"PATH": str(path_dir)}, clear=True):
                self.assertEqual(setup.detect()["path"], str(path_dir / "Obsidian.exe"))


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "downloads"
        self.payloads = {}
        self.requests = []

    def configure(self, metadata, asset=INSTALLER):
        self.payloads = {setup.METADATA_URL: metadata}
        self.payloads[metadata["assets"][0]["browser_download_url"]] = asset

    def fake_open(self, request, timeout):
        self.requests.append((request.full_url, timeout))
        value = self.payloads[request.full_url]
        if isinstance(value, BaseException):
            raise value
        if not isinstance(value, (bytes, bytearray)):
            value = json.dumps(value).encode("utf8")
        return FakeResponse(value)

    def test_official_download_reuse_and_new_version(self):
        first_metadata = release_metadata("1.16.2")
        self.configure(first_metadata)
        with patch.object(setup, "_open_official", side_effect=self.fake_open):
            first = setup.download(self.folder)
            self.assertEqual((first["version"], first["asset"], first["downloaded"], first["reused"]),
                             ("1.16.2", "Obsidian-1.16.2.exe", True, False))
            self.assertEqual((self.folder / "Obsidian-1.16.2.exe").read_bytes(), INSTALLER)
            count = len(self.requests)
            second = setup.download(self.folder)
            self.assertEqual((second["downloaded"], second["reused"]), (False, True))
            self.assertEqual(len(self.requests), count + 1)
            self.assertEqual(self.requests[-1][0], setup.METADATA_URL)
        new_payload = b"MZnew-version"
        new_metadata = release_metadata("1.17.0", new_payload)
        self.configure(new_metadata, new_payload)
        with patch.object(setup, "_open_official", side_effect=self.fake_open):
            third = setup.download(self.folder)
        self.assertEqual((third["version"], third["downloaded"]), ("1.17.0", True))
        self.assertEqual((self.folder / "Obsidian-1.17.0.exe").read_bytes(), new_payload)
        self.assertTrue((self.folder / "Obsidian-1.16.2.exe").is_file())

    def test_rejects_untrusted_metadata_and_cleans_failed_download(self):
        bad_cases = []
        for extra in ({"tag_name": "latest"}, {"draft": True}, {"prerelease": True}):
            metadata = release_metadata("1.16.2")
            metadata.update(extra)
            bad_cases.append(metadata)
        for url in ("https://evil.example/Obsidian-1.16.2.exe",
                    "http://github.com/obsidianmd/obsidian-releases/releases/download/v1.16.2/Obsidian-1.16.2.exe"):
            metadata = release_metadata("1.16.2")
            metadata["assets"][0]["browser_download_url"] = url
            bad_cases.append(metadata)
        for metadata in bad_cases:
            self.configure(metadata)
            with patch.object(setup, "_open_official", side_effect=self.fake_open):
                with self.assertRaises(ValueError):
                    setup.download(self.folder)
        self.assertFalse(self.folder.exists() and any(self.folder.iterdir()))
        with self.assertRaises(ValueError):
            setup._OfficialRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example/a.exe")
        self.folder.mkdir()
        target = self.folder / "Obsidian-1.16.2.exe"
        target.write_bytes(b"old-original")
        self.configure(release_metadata("1.16.2"), b"MZshort")
        with patch.object(setup, "_open_official", side_effect=self.fake_open):
            with self.assertRaises(ValueError):
                setup.download(self.folder)
        self.assertEqual(target.read_bytes(), b"old-original")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["Obsidian-1.16.2.exe"])
        self.configure(release_metadata("1.16.2"))
        self.payloads[release_metadata("1.16.2")["assets"][0]["browser_download_url"]] = OSError("offline")
        with patch.object(setup, "_open_official", side_effect=self.fake_open):
            with self.assertRaises(OSError):
                setup.download(self.folder)
        self.assertEqual(target.read_bytes(), b"old-original")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["Obsidian-1.16.2.exe"])


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vault = self.root / "System"
        self.source = self.root / "unpacked" / "Core" / "obsidian" / "system-board"
        self.backup = self.root / "backup"
        self.vault.mkdir()
        self.source.mkdir(parents=True)
        self.write_runtime(["manifest.json", "main.js", "style.css"])
        obs = self.vault / ".obsidian"
        obs.mkdir()
        (obs / "community-plugins.json").write_text('["existing-plugin"]', encoding="utf8")
        (obs / "app.json").write_text('{"safeMode": true, "custom": "keep"}', encoding="utf8")

    def write_runtime(self, runtime):
        (self.source / "runtime.txt").write_text("\n".join(runtime) + "\n", encoding="utf8")
        (self.source / "manifest.json").write_text(
            json.dumps({"id": "system-board", "name": "PAOE System 画板", "version": "0.6.0"}),
            encoding="utf8")
        if not (self.source / "main.js").exists():
            (self.source / "main.js").write_text("module.exports=1;\n", encoding="utf8")
        (self.source / "style.css").write_text("body{}\n", encoding="utf8")

    def plugin_dir(self):
        return self.vault / ".obsidian" / "plugins" / "system-board"

    def test_dynamic_runtime_update_private_preservation_and_rollback(self):
        plugin = self.plugin_dir()
        (plugin / "legacy-windows").mkdir(parents=True)
        private = {
            "layout.json": b'{"private":"layout"}',
            "highlight.json": b'{"private":"highlight"}',
            "data.json": b'{"private":"settings"}',
            "legacy-windows/old.json": b'{"private":"draft"}',
            "private-note.md": b"keep-draft",
        }
        for name, data in private.items():
            path = plugin / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        obs = self.vault / ".obsidian"
        app_before = (obs / "app.json").read_bytes()
        community_before = (obs / "community-plugins.json").read_bytes()
        (self.source / "not-in-runtime.txt").write_text("ignored", encoding="utf8")
        first = setup.install(self.vault, self.source, self.backup)
        self.assertEqual(first["action"], "installed")
        self.assertEqual(first["files"], ["main.js", "manifest.json", "style.css"])
        self.assertEqual(first["changed_files"], ["main.js", "manifest.json", "style.css"])
        self.assertTrue(first["placed"])
        self.assertFalse(first["enabled"])
        self.assertIn("Obsidian", first["enable_hint"])
        self.assertIn("System 画板", first["enable_hint"])
        self.assertFalse((plugin / "not-in-runtime.txt").exists())
        self.assertEqual((obs / "app.json").read_bytes(), app_before)
        self.assertEqual((obs / "community-plugins.json").read_bytes(), community_before)
        for name, data in private.items():
            self.assertEqual((plugin / name).read_bytes(), data)
        reused = setup.install(self.vault, self.source, self.backup)
        self.assertEqual((reused["action"], reused["changed_files"], reused["enabled"]), ("reused", [], False))
        self.assertTrue(reused["enable_hint"])
        (obs / "community-plugins.json").write_text('["existing-plugin","system-board"]', encoding="utf8")
        enabled = setup.install(self.vault, self.source, self.backup)
        self.assertEqual((enabled["action"], enabled["enabled"], enabled["enable_hint"]), ("reused", True, None))
        self.assertEqual((obs / "community-plugins.json").read_text("utf8"), '["existing-plugin","system-board"]')
        (obs / "community-plugins.json").write_bytes(community_before)
        (self.source / "main.js").write_text("module.exports=2;\n", encoding="utf8")
        (self.source / "extra.js").write_text("extra-helper\n", encoding="utf8")
        self.write_runtime(["manifest.json", "main.js", "style.css", "extra.js"])
        updated = setup.install(self.vault, self.source, self.backup)
        self.assertEqual(updated["action"], "updated")
        self.assertEqual(updated["files"], ["extra.js", "main.js", "manifest.json", "style.css"])
        self.assertEqual(updated["changed_files"], ["extra.js", "main.js"])
        self.assertEqual((plugin / "main.js").read_text("utf8"), "module.exports=2;\n")
        self.assertEqual((self.backup / "main.js").read_text("utf8"), "module.exports=1;\n")
        self.assertEqual((obs / "community-plugins.json").read_bytes(), community_before)
        for name, data in private.items():
            self.assertEqual((plugin / name).read_bytes(), data)
        restored = setup.rollback(self.vault, self.backup)
        self.assertEqual(restored["action"], "rolled_back")
        self.assertIn("main.js", restored["restored_files"])
        self.assertIn("extra.js", restored["removed_files"])
        self.assertEqual((plugin / "main.js").read_text("utf8"), "module.exports=1;\n")
        self.assertFalse((plugin / "extra.js").exists())
        for name, data in private.items():
            self.assertEqual((plugin / name).read_bytes(), data)
        self.assertEqual((obs / "community-plugins.json").read_bytes(), community_before)

    def test_fresh_rollback_removes_only_managed_files(self):
        private = self.plugin_dir() / "layout.json"
        private.parent.mkdir(parents=True)
        private.write_bytes(b"private-layout")
        result = setup.install(self.vault, self.source, self.backup)
        self.assertEqual(result["action"], "installed")
        self.assertTrue((self.plugin_dir() / "main.js").is_file())
        restored = setup.rollback(self.vault, self.backup)
        self.assertEqual(restored["removed_files"], ["main.js", "manifest.json", "style.css"])
        self.assertEqual(private.read_bytes(), b"private-layout")
        self.assertEqual(sorted(p.name for p in self.plugin_dir().iterdir()), ["layout.json"])

    def test_failed_update_restores_previous_files_and_private(self):
        private = self.plugin_dir() / "data.json"
        private.parent.mkdir(parents=True)
        private.write_bytes(b"private-data")
        setup.install(self.vault, self.source, self.backup)
        (self.source / "main.js").write_text("module.exports=2;\n", encoding="utf8")
        (self.source / "style.css").write_text("body{color:black}\n", encoding="utf8")
        original = setup._write_atomic
        failed = {"done": False}

        def flaky(path, data):
            if not failed["done"] and Path(path) == self.plugin_dir() / "style.css":
                failed["done"] = True
                raise OSError("simulated write failure")
            return original(path, data)

        with patch.object(setup, "_write_atomic", side_effect=flaky):
            with self.assertRaises(OSError):
                setup.install(self.vault, self.source, self.backup)
        self.assertEqual((self.plugin_dir() / "main.js").read_text("utf8"), "module.exports=1;\n")
        self.assertEqual((self.plugin_dir() / "style.css").read_text("utf8"), "body{}\n")
        self.assertEqual(private.read_bytes(), b"private-data")

    def test_invalid_source_creates_nothing(self):
        with self.assertRaises(ValueError):
            setup.install(self.root / "missing-vault", self.source, self.backup)
        build = self.source / "runtime.txt"
        self.write_runtime(["manifest.json", "missing.js"])
        with self.assertRaises(ValueError):
            setup.install(self.vault, self.source, self.backup)
        self.assertFalse(self.plugin_dir().exists())
        build.unlink()
        with self.assertRaises(ValueError):
            setup.install(self.vault, self.source, self.backup)
        self.assertFalse(self.plugin_dir().exists())


class InstallBoardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / "System"
        self.vault.mkdir()
        self.data = self.root / "Data"
        self.data.mkdir()
        self.installation = self.root / "installation.json"
        self.plugins = self.vault / ".obsidian/plugins"
        self.package = self.plugins / "paoe-core"
        self.package.mkdir(parents=True)
        self.write_descriptor()

    def write_descriptor(self, source_root=None):
        source_root = source_root or (self.package / "Core/code/paoe")
        self.installation.write_text(json.dumps({
            "schema": "paos-installation/v1",
            "source_root": str(source_root),
            "system_root": str(self.vault),
            "data_root": str(self.data),
            "library_roots_config": str(self.data / "library-roots.json"),
        }), encoding="utf8")

    def write_board(self, plugin_dir: Path, version: str = "0.7.0", extra=None):
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "manifest.json").write_text(json.dumps({
            "id": "system-board",
            "name": "PAOE System 画板",
            "version": version,
            "minAppVersion": "1.5.0",
            "isDesktopOnly": True,
        }), encoding="utf8")
        (plugin_dir / "main.js").write_text("module.exports=1;\n", encoding="utf8")
        for name, data in (extra or {}).items():
            (plugin_dir / name).write_bytes(data)

    @staticmethod
    def snapshot(root: Path):
        result = {}
        if not root.exists():
            return result
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root).as_posix()
            result[relative] = None if path.is_dir() else path.read_bytes()
        return result

    def invoke(self, release: Path, restore: Path | None = None):
        args = argparse.Namespace(install_command="board", restore=restore)
        with patch.object(paos_setup, "RELEASE", release):
            return paos_setup.execute_setup(args, self.installation)

    def test_package_board_reads_enabled_sibling_without_writes(self):
        board = self.plugins / "system-board"
        self.write_board(board, "0.7.0", {"canvas.js": b"canvas\n"})
        obs = self.vault / ".obsidian"
        (obs / "community-plugins.json").write_text(
            '["existing-plugin","system-board"]', encoding="utf8")
        before = self.snapshot(self.root)
        result = self.invoke(self.package)
        self.assertEqual(self.snapshot(self.root), before)
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "reused")
        self.assertTrue(result["read_only"])
        self.assertTrue(result["placed"])
        self.assertTrue(result["enabled"])
        self.assertIsNone(result["enable_hint"])
        self.assertEqual(result["plugin_dir"], str(board.resolve()))
        self.assertEqual(result["source"], str(board.resolve()))
        self.assertEqual(result["vault"], str(self.vault.resolve()))
        self.assertIsNone(result["backup"])
        self.assertEqual(result["changed_files"], [])
        self.assertEqual(result["files"], ["canvas.js", "main.js", "manifest.json"])
        self.assertEqual(result["manifest"]["id"], "system-board")
        self.assertEqual(result["manifest"]["version"], "0.7.0")

    def test_package_board_missing_points_to_same_package_placement(self):
        board = self.plugins / "system-board"
        before = self.snapshot(self.root)
        with self.assertRaises(ValueError) as caught:
            self.invoke(self.package)
        message = str(caught.exception)
        self.assertIn(str(board.resolve()), message)
        self.assertIn("paoe-core", message)
        self.assertIn("同包", message)
        self.assertIn("system-board", message)
        self.assertIn("不重建", message)
        self.assertFalse(board.exists())
        self.assertEqual(self.snapshot(self.root), before)

    def test_package_board_reads_custom_plugin_directory(self):
        custom = self.vault / "自定 设置/plugins"
        package = custom / "paoe-core"
        package.mkdir(parents=True)
        board = custom / "system-board"
        self.write_board(board, "0.8.0", {"worker.js": b"worker\n"})
        self.write_descriptor(package / "Core/code/paoe")
        # A default-vault plugin must not be mistaken for the package sibling.
        decoy = self.vault / ".obsidian/plugins/system-board"
        self.write_board(decoy, "9.9.9", {"decoy.js": b"decoy\n"})
        before = self.snapshot(self.root)
        result = self.invoke(package)
        self.assertEqual(self.snapshot(self.root), before)
        self.assertEqual(result["plugin_dir"], str(board.resolve()))
        self.assertEqual(result["source"], str(board.resolve()))
        self.assertEqual(result["manifest"]["version"], "0.8.0")
        self.assertNotIn("decoy.js", result["files"])
        self.assertFalse(result["enabled"])
        self.assertIn("Obsidian", result["enable_hint"])
        # A stale opt-in from a different settings directory is irrelevant.
        (self.vault / ".obsidian/community-plugins.json").write_text(
            '["system-board"]', encoding="utf8")
        self.assertFalse(self.invoke(package)["enabled"])
        (custom.parent / "community-plugins.json").write_text(
            '["system-board"]', encoding="utf8")
        result = self.invoke(package)
        self.assertTrue(result["enabled"])
        self.assertIsNone(result["enable_hint"])
        self.assertEqual(result["plugin_dir"], str(board.resolve()))
        self.assertTrue((decoy / "manifest.json").is_file())

    def test_source_tree_install_board_keeps_install_and_restore(self):
        release = self.root / "unpacked"
        source = release / "Core/obsidian/system-board"
        source.mkdir(parents=True)
        (source / "runtime.txt").write_text(
            "manifest.json\nmain.js\nstyle.css\n", encoding="utf8")
        (source / "manifest.json").write_text(json.dumps({
            "id": "system-board",
            "name": "PAOE System 画板",
            "version": "0.7.0",
        }), encoding="utf8")
        (source / "main.js").write_text("module.exports=2;\n", encoding="utf8")
        (source / "style.css").write_text("body{}\n", encoding="utf8")
        plugin = self.vault / ".obsidian/plugins/system-board"
        plugin.mkdir(parents=True)
        private = plugin / "layout.json"
        private.write_bytes(b'{"private":"layout"}')

        result = self.invoke(release)
        self.assertEqual(result["action"], "installed")
        self.assertTrue(result["placed"])
        self.assertFalse(result["enabled"])
        self.assertEqual(result["plugin_dir"], str(plugin.resolve()))
        self.assertEqual(result["files"], ["main.js", "manifest.json", "style.css"])
        self.assertEqual((plugin / "main.js").read_text("utf8"), "module.exports=2;\n")
        self.assertEqual(private.read_bytes(), b'{"private":"layout"}')
        self.assertTrue(Path(result["backup"]).is_dir())
        self.assertFalse((self.vault / ".obsidian/community-plugins.json").exists())

        # Restore keeps working when the command is invoked from the package.
        restored = self.invoke(self.package, restore=Path(result["backup"]))
        self.assertEqual(restored["action"], "rolled_back")
        self.assertFalse((plugin / "main.js").exists())
        self.assertFalse((plugin / "manifest.json").exists())
        self.assertFalse((plugin / "style.css").exists())
        self.assertEqual(private.read_bytes(), b'{"private":"layout"}')


if __name__ == "__main__":
    unittest.main(verbosity=2)
