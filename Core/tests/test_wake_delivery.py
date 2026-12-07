"""Unified reminder receipts on disposable Homes and the local content journal."""

from datetime import datetime, timezone
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/personal-agent-os/scripts"))

import paos
from paos_cat_activation import activate_cat_exchange
from paos_content import db_path
from paos_mint import MintRunner, cat_event
from paos_presence import report
from paos_todo import render_todo
from paos_wake_delivery import deliver, read_deliveries
from runtime_injection import InjectionError, InjectionUncertain
import test_history_archive as fixtures


class WakeDeliveryTests(TestCase):
    def setUp(self):
        self.f = fixtures.HistoryArchiveTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.root.joinpath("numbers.json").write_text("{}", encoding="utf-8")
        self.home = "3002-s002"
        self.session = "native-fixture-one"

    def bind(self, session=None):
        self.f.call("wake", "bind", "3002", self.home, "--driver", "opencode",
                    "--native-session-id", session or self.session)

    def send(self, mid):
        return self.f.call("agent", "send", "3002", "--to", self.home, "--subject", "Fixture mail",
                           "--body", "Original business input", "--message-id", mid, "--remind")[1]

    def test_reservation_is_visible_before_native_call_and_reentry_never_submits(self):
        target = {"runtime": "codex", "session_id": self.session}
        self.assertEqual(read_deliveries(self.f.data, self.home), [])
        self.assertFalse(db_path(self.f.data).exists())

        def native(**args):
            pending, = read_deliveries(self.f.data, self.home, request_id=args["request_id"])
            self.assertEqual((pending["state"], pending["reason"]), ("uncertain", "reserved_before_submit"))
            replay = deliver(self.f.data, self.home, "mail:once", target, "Retry", sender=Mock(side_effect=AssertionError))
            self.assertTrue(replay["replayed"])
            self.assertEqual(replay["request_id"], args["request_id"])
            return {"accepted": True}

        receipt = deliver(self.f.data, self.home, "mail:once", target, "Fixture", sender=native)
        self.assertEqual(receipt["state"], "submitted")
        self.assertEqual(len(read_deliveries(self.f.data, self.home)), 1)

    def test_cli_mail_cat_and_manual_share_outcomes_and_request_lookup(self):
        self.bind()
        case = [
            (InjectionError("busy", code="native_busy"), "not_submitted", "busy"),
            (InjectionUncertain("reply interrupted"), "uncertain", "reply interrupted"),
            (InjectionError("session missing", code="opencode_session_not_found"), "binding_lost", "session_not_found"),
            (None, "submitted", None),
        ]
        verification = {"state": "verified", "agent_id": self.home}
        for number, (error, state, reason) in enumerate(case):
            mid = f"sample-{number}"
            with self.subTest(state=state), \
                    patch.object(paos, "native_inject", side_effect=error,
                                 return_value={"accepted": True}) as native_cli, \
                    patch("paos_wake_delivery.inject", side_effect=error,
                          return_value={"accepted": True}) as native_cat, \
                    patch("paos_cat_activation.verify_cat_exchange", return_value=verification):
                mail, = self.send(mid)["reminders"]
                self.send(mid)
                cat = activate_cat_exchange(root=self.f.vault, project_id="3002", cat_base="http://127.0.0.1:8870",
                                           room_id="room-fixture", exchange_id=mid, installation_path=self.f.install)
                manual = self.f.call("wake", "trigger", "3002", self.home, "--source-id", mid,
                                     "--prompt", "Fixture follow-up")[1]
                replay = self.f.call("wake", "trigger", "3002", self.home, "--source-id", mid,
                                     "--prompt", "Fixture follow-up")[1]
                self.assertTrue(replay["replayed"])
                self.assertEqual(replay["request_id"], manual["request_id"])
                native_cat.assert_called_once()
                for source, previous in ((f"mail:{mid}", mail), (f"cat:room-fixture:{mid}", cat)):
                    replay = self.f.call("wake", "trigger", "3002", self.home, "--source-id", source)[1]
                    self.assertTrue(replay["replayed"])
                    self.assertEqual(replay["request_id"], previous["request_id"])
                    self.assertEqual(replay["state"], previous["state"])
                self.assertEqual(native_cli.call_count, 2)
                for receipt in (mail, cat, manual):
                    self.assertEqual((receipt["state"], receipt.get("reason")), (state, reason))
                    status = self.f.call("wake", "status", "3002", self.home, "--request-id", receipt["request_id"])[1]
                    original, = status["recent_deliveries"]
                    self.assertEqual(original["request_id"], receipt["request_id"])
                    self.assertEqual(original["state"], state)
                original = self.f.vault / "Workstations" / self.home / "mailbox" / (mid + ".md")
                self.assertIn("Original business input", original.read_text(encoding="utf-8"))

    def test_manual_input_reference_requires_an_existing_input_for_this_home(self):
        self.bind()
        saved_mid = "explicit-source"
        self.f.call("agent", "send", "3002", "--to", self.home, "--subject", "Original",
                    "--body", "Retained source", "--message-id", saved_mid)
        with patch.object(paos, "native_inject", return_value={"accepted": True}) as sender:
            missing = self.f.call("wake", "trigger", "3002", self.home,
                                  "--source-id", "mail:does-not-exist", ok=False)[1]
            self.assertFalse(missing["ok"])
            sender.assert_not_called()
            original = self.f.call("wake", "trigger", "3002", self.home,
                                   "--source-id", f"mail:{saved_mid}")[1]
            self.assertEqual(original["reminder_key"], f"mail:{saved_mid}")
            self.assertEqual(original["state"], "submitted")
            sender.assert_called_once()

    def test_wake_status_joins_only_the_original_notice_and_current_binding(self):
        self.bind()
        active = report(self.f.data, self.home, self.session, self.session, "active")
        report(self.f.data, self.home, self.session, self.session, "sleeping", generation=active["generation"])
        with patch.object(paos, "native_inject", return_value={"accepted": True}):
            receipt, = self.send("read-after-wake")["reminders"]

        def status():
            out = self.f.call("wake", "status", "3002", self.home, "--request-id", receipt["request_id"])[1]
            item, = out["recent_deliveries"]
            return item

        self.assertEqual(status()["maintenance"]["owner"], "S034")
        self.assertEqual(status()["acknowledgements"][0]["state"], "unread")
        original = self.f.call("mail", "read", "3002", self.home, "read-after-wake")[1]
        self.assertEqual(status()["acknowledgements"][0]["state"], "unread")
        self.f.call("attention", "read", "3002", self.home, original["notice"]["notice_id"])
        self.assertEqual(status()["acknowledgements"][0]["state"], "read")
        self.assertNotIn("maintenance", status())
        self.bind("new-binding")
        self.assertEqual(status()["session_id"], self.session)
        self.assertNotIn("maintenance", status())

    def test_mint_merges_due_points_into_one_busy_attempt_and_preserves_todo(self):
        self.bind()
        home = self.f.vault / "Workstations" / self.home
        todo = home / "TODO.md"
        todo.write_text(render_todo(home_kind="project_agent", home_id=self.home, project_id="3002",
                                    objective="Fixture objective", next_action="Read both sources",
                                    tasks=[{"id": "RUN", "state": "doing", "title": "Original task"}]),
                        encoding="utf-8")
        due = datetime(2030, 1, 1, tzinfo=timezone.utc)
        for point in ("ONE", "TWO"):
            self.f.call("mint", "arm", self.home, "--task", "RUN", "--id", point,
                        "--at", due.isoformat(), "--source-ref", point + ".md")
        original = todo.read_bytes()
        with patch("paos_wake_delivery.inject", side_effect=InjectionError("busy", code="native_busy")) as native:
            runs = MintRunner(self.f.install).step(due)
            self.assertEqual(len(runs), 2)
            self.assertEqual(MintRunner(self.f.install).step(due, request_id="explicit-check"), [])
            native.assert_called_once()
        actual, = read_deliveries(self.f.data, self.home)
        self.assertEqual((actual["state"], actual["reason"]), ("not_submitted", "busy"))
        self.assertEqual(set(actual["source_refs"]), {"ONE.md", "TWO.md"})
        self.assertEqual({run["receipt"]["request_id"] for run in runs}, {actual["request_id"]})
        self.assertEqual(todo.read_bytes(), original)

    def test_only_explicit_request_lookup_can_reconcile_an_uncertain_receipt(self):
        self.bind()
        with patch.object(paos, "native_inject", side_effect=InjectionUncertain("reply lost")):
            receipt, = self.send("confirm-original")["reminders"]
        with patch("paos_wake_delivery.confirm_submission", return_value=True) as lookup:
            self.f.call("wake", "status", "3002", self.home)
            lookup.assert_not_called()
            explicit = ("wake", "status", "3002", self.home, "--request-id", receipt["request_id"])
            result = self.f.call(*explicit)[1]["recent_deliveries"][0]
            self.assertEqual(result["state"], "submitted")
            self.assertEqual(result["reason"], "confirmed_by_request_lookup")
            self.assertEqual(read_deliveries(self.f.data, self.home)[0]["state"], "submitted")
            self.f.call(*explicit)
            lookup.assert_called_once()
            self.assertEqual(lookup.call_args.args[1], receipt["request_id"])
        with patch.object(paos, "native_inject", side_effect=InjectionUncertain("reply lost")):
            prior, = self.send("before-rebind")["reminders"]
        self.bind("replacement-session")
        with patch("paos_wake_delivery.confirm_submission", return_value=True) as lookup:
            result = self.f.call("wake", "status", "3002", self.home,
                                 "--request-id", prior["request_id"])[1]["recent_deliveries"][0]
            self.assertEqual(result["state"], "uncertain")
            lookup.assert_not_called()

    def test_late_missing_native_receipt_cannot_replace_confirmed_acceptance(self):
        self.bind()

        def delayed_native(**args):
            status = self.f.call("wake", "status", "3002", self.home, "--request-id", args["request_id"])[1]
            self.assertEqual(status["recent_deliveries"][0]["state"], "submitted")
            raise InjectionUncertain("late response timeout")

        with patch.object(paos, "native_inject", side_effect=delayed_native) as native, \
                patch("paos_wake_delivery.confirm_submission", return_value=True) as verify:
            receipt, = self.send("driver-reply-is-delayed")["reminders"]
        recorded, = read_deliveries(self.f.data, self.home)
        self.assertEqual(receipt["request_id"], recorded["request_id"])
        self.assertEqual((receipt["state"], recorded["state"]), ("submitted", "submitted"))
        native.assert_called_once()
        verify.assert_called_once()

    def test_cat_and_manual_replay_can_find_the_same_mint_batch_before_and_after_settlement(self):
        self.bind()
        todo = self.f.vault / "Workstations" / self.home / "TODO.md"
        todo.write_text(render_todo(home_kind="project_agent", home_id=self.home, project_id="3002",
                                    objective="Fixture objective", next_action="Read the original CAT exchange",
                                    tasks=[{"id": "RUN", "state": "doing", "title": "Original task",
                                            "notify_after": [{"to": self.home, "when": "cat_checkpoint",
                                                              "source_ref": "cat:room-one#ready"}]}]),
                        encoding="utf-8")
        cat_event(self.f.data, "room-one", "exact-message", "ready")

        def cat_replay():
            return activate_cat_exchange(root=self.f.vault, project_id="3002", cat_base="http://127.0.0.1:8870",
                                         room_id="room-one", exchange_id="exact-message",
                                         installation_path=self.f.install)

        def native(**args):
            pending = cat_replay()
            self.assertTrue(pending["replayed"])
            self.assertEqual((pending["state"], pending["request_id"]), ("uncertain", args["request_id"]))
            return {"accepted": True}

        with patch("paos_cat_activation.verify_cat_exchange",
                   return_value={"state": "pending", "agent_id": self.home}), \
                patch("paos_wake_delivery.inject", side_effect=native) as injected:
            runs = MintRunner(self.f.install).step(datetime(2030, 1, 1, tzinfo=timezone.utc))
            cat = cat_replay()
            manual = self.f.call("wake", "trigger", "3002", self.home, "--source-id",
                                 "cat:room-one:exact-message")[1]
        original, = read_deliveries(self.f.data, self.home)
        self.assertEqual(original["request_id"], runs[0]["receipt"]["request_id"])
        for replay in (cat, manual):
            self.assertEqual((replay["state"], replay["request_id"]), ("submitted", original["request_id"]))
            self.assertTrue(replay["replayed"])
        injected.assert_called_once()
