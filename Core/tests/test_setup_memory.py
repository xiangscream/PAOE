"""Reconnecting an old vault seeds only a missing memory note from real registrations."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

SCRIPTS = Path(__file__).resolve().parents[1] / "code/paoe/scripts"
sys.path.insert(0, str(SCRIPTS))
import paos_setup  # noqa: E402


class ReconnectMemory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.vault = self.root / "machine/旧库"
        self.vault.parent.mkdir(parents=True)
        self.vault.mkdir()
        self.data = self.root / "data root"
        self.data.mkdir()
        self.install = self.root / "portable/settings/installation.json"
        self.install.parent.mkdir(parents=True)
        self.lib_config = self.root / "config store/library-roots.json"
        self.lib_config.parent.mkdir(parents=True)
        self.source = self.vault / "Core/code/personal-agent-os"
        self.source.mkdir(parents=True)
        (self.vault / "HOME.md").write_bytes(b"# Old Home\r\n\r\nkeep\r\n")
        guide = self.vault / "Guide"
        guide.mkdir()
        (guide / "legacy.md").write_bytes(b"# Legacy guide\r\n")
        self._write_descriptor()

    def _write_descriptor(self, extra: dict | None = None):
        payload = {
            "schema": "paos-installation/v1",
            "source_root": self.source.as_posix(),
            "data_root": self.data.as_posix(),
            "library_roots_config": self.lib_config.as_posix(),
        }
        if extra:
            payload.update(extra)
        self.install.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _files(self) -> dict[str, bytes]:
        return {
            path.relative_to(self.vault).as_posix(): path.read_bytes()
            for path in self.vault.rglob("*")
            if path.is_file()
        }

    def _register_experience(self, root: Path) -> Path:
        root.mkdir(parents=True)
        (root / "HOME.md").write_text("# 共同经历\n", encoding="utf-8")
        (root / "总览.base").write_text("views: []\n", encoding="utf-8")
        registry = self.data / "project-registry/projects"
        registry.mkdir(parents=True, exist_ok=True)
        record = {
            "schema": "paos-project-registry/v1",
            "id": "3005",
            "root_path": root.as_posix(),
            "homes": ["S001"],
            "coordinator_home_id": "S001",
        }
        (registry / "3005.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return root

    def _write_library_config(self, workflow: Path, skill: Path) -> None:
        payload = {
            "schema": "paos-library-roots/v1",
            "workflow_root": workflow.as_posix(),
            "skill_root": skill.as_posix(),
            "tool_catalog": "",
            "registered_at": "2025-12-26T00:00:00Z",
        }
        self.lib_config.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _register_libraries(self, root: Path) -> tuple[Path, Path, Path]:
        workflow = root / "flow-arbitrary"
        skill = root / "skill-arbitrary"
        workflow.mkdir(parents=True)
        skill.mkdir(parents=True)
        (root / "INDEX.md").write_text("# 方法库\n", encoding="utf-8")
        (workflow / "CATALOG.md").write_text("# 工作流\n", encoding="utf-8")
        (skill / "CATALOG.md").write_text("# 技能\n", encoding="utf-8")
        self._write_library_config(workflow, skill)
        return root, workflow, skill

    def _prefix(self, root: Path) -> str:
        return "obsidian://open?path=" + quote(root.resolve().as_posix() + "/", safe="")

    def test_old_vault_gets_only_missing_memory_note_pointing_at_registered_origins(self):
        before = self._files()
        experience = self._register_experience(self.root / "elsewhere/经历原件")
        libraries, workflow, skill = self._register_libraries(self.root / "elsewhere/方法总藏")
        decoy_exm = self.vault.parent / "EXM"
        decoy_libraries = self.vault.parent / "Libraries"
        decoy_exm.mkdir()
        decoy_libraries.mkdir()
        (decoy_exm / "HOME.md").write_text("# decoy\n", encoding="utf-8")
        (decoy_libraries / "INDEX.md").write_text("# decoy\n", encoding="utf-8")

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "reconnected")
        after = self._files()
        self.assertEqual(set(after), set(before) | {"记忆.md"})
        for name, raw in before.items():
            self.assertEqual(after[name], raw)
        text = (self.vault / "记忆.md").read_text(encoding="utf-8")
        experience_prefix = self._prefix(experience)
        self.assertEqual(text.count(experience_prefix), 1)
        self.assertNotIn(".base", text)
        self.assertIn(experience_prefix + "HOME.md", text)
        self.assertIn(self._prefix(libraries) + "INDEX.md", text)
        self.assertIn(
            "obsidian://open?path=" + quote((workflow / "CATALOG.md").as_posix(), safe=""), text
        )
        self.assertIn(
            "obsidian://open?path=" + quote((skill / "CATALOG.md").as_posix(), safe=""), text
        )
        self.assertNotIn("vault=EXM", text)
        self.assertNotIn("vault=Libraries", text)
        self.assertNotIn(self._prefix(decoy_exm), text)
        self.assertNotIn(self._prefix(decoy_libraries), text)

    def test_unregistered_old_origins_do_not_guess_siblings_or_block_connect(self):
        decoy_exm = self.vault.parent / "EXM"
        decoy_libraries = self.vault.parent / "Libraries"
        decoy_exm.mkdir()
        decoy_libraries.mkdir()
        (decoy_exm / "HOME.md").write_text("# decoy\n", encoding="utf-8")
        (decoy_libraries / "INDEX.md").write_text("# decoy\n", encoding="utf-8")
        before = self._files()

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "reconnected")
        after = self._files()
        self.assertEqual(set(after), set(before) | {"记忆.md"})
        for name, raw in before.items():
            self.assertEqual(after[name], raw)
        text = (self.vault / "记忆.md").read_text(encoding="utf-8")
        self.assertEqual(text, (paos_setup.RELEASE / "记忆.md").read_text(encoding="utf-8"))
        self.assertNotIn("obsidian://open?path=", text)
        self.assertNotIn(self._prefix(decoy_exm), text)
        self.assertNotIn(self._prefix(decoy_libraries), text)

    def test_missing_one_registration_leaves_only_that_link_unresolved(self):
        experience = self._register_experience(self.root / "elsewhere/经历原件")
        decoy_libraries = self.vault.parent / "Libraries"
        decoy_libraries.mkdir()
        (decoy_libraries / "INDEX.md").write_text("# decoy\n", encoding="utf-8")

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        text = (self.vault / "记忆.md").read_text(encoding="utf-8")
        self.assertIn(self._prefix(experience), text)
        self.assertIn("obsidian://open?vault=Libraries&file=INDEX.md", text)
        self.assertIn(
            "obsidian://open?vault=Libraries&file=workflow%2FCATALOG.md", text
        )
        self.assertIn("obsidian://open?vault=Libraries&file=skill%2FCATALOG.md", text)
        self.assertNotIn(self._prefix(decoy_libraries), text)

    def test_libraries_without_common_parent_resolve_only_registered_catalogs(self):
        workflow = self.root / "first-place/flow-root"
        skill = self.root / "second-place/skill-root"
        workflow.mkdir(parents=True)
        skill.mkdir(parents=True)
        (workflow / "CATALOG.md").write_text("# workflow\n", encoding="utf-8")
        (skill / "CATALOG.md").write_text("# skill\n", encoding="utf-8")
        self._write_library_config(workflow, skill)
        decoy_libraries = self.vault.parent / "Libraries"
        decoy_libraries.mkdir()
        (decoy_libraries / "INDEX.md").write_text("# decoy\n", encoding="utf-8")

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        text = (self.vault / "记忆.md").read_text(encoding="utf-8")
        self.assertIn(
            "obsidian://open?path=" + quote((workflow / "CATALOG.md").as_posix(), safe=""), text
        )
        self.assertIn(
            "obsidian://open?path=" + quote((skill / "CATALOG.md").as_posix(), safe=""), text
        )
        self.assertIn("obsidian://open?vault=Libraries&file=INDEX.md", text)
        self.assertNotIn(self._prefix(decoy_libraries), text)

    def test_existing_memory_page_is_preserved_byte_for_byte(self):
        self._register_experience(self.root / "elsewhere/经历原件")
        self._register_libraries(self.root / "elsewhere/方法总藏")
        handwritten = (
            b"# \xe6\x88\x91\xe7\x9a\x84\xe6\x89\x8b\xe5\x86\x99\xe8\xae\xb0\xe5\xbf\x86\r\n\r\n"
            b"keep this page exactly"
        )
        (self.vault / "记忆.md").write_bytes(handwritten)
        before = self._files()

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "reconnected")
        self.assertEqual(self._files(), before)
        self.assertEqual((self.vault / "记忆.md").read_bytes(), handwritten)

    def test_reentry_creates_once_and_preserves_later_hand_edits(self):
        self._register_experience(self.root / "elsewhere/经历原件")
        self._register_libraries(self.root / "elsewhere/方法总藏")

        first = paos_setup.connect_vault(self.install, self.vault, None)
        self.assertTrue(first["ok"])
        created = (self.vault / "记忆.md").read_bytes()

        second = paos_setup.connect_vault(self.install, self.vault, None)
        self.assertTrue(second["ok"])
        self.assertEqual(second["action"], "reconnected")
        self.assertEqual((self.vault / "记忆.md").read_bytes(), created)

        edited = b"# Later hand edit\n\nDo not overwrite.\n"
        (self.vault / "记忆.md").write_bytes(edited)
        before = self._files()
        third = paos_setup.connect_vault(self.install, self.vault, None)
        self.assertTrue(third["ok"])
        self.assertEqual(self._files(), before)
        self.assertEqual((self.vault / "记忆.md").read_bytes(), edited)

    def test_descriptor_experience_root_is_used_when_project_3005_is_absent(self):
        experience = self.root / "elsewhere/direct-experience"
        experience.mkdir(parents=True)
        (experience / "HOME.md").write_text("# direct\n", encoding="utf-8")
        (experience / "总览.base").write_text("views: []\n", encoding="utf-8")
        self._write_descriptor({"experience_root": experience.as_posix()})

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        text = (self.vault / "记忆.md").read_text(encoding="utf-8")
        self.assertIn(self._prefix(experience) + "HOME.md", text)
        self.assertIn("obsidian://open?vault=Libraries&file=INDEX.md", text)


class DesktopWorkspaceSetup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.workspace = self.root / "fresh workspace"
        self.install = self.root / "settings/installation.json"

    def test_fresh_workspace_keeps_ordinary_notes_without_obsidian_base(self):
        result = paos_setup.create_workspace(self.install, self.workspace)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "created")
        system, library = self.workspace / "System", self.workspace / "Libraries"
        memory, data = self.workspace / "EXM", self.workspace / "Data"
        self.assertTrue((system / "HOME.md").is_file())
        self.assertTrue((system / "记忆.md").is_file())
        self.assertTrue((system / "Guide").is_dir())
        self.assertEqual((memory / "HOME.md").read_text(encoding="utf-8"), "# 共同经历\n")
        self.assertFalse(list(self.workspace.rglob("总览.base")))
        # New workspaces have only the Markdown entry. Check the actual generated URL.
        notes = (system / "记忆.md").read_text(encoding="utf-8")
        self.assertNotIn(".base", notes)
        self.assertIn("obsidian://open?path=" + quote(memory.as_posix() + "/", safe="") + "HOME.md", notes)
        for name in ("Topics", "Projects", "Daily", "Sessions", "Materials", "Background", "心得"):
            self.assertTrue((memory / name).is_dir())
        self.assertTrue((library / "INDEX.md").is_file())
        self.assertTrue((library / "workflow/CATALOG.md").is_file())
        self.assertTrue((library / "skill/CATALOG.md").is_file())
        self.assertTrue((self.workspace / "Projects").is_dir())
        self.assertTrue((data / "library-roots.json").is_file())
        self.assertTrue(self.install.is_file())
        launcher = paos_setup.write_launcher(self.install)
        self.assertIn("paos.py", launcher.read_text(encoding="utf-8"))
        self.assertEqual(self.workspace.name, "fresh workspace")

    def test_setup_cli_removes_legacy_obsidian_and_board_commands(self):
        parser = argparse.ArgumentParser()
        commands = parser.add_subparsers(dest="install_command", required=True)
        paos_setup.add_setup_commands(commands)

        self.assertEqual(parser.parse_args(["detect"]).install_command, "detect")
        for removed in ("obsidian", "board"):
            with self.subTest(command=removed), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    parser.parse_args([removed])
            with self.assertRaises(ValueError):
                paos_setup.execute_setup(
                    argparse.Namespace(install_command=removed), self.install
                )


if __name__ == "__main__":
    unittest.main()
