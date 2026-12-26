"""Fresh workspace libraries are generated catalogs; reconnect preserves user drafts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "code/paoe/scripts"
sys.path.insert(0, str(SCRIPTS))
import paos_library  # noqa: E402
import paos_setup  # noqa: E402
from paos_installation import (  # noqa: E402
    load_installation_descriptor,
    resolve_library_roots_path,
    write_installation_descriptor,
)

WORKFLOW_DOC = """---
schema: paos-workflow/v1
id: opening-check
title: Opening Check
description: Review a new request
status: active
---
# Opening Check
"""

SKILL_DOC = """---
schema: paos-skill/v1
id: clean-writing
title: Clean Writing
description: Tighten a work document
tags: writing
version: 1
status: active
---
# Clean Writing
"""


class SetupLibrary(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.vault = self.root / "empty vault"
        self.vault.mkdir()
        self.install = self.root / "portable/settings/installation.json"
        self.install.parent.mkdir(parents=True)

    def cli(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PAOE_", "PAOS_"))}
        run = subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                str(SCRIPTS / "paos.py"),
                "--installation-file",
                str(self.install),
                "--json",
                *map(str, args),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=self.root,
            env=env,
        )
        self.assertEqual(run.returncode, 0, (args, run.stderr, run.stdout))
        return json.loads(run.stdout)

    def _registered_roots(self) -> dict:
        descriptor = load_installation_descriptor(self.install)
        return paos_library.load_library_roots(
            resolve_library_roots_path(installation=descriptor)
        )

    def _old_install(self) -> tuple[Path, Path]:
        """Create an existing workspace with the 0.4.0 library scaffold."""
        vault = self.vault
        (vault / "记忆.md").write_text("# 原记忆页\n", encoding="utf-8")
        source = vault / "Core/code/personal-agent-os"
        source.mkdir(parents=True)
        data = self.root / "old data"
        data.mkdir()
        workspace = self.root / "old workspace"
        workflow, skill = workspace / "Libraries/workflow", workspace / "Libraries/skill"
        paos_library.ensure_workflow_library(workflow)
        paos_library.ensure_skill_library(skill)
        config = self.root / "old config/library-roots.json"
        paos_library.register_library_roots(config, workflow_root=workflow, skill_root=skill)
        write_installation_descriptor(
            self.install,
            source_root=source.as_posix(),
            system_root=vault.as_posix(),
            data_root=data.as_posix(),
            library_roots_config=config.as_posix(),
        )
        return workflow, skill

    def test_new_install_generates_catalogs_and_rebuilds_after_adding_methods(self):
        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "created")
        roots = self._registered_roots()
        workflow = Path(roots["workflow_root"])
        skill = Path(roots["skill_root"])
        marker = paos_library.GENERATED_MARKER
        for root, kind in ((workflow, "workflow"), (skill, "skill")):
            catalog = (root / "CATALOG.md").read_text(encoding="utf-8")
            self.assertIn(marker, catalog)
            saved = json.loads((root / ".paos/catalog.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["schema"], paos_library.CATALOG_SCHEMA)
            self.assertEqual(saved["kind"], kind)
            self.assertEqual(saved["items"], [])
        index = (workflow.parent / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("[[workflow/CATALOG|工作流]]", index)
        self.assertIn("[[skill/CATALOG|技能]]", index)
        self.assertTrue((workflow.parent / "workflow/CATALOG.md").is_file())
        self.assertTrue((workflow.parent / "skill/CATALOG.md").is_file())

        initial = self.cli("library", "search", "not-present")
        self.assertEqual(initial["match_count"], 0)
        self.assertEqual(initial["items"], [])

        for kind, root in (("workflow", workflow), ("skill", skill)):
            receipt = self.cli("library", "catalog", kind, "--root", root)
            self.assertEqual(receipt["schema"], paos_library.CATALOG_SCHEMA)
            self.assertEqual(receipt["kind"], kind)
            self.assertEqual(receipt["items"], [])

        (workflow / "Workflows").mkdir(exist_ok=True)
        (workflow / "Workflows/opening-check.md").write_text(WORKFLOW_DOC, encoding="utf-8")
        skill_dir = skill / "clean-writing"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(SKILL_DOC, encoding="utf-8")

        workflow_receipt = self.cli("library", "catalog", "workflow", "--root", workflow)
        skill_receipt = self.cli("library", "catalog", "skill", "--root", skill)
        self.assertEqual([item["id"] for item in workflow_receipt["items"]], ["opening-check"])
        self.assertEqual([item["id"] for item in skill_receipt["items"]], ["clean-writing"])
        self.assertIn("opening-check", (workflow / "CATALOG.md").read_text(encoding="utf-8"))
        self.assertIn("clean-writing", (skill / "CATALOG.md").read_text(encoding="utf-8"))
        found = paos_library.search_library_resources(roots, "Clean", kind="skill")
        self.assertEqual([item["id"] for item in found["items"]], ["clean-writing"])

    def test_reconnect_converts_only_pristine_placeholder_catalogs(self):
        workflow, skill = self._old_install()
        placeholder = {
            workflow: "# 工作流\n\n[[README|使用说明]]\n",
            skill: "# 技能\n\n[[README|使用说明]]\n",
        }
        for root, text in placeholder.items():
            (root / "CATALOG.md").write_text(text, encoding="utf-8")
        custom_readme = b"# My hand-written homepage\n\nkeep this\n"
        (workflow / "README.md").write_bytes(custom_readme)
        method = workflow / "Workflows/keep-draft.md"
        method.write_text(WORKFLOW_DOC, encoding="utf-8")
        method_bytes = method.read_bytes()

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "reconnected")
        self.assertEqual((workflow / "README.md").read_bytes(), custom_readme)
        self.assertEqual(method.read_bytes(), method_bytes)
        workflow_catalog = (workflow / "CATALOG.md").read_text(encoding="utf-8")
        skill_catalog = (skill / "CATALOG.md").read_text(encoding="utf-8")
        self.assertIn(paos_library.GENERATED_MARKER, workflow_catalog)
        self.assertIn(paos_library.GENERATED_MARKER, skill_catalog)
        self.assertIn("opening-check", workflow_catalog)
        saved = json.loads((workflow / ".paos/catalog.json").read_text(encoding="utf-8"))
        self.assertEqual([item["id"] for item in saved["items"]], ["opening-check"])
        receipt = self.cli("library", "catalog", "skill", "--root", skill)
        self.assertEqual(receipt["kind"], "skill")

    def test_reconnect_preserves_handwritten_catalogs_and_user_directories(self):
        workflow, skill = self._old_install()
        workflow_draft = b"# My workflow index\r\n\r\nKeep every word.\n"
        skill_draft = b"# My skill index\r\n\r\nKeep every word.\n"
        (workflow / "CATALOG.md").write_bytes(workflow_draft)
        (skill / "CATALOG.md").write_bytes(skill_draft)
        extra = workflow / "Workflows/my-draft.md"
        extra.write_text(WORKFLOW_DOC, encoding="utf-8")
        before = {
            path.relative_to(self.root).as_posix(): path.read_bytes()
            for base in (workflow, skill)
            for path in base.rglob("*")
            if path.is_file()
        }

        result = paos_setup.connect_vault(self.install, self.vault, None)

        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "reconnected")
        after = {
            path.relative_to(self.root).as_posix(): path.read_bytes()
            for base in (workflow, skill)
            for path in base.rglob("*")
            if path.is_file()
        }
        self.assertEqual(after, before)
        self.assertEqual((workflow / "CATALOG.md").read_bytes(), workflow_draft)
        self.assertEqual((skill / "CATALOG.md").read_bytes(), skill_draft)
        self.assertFalse((workflow / ".paos/catalog.json").exists())
        self.assertFalse((skill / ".paos/catalog.json").exists())


if __name__ == "__main__":
    unittest.main()
