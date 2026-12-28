"""A fresh computer does not have a prior installation, a fake team or an open board."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "code/paoe/scripts"
sys.path.insert(0, str(SCRIPTS))
from paos_guidance import installed_guide
from paos_installation import effective_system_root, load_installation_descriptor
from paos_rules_sync import RulesSync
from paos_context_search import _system_collection


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.workspace = self.root / "个人资料 甲"
        self.system = self.workspace / "System"
        self.install = self.root / "单独设置/installation.json"

    def cli(self, *args):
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
            env={k: v for k, v in os.environ.items() if not k.startswith(("PAOE_", "PAOS_"))},
        )
        self.assertEqual(run.returncode, 0, (args, run.stderr, run.stdout))
        return json.loads(run.stdout)

    def test_intake_search_includes_the_original_and_excludes_matching_topic_and_hidden_notes(self):
        self.cli('install','workspace',self.workspace)
        root = self.workspace/'EXM'
        for rel in ('Topics/同题.md','Intake/深读.md','Intake/.trash/旧稿.md'):
            path = root/rel
            path.parent.mkdir(exist_ok=True,parents=True)
            path.write_text('# 佳作\n\n## 现场\n\n同题镜头的来源。',encoding='utf8')
        original = (root/'Intake/深读.md').as_posix()
        for query in (['--exact','同题镜头'],['同题镜头']):
            with self.subTest(query=query):
                rows = self.cli('context','memory','--view','intake',*query)['results']
                self.assertEqual([row['file'] for row in rows],[original])
                self.assertEqual(rows[0]['heading'],'现场')
                self.assertEqual(rows[0]['excerpt'],'同题镜头的来源。')
        self.assertEqual(len(self.cli('context','memory','--exact','同题镜头')['results']),2)
        (root/'Intake/深读.md').unlink()
        self.assertEqual(self.cli('context','memory','--view','intake','同题镜头')['results'],[])

    def test_separate_install_and_original_note_survive_reopening(self):
        selected = self.cli("install", "detect", "--use", "opencode", "dsh")
        self.assertEqual(set(selected["hosts"]), {"opencode", "dsh"})
        self.assertFalse(self.install.exists())
        self.assertEqual(self.cli("install", "workspace", self.workspace)["action"], "created")
        descriptor = load_installation_descriptor(self.install)
        self.assertEqual(effective_system_root(descriptor), self.system)
        self.assertEqual(Path(_system_collection(descriptor)[2]), self.system)
        with patch.dict(os.environ, PAOS_INSTALLATION_FILE=str(self.install)):
            self.assertEqual(installed_guide(), self.system / "Guide")
        self.assertEqual(RulesSync(self.install).templates, self.system / "Project-Template")
        self.assertFalse((self.system / "Core").exists())
        self.assertFalse((self.system / ".obsidian").exists())
        self.assertTrue((self.workspace / "EXM/总览.base").is_file())
        (self.workspace / "EXM/Topics/test.md").write_text("# 新库\n\n第一段经历", encoding="utf-8")
        self.assertEqual(
            self.cli("context", "memory", "经历")["results"][0]["excerpt"], "第一段经历"
        )
        self.assertEqual(list(self.system.rglob("*.py")), [])
        project = self.workspace / "Projects/1001"
        project.mkdir()
        self.cli("project", "register", "1001", "--root", project, "--coordinator", "S001")
        self.cli("workstation", "init", "1001", "S001")
        home = project / "Workstations/S001"
        self.assertIn(self.system.name, (home / "ENTRY.md").read_text("utf-8-sig"))
        self.assertEqual(
            self.cli(
                "task",
                "new",
                "S001",
                "--title",
                "校对",
                "--next",
                "核标题",
                "--quote",
                "正文要能跨版本续上",
            )["task_id"],
            "T1",
        )
        self.cli("task", "log", "S001", "T1", "--body", "沿原件接回", "--next", "下一位核对")
        self.assertEqual(self.cli("task", "resume", "S001", "T1")["plan"], "下一位核对")
        # A rerun of the installation must not write over live notes.
        (self.system / "记忆.md").write_text("私人的总览", encoding="utf-8")
        self.assertEqual(self.cli("install", "workspace", self.workspace)["action"], "reused")
        self.assertEqual((self.system / "记忆.md").read_text("utf-8"), "私人的总览")
        self.assertIn("正文要能跨版本续上", (home / "TODO.md").read_text("utf-8-sig"))
        placement = self.cli("install", "board")
        self.assertTrue(placement["placed"])
        self.assertFalse(placement["enabled"])
        self.assertTrue((Path(placement["plugin_dir"]) / "methods.mjs").exists())
        self.assertFalse((self.system / ".obsidian/community-plugins.json").exists())
        self.assertEqual(
            self.cli("install", "board", "--restore", placement["backup"])["action"], "rolled_back"
        )
        self.assertIn("沿原件接回", self.cli("task", "resume", "S001", "T1")["text"])

    def test_opencode_first_run_uses_native_service_location_without_secrets(self):
        from paos_setup import opencode_service

        state = self.root / "native state"
        native = state / "opencode/service.json"
        native.parent.mkdir(parents=True)
        url = "http://127.0.0.1:43026"
        with patch.dict(os.environ, XDG_STATE_HOME=str(state)):
            native.write_text(json.dumps({"url": url, "password": "not-visible"}), "utf8")
            self.assertEqual(opencode_service(self.install), {"url": url, "auth_file": str(native)})
            native.write_text("{}", "utf8")
            self.assertEqual(opencode_service(self.install), {})
            profile = self.install.parent / "runtimes/opencode/RUNTIME.json"
            profile.parent.mkdir(parents=True)
            selected = {"url": url, "auth_file": str(self.root / "user chosen.json")}
            profile.write_text(json.dumps(selected), "utf8")
            self.assertEqual(opencode_service(self.install), selected)

    def test_report_does_not_publish_contact_secrets_or_change_a_stop(self):
        self.cli("install", "workspace", self.workspace)
        stop = self.root / "STOP"
        stop.touch()
        targets = {
            "S001": {
                "runtime": "opencode",
                "session_id": "a-private-identifier",
                "auth_file": "private-location",
                "stop_file": str(stop),
            }
        }
        file = self.workspace / "Data/contact/native-targets.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(targets), encoding="utf-8")
        result = self.cli("install", "detect", "--use", "opencode")
        self.assertEqual(result["hosts"]["opencode"]["contacts"], [dict(home="S001", stopped=True)])
        self.assertNotIn("private", json.dumps(result["hosts"]["opencode"]["contacts"]))
        self.assertTrue(stop.exists())
