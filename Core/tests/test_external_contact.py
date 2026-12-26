"""External Contact uses durable Mail and the same reminder as the official CLI."""

import contextlib
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import runpy
from unittest import TestCase
from unittest.mock import patch

import test_history_archive as fixtures

import paos
from paos_attention_service import resolve_home_by_registry
from paos_notice import handle_notice, request_notice_activation
from paos_wake_delivery import read_deliveries
from paos_workstation import ensure_contact_package, refresh_generated_contact_py
from runtime_injection import InjectionUncertain


class ExternalContactTests(TestCase):
    def setUp(self):
        self.f = fixtures.HistoryArchiveTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.root.joinpath("numbers.json").write_text("{}", encoding="utf-8")
        self.sid = "3002-s002"
        self.home = self.f.vault / "Workstations" / self.sid
        self.body = self.f.root / "original.md"
        self.body.write_text("Original external input", encoding="utf-8")
        self.auth = self.f.data / "contact" / "external-callers.json"
        self.auth.parent.mkdir()
        self.set_grant()
        self.env = patch.dict(os.environ, {
            "PAOS_INSTALLATION_FILE": str(self.f.install),
            "PAOS_EXTERNAL_TOKEN": "isolated-token",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.f.call("wake", "bind", "3002", self.sid, "--driver", "opencode",
                    "--native-session-id", "isolated-session")
        self.f.call("wake", "bind", "rooter", "rooter-001", "--driver", "opencode",
                    "--native-session-id", "isolated-rooter-session")
        self.contact = self.make_contact(self.sid)
        self.rooter_contact = self.make_contact("rooter-001")

    def set_grant(self, actions=("send", "notify", "remind"), targets=None):
        self.auth.write_text(json.dumps({
            "schema": "paos-external-grants/v1",
            "grants": [{
                "caller_id": "bridge", "grant_id": "bridge-test",
                "token_sha256": sha256(b"isolated-token").hexdigest(),
                "targets": targets or [f"project:3002/{self.sid}", "rooter:rooter-001"],
                "actions": list(actions),
            }],
        }), encoding="utf-8")

    def make_contact(self, sid):
        ref = resolve_home_by_registry(sid, installation_file=str(self.f.install))
        home_path = Path(ref["home_path"])
        ensure_contact_package(home_path=home_path, home_kind=ref["home_kind"],
                               home_id=sid, project_id=ref["project_id"],
                               installation_file=str(self.f.install))
        return runpy.run_path(str(home_path / "contact.py"))["main"]

    def call(self, args, *, main=None, status=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = (main or self.contact)(args)
        self.assertEqual(code, status, out.getvalue())
        return json.loads(out.getvalue())

    def send(self, mid, *flags, status=0, main=None):
        return self.call(["send", "--caller", "bridge", "--message-id", mid,
                          "--body-file", str(self.body), *flags], status=status, main=main)

    def notify(self, mid, *flags, status=0):
        return self.call(["notify", "--caller", "bridge", "--message-id", mid, *flags], status=status)

    def test_send_and_notify_reuse_the_same_mail_request_in_all_orders(self):
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as sender, \
                patch("paos_cli_wake.native_inject", side_effect=AssertionError("duplicate wake")):
            for first in ("send", "notify"):
                if first == "notify":
                    self.send(first)
                    original = self.notify(first, "--remind")["result"]
                else:
                    original = self.send(first, "--remind")["result"]
                mid = original["message_id"]
                first_remind = original["remind"]
                self.assertEqual(first_remind["state"], "submitted")
                self.assertRegex(first_remind["request_id"], r"^[0-9a-f]{32}$")
                for result in (self.send(first, "--remind")["result"],
                               self.notify(first, "--remind")["result"]):
                    self.assertEqual(result["remind"]["request_id"], first_remind["request_id"])
                    self.assertTrue(result["remind"]["replayed"])
                manual = self.f.call("wake", "trigger", "3002", self.sid, "--source-id", f"mail:{mid}")[1]
                self.assertEqual(manual["request_id"], first_remind["request_id"])
                self.assertEqual(len(list(self.home.glob(f"mailbox/{mid}.md"))), 1)
                self.assertIn("Original external input", (self.home / "mailbox" / f"{mid}.md").read_text(encoding="utf-8"))
        self.assertEqual(sender.call_count, 2)
        self.assertEqual(len(list(self.home.glob("notices/*.md"))), 2)

    def test_unauthorized_caller_target_or_remind_never_writes_or_sends(self):
        with patch("paos_wake_delivery.inject") as sender:
            with patch.dict(os.environ, PAOS_EXTERNAL_TOKEN="wrong"):
                self.assertEqual(self.send("no-token", "--remind", status=2)["error_code"],
                                 "external_token_invalid")
            self.set_grant(targets=["rooter:rooter-001"])
            self.assertEqual(self.send("wrong-home", "--remind", status=2)["error_code"],
                             "external_target_forbidden")
            self.set_grant(actions=("send", "notify"))
            self.assertEqual(self.send("no-remind", "--remind", status=2)["error_code"],
                             "external_action_forbidden")
            self.assertEqual(self.call(["notify", "--message-id", "bad", "--remind"], status=2)["error"],
                             "external_caller_required")
            sender.assert_not_called()
        self.assertEqual(list((self.home / "mailbox").iterdir()), [])
        self.assertEqual(list((self.home / "notices").iterdir()), [])
        self.assertEqual(read_deliveries(self.f.data, self.sid), [])
        self.assertFalse(self.auth.with_name("external-rate.json").exists())

    def test_plain_send_and_notify_preserve_existing_durable_behavior(self):
        with patch("paos_wake_delivery.inject") as sender:
            result = self.send("durable-only")["result"]
            self.assertEqual(result["mail_state"], "delivered")
            self.assertEqual(result["notice_state"], "pending")
            self.assertNotIn("remind", result)
            self.assertIsNone(self.notify("durable-only")["result"]["remind"])
            sender.assert_not_called()
        self.assertEqual(read_deliveries(self.f.data, self.sid), [])

    def test_uncertain_and_preupgrade_notice_do_not_resend(self):
        historical = self.send("old-mail")["result"]
        request_notice_activation(home_path=self.home, notice_id=historical["notice_id"],
                                  activation_request_id=f"external-remind-{historical['message_id']}")
        with patch("paos_wake_delivery.inject", side_effect=InjectionUncertain("host reply lost")) as sender:
            first = self.send("uncertain", "--remind")["result"]["remind"]
            self.assertEqual(first["state"], "uncertain")
            replay = self.notify("uncertain", "--remind")["result"]["remind"]
            self.assertEqual(replay["request_id"], first["request_id"])
            self.assertEqual(replay["state"], "uncertain")
            self.assertTrue(replay["replayed"])
            previous = self.notify("old-mail", "--remind")["result"]["remind"]
            self.assertEqual(previous["reason"], "historical_reminder")
            self.assertTrue(previous["replayed"])
            sender.assert_called_once()

    def test_handled_notice_suppresses_new_reminder(self):
        saved = self.send("handled")["result"]
        handle_notice(home_path=self.home, notice_id=saved["notice_id"],
                      resolution="already done", action_ref="task:T1")
        with patch("paos_wake_delivery.inject") as sender:
            result = self.send("handled", "--remind")["result"]["remind"]
            self.assertEqual(result["reason"], "wake_source_not_pending")
            sender.assert_not_called()

    def test_rooter_uses_registered_home_and_shared_status(self):
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as sender:
            result = self.send("rooter", "--remind", main=self.rooter_contact)["result"]
        sender.assert_called_once()
        self.assertEqual(result["home"]["home_id"], "rooter-001")
        self.assertTrue((self.f.rooter / "mailbox" / f"{result['message_id']}.md").is_file())
        self.assertEqual(list((self.home / "mailbox").iterdir()), [])
        status = self.f.call("wake", "status", "rooter", "rooter-001",
                             "--request-id", result["remind"]["request_id"])[1]
        self.assertEqual(status["recent_deliveries"][0]["request_id"], result["remind"]["request_id"])

    def test_shared_entry_preserves_grants_and_replay_without_local_script(self):
        from paos_contact_entry import main

        def shared(args):
            return main(["--installation-file", str(self.f.install), "--home", self.sid, *args])

        before = self.call(["status"])
        first = self.send("shared-replay")
        launcher = self.home / "contact.py"
        launcher.unlink()
        self.assertEqual(self.call(["status"], main=shared)["home"], before["home"])
        self.assertEqual(self.send("shared-replay", main=shared)["result"]["message_id"],
                         first["result"]["message_id"])
        self.set_grant(targets=["rooter:rooter-001"])
        denied = self.send("forbidden", main=shared, status=2)
        self.assertEqual(denied["state"], "rejected")
        self.assertFalse(launcher.exists())

    def test_generated_contact_keeps_status_and_prepare_removes_wake(self):
        status = self.call(["status"])
        self.assertEqual(status["home"]["home_id"], self.sid)
        self.assertNotIn("wake", status["capabilities"])
        self.assertEqual(self.call(["status", "--full"])["mode"], "full")
        self.assertEqual(self.call(["prepare"])["performed"], False)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as rejected:
            self.contact(["wake", "--message", "obsolete direct path"])
        self.assertEqual(rejected.exception.code, 2)
        path = self.home / "contact.py"
        path.write_text(path.read_text(encoding="utf-8") + "\n# Owner edited\n", encoding="utf-8")
        current = path.read_bytes()
        outcome = refresh_generated_contact_py(home_path=self.home, home_kind="project_agent",
                                               home_id=self.sid, project_id="3002",
                                               installation_file=str(self.f.install))
        self.assertEqual(outcome["status"], "modified")
        self.assertEqual(path.read_bytes(), current)
