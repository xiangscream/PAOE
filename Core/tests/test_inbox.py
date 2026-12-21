"""Exercise real CLI reads, cutover and rollback with no live send or wake."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_mail_claim as local
import test_mail_installation_scope as cross
import paos_inbox as inbox
from paos_inbox_migrate import migrate
from paos_notice import read_notice, list_notices, create_notice
from paos_mail import read_mail


class RecipientMigration(local.MailClaimTests):
    def setUp(self):
        super().setUp()
        self.home = self.project_root / "Workstations/S032"
        self.db = self.data / "recipient.sqlite3"
        migrate(self.home, self.db, "apply")

    def test_interrupted_cutover_and_new_read_state_rollback(self):
        home, db = self.home, self.db
        migrate(home, db, "rollback")
        mail = home / "mailbox/claim-source-001.md"
        body = mail.read_bytes()
        with patch.object(Path, "unlink", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                migrate(home, db, "apply")
        self.assertTrue(mail.is_file())
        migrate(home, db, "apply")
        self.assertFalse(mail.exists())
        self.assertEqual(inbox.read(mail)[0], body)
        self._cli("mail", "claim", "1001", "S032", "claim-source-001")
        new = create_notice(home_path=home, home_kind="project_agent", project_id="1001",
                            home_id="S032", source_kind="mail", source_ref="missing-body", summary="old")
        self.assertFalse(list((home / "notices").glob("*.md")))
        migrate(home, db, "rollback")
        self.assertEqual(mail.read_bytes(), body)
        self.assertFalse(read_notice(home, new["notice_id"])["read"])
        original = next(n for n in list_notices(home)["items"] if n["source_ref"] == "claim-source-001")
        self.assertTrue(read_notice(home, original["notice_id"])["claimed"])

    def test_offline_store_does_not_recreate_vault_mail(self):
        self.db.rename(self.db.with_suffix(".offline"))
        with self.assertRaises(inbox.sqlite3.OperationalError):
            read_mail(self.project_root, "S032", "claim-source-001")
        self.assertFalse(self.db.exists())
        self.assertFalse(list((self.home / "mailbox").glob("*.md")))

    def test_close_and_repeat_cannot_regenerate_inputs(self):
        self._cli("mail", "claim", "1001", "S032", "claim-source-001")
        (self.project_root / "done.md").write_text("delivery")
        completed = self._cli("mail", "result", "1001", "S032", "claim-source-001",
                              "--artifact-ref", "done.md", "--result", "done", "--close-task")
        self.assertTrue(completed["cleanup"]["complete"], completed["cleanup"])
        for action in ("apply", "rollback"):
            migrate(self.home, self.db, action)
            status = self._cli("attention", "source-status", "1001", "S032",
                               "--source-kind", "mail", "--source-ref", "claim-source-001")
            self.assertEqual(status["state"], "deleted")
            local.send_mail_source(root=self.project_root, project=self.project,
                subject="需要接手", body="原信正文", recipients=["S032"],
                sender_kind="agent", sender_id="S010", message_id="claim-source-001",
                request_activation=False)
            self.assertFalse(inbox.exists(self.home / "mailbox/claim-source-001.md"))
            self.assertEqual(list_notices(self.home)["count"], 0)


    def test_old_todo_locators_and_shared_input_protection(self):
        from paos_context import read_context
        from paos_input_cleanup import delete_input
        from paos_attention_service import resolve_home_by_registry
        ref = resolve_home_by_registry("S032", installation_file=str(self.install))
        path = self.home / "mailbox/claim-source-001.md"
        task = self._cli("mail", "claim", "1001", "S032", "claim-source-001")["task_id"]
        todo = self.home / "TODO.md"
        data = local.parse_todo(todo.read_text(encoding="utf8"))
        other = next(t for t in data["tasks"] if t["id"] == "T-EXIST")
        other["source_refs"] = [str(path)]
        local.write_todo(todo, local.render_todo(
            home_kind="project_agent", home_id="S032", project_id="1001",
            tasks=data["tasks"], **data["current"]))
        for source in (str(path), path.relative_to(self.project_root).as_posix(), "mail:claim-source-001"):
            documents = read_context(ref, staff_number="S032", sources=[source])["documents"]
            self.assertTrue(any("原信正文" in d["body"] for d in documents if d["kind"] == "input"))
        outcome = delete_input(ref, message_id="claim-source-001", preserved_ref="TODO.md")
        self.assertEqual(outcome["state"], "active_dependency")
        self.assertEqual(set(outcome["tasks"]), {task, "T-EXIST"})

    def test_bridge_read_handle_and_history(self):
        mid = "dot-re-example"
        local.send_mail_source(root=self.project_root, project=self.project,
            subject="relay", body="reply", recipients=["S032"],
            sender_kind="agent", sender_id="S010", message_id=mid, request_activation=False)
        station = ("1001", "S032")
        self.assertIn(mid, {i["message_id"] for i in self._cli("mail", "list", *station)["items"]})
        self.assertFalse(self._cli("mail", "read", *station, mid)["notice"]["claimed"])
        claim = self._cli("mail", "claim", *station, mid)["notice"]
        task = claim["claim_task_ref"]
        self.assertTrue(claim["claim_task_auto_created"])
        self._cli("attention", "handle", *station, claim["notice_id"],
                  "--resolution", "answer", "--action-ref", task)
        self.assertTrue(self._cli("attention", "show", *station)["ok"])
        history = str(self.base / "history")
        self._cli("attention", "archive-input", *station, "--message-id", mid, "--history-root", history)
        result = self._cli("attention", "history-read", "--history-root", history,
                           "--agent-id", "S032", "--message-id", mid)
        n = result["notice"]
        self.assertTrue(n["read"] and n["claim_task_auto_created"])
        self.assertEqual((n["action_ref"], n["resolution"], n["state"]), (task, "answer", "handled"))

    def test_nonmail_does_not_create_mail_or_infer_read(self):
        args = dict(home_path=self.home, home_kind="project_agent", project_id="1001",
                    home_id="S032", source_kind="cat", source_ref="room/one", summary="read")
        item = create_notice(**args)
        self.assertFalse(create_notice(**args)["created"])
        for action in ("apply", "rollback"):
            migrate(self.home, self.db, action)
            n = read_notice(self.home, item["notice_id"])
            self.assertFalse(n["read"] or n["claimed"])
            self.assertEqual(n["source_kind"], "cat")
            self.assertEqual(len(inbox.children(self.home / "mailbox", "*.md")), 1)


    def test_directory_guide_stays_and_unidentified_documents_block_cutover(self):
        home = self.home
        migrate(home, self.db, "rollback")
        readme = home / "mailbox/README.md"
        readme.write_text("# Home links", encoding="utf8")
        draft = home / "mailbox/draft.md"
        draft.write_text("review me", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Unidentified"):
            migrate(home, self.db, "apply")
        self.assertFalse((home / inbox.MARKER).exists())
        draft.rename(home / "draft.md")
        self.assertEqual(migrate(home, self.db, "apply")["mail"], 1)
        self.assertEqual(readme.read_text(encoding="utf8"), "# Home links")
        self.assertEqual([p.name for p in inbox.children(home / "mailbox", "*.md")],
                         ["claim-source-001.md"])
        migrate(home, self.db, "rollback")
        self.assertEqual(readme.read_text(encoding="utf8"), "# Home links")


class InstalledLauncher(unittest.TestCase):
    def test_cli_loads_sibling_modules_when_run_by_absolute_path(self):
        # The installed shim uses run_path. Calling the script directly would
        # add its directory to sys.path and hide early imports in paos.py.
        entry = local.SCRIPTS / "paos.py"
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", "-c",
                 "import runpy, sys; runpy.run_path(sys.argv.pop(1), run_name='__main__')",
                 str(entry), "--help"],
                cwd=cwd, text=True, encoding="utf8", capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage: paos", result.stdout)


class CrossHome(unittest.TestCase):
    def test_notify_and_rollback_post_switch_mail(self):
        fixture = cross.MailInstallationScopeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        b = fixture.explicit
        homes = {h: b["homes"][h] for h in ("S020", "rooter-001")}
        for h, home in homes.items():
            migrate(home, b["data"] / (h + ".sqlite3"), "apply")
        fixture.send()
        fixture.send()
        result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(local.SCRIPTS / "paos.py"),
                                 "--installation-file", str(b["install"]), "--json",
                                 "mail", "read", "rooter", "rooter-001", "scope-001"],
                                text=True, capture_output=True, encoding="utf8")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        letter = json.loads(result.stdout)
        self.assertIn("Only installation B", letter["markdown"])
        self.assertEqual(letter["home"]["home_kind"], "rooter")
        self.assertFalse(letter["notice"]["read"])
        self.assertFalse(Path(letter["path"]).exists())
        result = subprocess.run([sys.executable, "-X", "utf8", str(local.SCRIPTS / "paos.py"),
                                 "--installation-file", str(b["install"]), "--json",
                                 "agent", "notify", "1001", "--mail", "scope-001"],
                                text=True, capture_output=True, encoding="utf8")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertFalse(json.loads(result.stdout).get("runtime_wake_performed"))
        for h, home in homes.items():
            self.assertFalse(list((home / "mailbox").glob("*.md")))
            self.assertFalse(list((home / "notices").glob("*.md")))
            notice, = list_notices(home)["items"]
            self.assertTrue(notice["activation_requested_at"])
            migrate(home, b["data"] / (h + ".sqlite3"), "rollback")
            self.assertIn("Only installation B", (home / "mailbox/scope-001.md").read_text("utf8"))
            self.assertEqual(list_notices(home)["count"], 1)
