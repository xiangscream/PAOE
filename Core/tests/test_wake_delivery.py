"""Unified reminder receipts on disposable Homes and the local content journal."""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))

import paos
from paos_cat_activation import activate_cat_exchange
from paos_content import changes_db, db_path
from paos_mint import MintRunner, cat_event
from paos_presence import report
from paos_todo import render_todo
from paos_wake_delivery import deliver, read_deliveries
from runtime_injection import InjectionError, InjectionUncertain
import test_history_archive as fixtures


def old_queue(**extra):
    """Seed a pre-upgrade ledger entry without contacting a real receiver."""
    return patch("paos_wake_delivery._submit", return_value=dict(
        state="deferred", reason="active", accepted=False, **extra))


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

    def test_dot_default_mail_uses_one_reminder_and_respects_silent(self):
        self.f.call("wake", "bind", "3002", self.home, "--driver", "dot",
                    "--native-session-id", "fixture")
        send = ("agent", "send", "3002", "--to", self.home, "--subject", "test", "--body", "input")
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}) as transport:
            self.assertFalse(self.f.call(*send, "--message-id", "quiet", "--silent")[1]["reminders"])
            self.f.call(*send, "--message-id", "letter")
            self.f.call(*send, "--message-id", "letter")
            transport.assert_called_once()
            self.assertEqual(transport.call_args.kwargs["target"]["reminder_key"], "mail:letter")

    def test_dot_gets_original_key_once_after_first_binding(self):
        key = "mail:fixture-letter"
        args = (self.f.root, self.home, key)
        self.assertEqual(deliver(*args, None, "notice")["reason"], "unbound")
        target = {"runtime": "dot", "session_id": "fixture"}
        sender = Mock(return_value={"accepted": True, "bridge_phase": "queued"})
        self.assertTrue(deliver(*args, target, "notice", sender=sender)["replayed"])
        result = deliver(*args, target, "notice", retry_unsubmitted=True, sender=sender)
        self.assertEqual(result["bridge_phase"], "queued")
        self.assertEqual(sender.call_args.kwargs["target"]["reminder_key"], key)
        self.assertTrue(deliver(*args, target, "notice", retry_unsubmitted=True, sender=sender)["replayed"])
        sender.assert_called_once()

    def test_mail_survives_a_contact_without_an_opencode_endpoint(self):
        self.bind()
        sent = self.send("missing-endpoint")
        self.assertIn(self.home, sent["home_deliveries"])
        receipt, = sent["reminders"]
        self.assertEqual((receipt["state"], receipt["reason"]), ("not_submitted", "invalid_target"))

    def test_native_error_holds_old_mail_but_allows_new_explicit_input(self):
        from paos_presence import report_native
        self.bind()
        args = (self.f.data, self.home, self.session, self.session)
        report_native(*args, "active", "one")
        with old_queue():
            held = self.send("held")["reminders"][0]
        self.assertEqual(held["state"], "deferred")
        report_native(*args, "ended_error", "one")
        view = self.f.call("mint", "presence-status", self.home, "--reminders")[1]
        self.assertEqual(view["presence"]["state"], "ended_error")
        self.assertEqual(view["deferred"], [dict(reminder_key="mail:held", request_id=held["request_id"])])
        self.assertNotIn("Original business input", str(view))
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as wake:
            MintRunner(self.f.install).step()
            wake.assert_not_called()
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}) as direct:
            self.send("new-request")
            direct.assert_called_once()

    def test_pointer_and_explicit_modes(self):
        self.bind()
        report(self.f.data, self.home, self.session, self.session, "active")
        args = ("agent", "pointer", "--to", self.home, "--source-id", "room-one:m1",
                "--seq", "1")
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as native:
            first = self.f.call(*args)[1]
            self.assertEqual(first["state"], "submitted")
            self.assertEqual(self.f.call(*args)[1]["request_id"], first["request_id"])
            native.assert_called_once()
        send = ("agent", "send", "3002", "--to", self.home, "--subject", "test", "--body", "input")
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}) as native:
            self.assertFalse(self.f.call(*send, "--message-id", "silent", "--silent")[1]["reminders"])
            native.assert_not_called()
            for count, mode in enumerate(([], ["--remind"], ["--remind-now"]), 1):
                args = (*send, "--message-id", f"letter-{count}", *mode)
                self.assertEqual(self.f.call(*args)[1]["reminders"][0]["state"], "submitted")
                self.f.call(*args)
                self.assertEqual(native.call_count, count)

    def test_cat_reader_only_updates_its_queue_without_querying_mailboxes(self):
        self.bind()
        active = report(self.f.data, self.home, self.session, self.session, "active")
        with old_queue():
            for room in ("one", "other"):
                self.f.call("agent", "pointer", "--to", self.home, "--source-id", room + ":m1", "--seq", "1")
            self.send("ordinary")
        view = {"ok": True, "messages": [{"id": "m1", "seq": 1, "recipients": [self.home]}]}
        with patch.object(paos.RestClient, "request", return_value=view), \
             patch("paos_inbox.exists", side_effect=AssertionError("CAT must not scan old mail")), \
             patch("paos_attention_service.read_source_status", side_effect=AssertionError("no source lookup")):
            self.assertNotIn("dismissed_pointers", self.f.call("cat", "read", "one")[1])
            result = self.f.call("cat", "read", "one", "--home", self.home)[1]
            self.assertEqual(result["dismissed_pointers"], 1)
            retry = self.f.call("cat", "read", "one", "--home", self.home)[1]
            self.assertEqual(retry["dismissed_pointers"], 0)
        report(self.f.data, self.home, self.session, self.session, "sleeping",
               generation=active["generation"])
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as wake:
            MintRunner(self.f.install).step()
            MintRunner(self.f.install).step()
        sent = [c.kwargs["message"] for c in wake.call_args_list]
        self.assertEqual(len(sent), 2)
        self.assertTrue(any("CAT other 第 1 条" in text for text in sent))
        self.assertTrue(any("ordinary" in text for text in sent))

    def test_read_after_lost_progress_matches_staff_number_and_registered_home(self):
        self.bind()
        report(self.f.data, self.home, self.session, self.session, "active")
        (self.f.root / "numbers.json").write_text(json.dumps({self.home: "S902"}), encoding="utf8")
        with old_queue():
            for mid in ("first", "second", "other"):
                self.f.call("agent", "pointer", "--to", self.home, "--source-id", "room:" + mid,
                            "--seq", "1")
        response = {"ok": True, "messages": [
            {"id": "first", "recipients": ["S902"]},
            {"id": "second", "recipients": [self.home]},
            {"id": "other", "recipients": ["S002"]},
        ]}
        with patch.object(paos.RestClient, "request", return_value=response):
            def read():
                return self.f.call("cat", "read", "room", "--home", "S902")[1]["dismissed_pointers"]
            self.assertEqual(read(), 2)
            self.assertEqual(read(), 0)

    def test_cat_without_mail_cancels_before_or_after_enqueue_and_wakes_once(self):
        self.bind()
        active = report(self.f.data, self.home, self.session, self.session, "active")
        seat = self.f.vault / "Workstations" / self.home
        def snapshot():
            return {p: p.read_bytes() for p in seat.rglob("*") if p.is_file()}
        before = snapshot()
        def point(mid, seq):
            return self.f.call("agent", "pointer", "--to", self.home, "--source-id", "room:" + mid,
                               "--seq", str(seq))[1]
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as wake:
            with old_queue():
                self.assertEqual(point("one", 1)["state"], "deferred")
                pending = point("three", 3)
            with patch.object(paos.RestClient, "request", return_value={
                    "ok": True, "member": {"last_read_seq": 2, "read_mentions": ["one", "two"]}}):
                self.f.call("cat", "progress", "room", "--home", self.home, "--read-to", "2")
            self.assertEqual(point("one", 1)["reason"], "source_read")
            self.assertEqual(point("two", 2)["reason"], "source_read")
            wake.assert_not_called()
            report(self.f.data, self.home, self.session, self.session, "sleeping",
                   generation=active["generation"])
            from paos_mint import registered_homes
            from paos_wake_delivery import deferred_mail
            for _ in range(2):
                list(deferred_mail(self.f.data, self.f.install, registered_homes(self.f.install), set()))
            self.assertEqual(point("three", 3)["state"], "submitted")
            wake.assert_called_once()
            self.assertEqual(wake.call_args.kwargs["request_id"], pending["request_id"])
            self.assertIn("CAT room 第 3 条", wake.call_args.kwargs["message"])
        self.assertEqual(snapshot(), before)

    def test_cat_read_cursor_compacts_without_marking_a_skipped_gap(self):
        self.bind()
        report(self.f.data, self.home, self.session, self.session, "active")
        def read(start, end):
            messages = [{"id": f"m{i}", "seq": i, "recipients": [self.home]}
                        for i in range(start, end + 1)]
            with patch.object(paos.RestClient, "request", return_value={"ok": True, "messages": messages}):
                self.f.call("cat", "read", "room", "--home", self.home, "--after", str(start - 1))
        def point(n):
            return self.f.call("agent", "pointer", "--to", self.home, "--source-id", f"room:m{n}",
                               "--seq", str(n))[1]
        read(1, 4)
        read(7, 30)
        self.assertEqual(read_deliveries(self.f.data, self.home), [])
        self.assertEqual(point(9)["reason"], "source_read")
        with old_queue():
            self.assertEqual(point(6)["state"], "deferred")
        read(5, 6)
        self.assertEqual(point(6)["reason"], "source_read")
        with changes_db(self.f.data) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM delivery_ledger").fetchone()[0], 2)
        with old_queue():
            self.assertEqual(point(31)["state"], "deferred")
        with patch.object(paos.RestClient, "request", return_value={
                "ok": True, "member": {"last_read_seq": 31}}):
            result = self.f.call("cat", "progress", "room", "--home", self.home, "--read-to", "31")[1]
            self.assertEqual(result["dismissed_pointers"], 1)
        self.assertEqual(point(31)["reason"], "source_read")

    def test_location_only_while_queued_and_explicit_immediate(self):
        from paos_mint import registered_homes
        from paos_wake_delivery import deferred_mail, read_reminder
        self.bind()
        active = report(self.f.data, self.home, self.session, self.session, "active")
        path = self.f.vault / "shared note.md"
        path.write_text("private words", encoding="utf8")
        location = str(path) + "#^example"
        seat = self.f.vault / "Workstations" / self.home
        def files():
            return {p: p.read_bytes() for p in seat.rglob("*") if p.is_file()}
        before = files()
        def send(source, address, *mode):
            return self.f.call("agent", "pointer", "--to", self.home, "--source-id", source,
                               "--location", address, *mode)[1]
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as native:
            with old_queue(location=location):
                first = send("example", location)
            self.assertEqual(first["state"], "deferred")
            self.assertEqual(send("example", location)["request_id"], first["request_id"])
            native.assert_not_called()
            link = "obsidian://open?vault=Sample&file=work"
            self.assertEqual(send("direct", link, "--remind-now")["state"], "submitted")
            self.assertIn(link, native.call_args.kwargs["message"])
            report(self.f.data, self.home, self.session, self.session, "sleeping",
                   generation=active["generation"])
            with patch("paos_wake_delivery._read_acknowledgements", side_effect=AssertionError("no Notice")):
                for _ in range(2):
                    list(deferred_mail(self.f.data, self.f.install, registered_homes(self.f.install), set()))
            self.assertEqual(native.call_count, 2)
            self.assertEqual(native.call_args.kwargs["request_id"], first["request_id"])
            self.assertIn(location, native.call_args.kwargs["message"])
            self.assertNotIn("private words", native.call_args.kwargs["message"])
            self.assertNotIn("location", read_reminder(self.f.data, self.home, "location:example"))
            self.assertEqual(send("example", location)["state"], "submitted")
            self.assertEqual(native.call_count, 2)
        self.assertEqual(files(), before)

    def test_explicit_direct_and_rooter_pointer(self):
        self.bind()
        args = ("attention", "source-register", "3002", self.home, "--summary", "Doc",
                "--source-ref", "https://example.org/document")
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}) as native:
            self.f.call(*args)
            native.assert_not_called()
            for _ in range(2):
                self.f.call(*args, "--activate")
            native.assert_called_once()
        with patch("paos_wake_delivery.inject") as native:
            result = self.f.call("agent", "pointer", "--to", "rooter-001", "--source-id", "room-one:m2",
                                 "--seq", "2")[1]
            self.assertNotIn("mail_state", result)
            self.assertEqual(result["state"], "not_submitted")
            native.assert_not_called()

    def test_attention_wakes_on_request_only(self):
        self.bind()
        args = ("attention", "send", "3002", "--to", self.home, "--subject", "test", "--body", "input")
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}) as native:
            self.f.call(*args, "--message-id", "quiet")
            native.assert_not_called()
            self.f.call(*args, "--message-id", "awake", "--activate")
            native.assert_called_once()
            for _ in range(2):
                self.f.call("attention", "notify", "3002", "quiet")
            self.assertEqual(native.call_count, 2)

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

    def test_native_failures_keep_their_evidence_and_original_request(self):
        # A host's native_unavailable may mean preflight failed. Only known
        # refusal codes grant the bridge its narrower offline classification.
        cases = (
            ("native_busy", "native_busy", "not_submitted", "busy"),
            ("native_stopped", "native_stopped", "not_submitted", "stopped"),
            ("native_unreachable", "native_unavailable", "not_submitted", "offline"),
            ("native_unavailable", "native_unavailable", "not_submitted", "offline"),
            ("receiver_connection_refused", "receiver_offline", "not_submitted", "offline"),
            ("dsh_unavailable", "native_unavailable", "not_submitted", "rejected"),
            ("codex_preflight_failed", "native_unavailable", "not_submitted", "rejected"),
            ("dsh_session_not_found", "binding_lost", "binding_lost", "session_not_found"),
            ("opencode_session_not_found", "binding_lost", "binding_lost", "session_not_found"),
            ("native_session_not_found", "native_rejected", "binding_lost", "session_not_found"),
        )
        target = {"session_id": self.session, "runtime": "codex"}
        for code, raw, state, reason in cases:
            with self.subTest(code=code):
                failure = InjectionError("refusal", code=code, state=raw, diagnostic={"http_status": 503})
                sender = Mock(side_effect=failure)
                key = "mail:dot-re-" + code
                first = deliver(self.f.data, self.home, key, target, "Test", sender=sender)
                self.assertEqual(failure.details()["state"], raw)
                self.assertEqual((first["state"], first["reason"]), (state, reason))
                self.assertIs(first["accepted"], False)
                for field in ("error_code", "diagnostic", "retry", "next_action", "repair_owner"):
                    self.assertEqual(first[field], failure.details()[field])
                # No opt-in for busy/offline. Even an explicit bridge check
                # must leave every other refusal untouched.
                replay = deliver(self.f.data, self.home, key, target, "Test", sender=sender,
                                 retry_unsubmitted=reason not in {"busy", "offline"})
                self.assertEqual(replay["request_id"], first["request_id"])
                sender.assert_called_once()

    def test_ambiguous_reply_is_never_a_bridge_refusal(self):
        target = {"session_id": self.session, "runtime": "codex"}
        # 错误文本中出现 busy 也不能当作拒绝。注入层保留宿主诊断，
        # 投递账负责给调用者一个跨宿主可比较的结论。
        lost = InjectionUncertain("busy")
        self.assertEqual(lost.details()["state"], "delivery_uncertain")
        self.assertEqual(lost.details()["error_code"], "delivery_not_confirmed")
        for index, result in enumerate((lost, TimeoutError("offline"),
                                        {"accepted": False, "state": "native_busy"}, None)):
            with self.subTest(result=result):
                sender = Mock(side_effect=[result])
                key = f"mail:dot-re-unknown-{index}"
                row = deliver(self.f.data, self.home, key, target, "Test", sender=sender)
                self.assertEqual(row["state"], "uncertain")
                self.assertIsNone(row["accepted"])
                replay = deliver(self.f.data, self.home, key, target, "Test", sender=sender,
                                 retry_unsubmitted=True)
                self.assertEqual(replay["request_id"], row["request_id"])
                sender.assert_called_once()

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
                    patch("paos_cli_wake.native_inject", side_effect=error,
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

    def bridge_mail(self, mid, *, sender="S033", home=None):
        if "S033" not in self.f.project["homes"]:
            self.f.project["homes"].append("S033")
            registry = self.f.data / "project-registry/projects/3002.json"
            registry.write_text(json.dumps(self.f.project), encoding="utf-8")
            self.f.make_home(self.f.vault / "Workstations/S033", "S033", "3002")
        self.f.call("agent", "send", "3002", "--to", home or self.home, "--sender-kind", "agent",
                    "--sender-id", sender, "--subject", "Return", "--body", "Read original", "--message-id", mid, "--silent")

    def trigger_bridge(self, mid, *, home=None, project="3002", ok=True):
        return self.f.call("wake", "trigger", project, home or self.home, "--source-kind", "system",
                           "--source-id", "mail:" + mid, "--retry-unsubmitted", ok=ok)[1]

    def test_bridge_cross_project_and_rooter_retry_only_definite_refusals(self):
        for home, project, mid, code in (("2001-s009", "2001", "dot-re-one", "native_busy"),
                                         ("rooter-001", "rooter", "dot-re-supp-two", "receiver_connection_refused")):
            with self.subTest(home=home), patch("paos_cli_wake.native_inject") as send:
                self.f.call("wake", "bind", project, home, "--driver", "opencode", "--native-session-id", self.session)
                self.bridge_mail(mid, home=home)
                send.side_effect = [InjectionError("refused", code=code), {"accepted": True}]
                first = self.trigger_bridge(mid, home=home, project=project)
                self.assertEqual(first["state"], "not_submitted")
                plain = self.f.call("wake", "trigger", project, home, "--source-id", "mail:" + mid)[1]
                self.assertEqual(plain["request_id"], first["request_id"])
                final = self.trigger_bridge(mid, home=home, project=project)
                self.assertEqual(final["state"], "submitted")
                self.assertNotEqual(first["request_id"], final["request_id"])
                replay = self.trigger_bridge(mid, home=home, project=project)
                self.assertEqual(replay["request_id"], final["request_id"])
                self.assertEqual(send.call_count, 2)

    def test_generic_retry_uses_source_facts_and_skips_claimed_or_handled_mail(self):
        self.bind()
        self.bridge_mail("dot-re-other", sender="3002-s001")
        self.bridge_mail("ordinary")
        with patch("paos_cli_wake.native_inject", side_effect=InjectionError("busy", code="native_busy")) as send:
            for mid in ("ordinary", "dot-re-other"):
                first = self.trigger_bridge(mid)
                second = self.trigger_bridge(mid)
                self.assertEqual(second["state"], "not_submitted")
                self.assertNotEqual(first["request_id"], second["request_id"])
            result = self.f.call("wake", "trigger", "3002", self.home, "--source-kind", "manual",
                                 "--source-id", "mail:ordinary", "--retry-unsubmitted", ok=False)[1]
            self.assertEqual(result["error_code"], "wake_retry_mismatch")
            self.f.call("wake", "trigger", "3002", self.home, "--source-kind", "system",
                        "--source-id", "cat:room:msg", "--retry-unsubmitted", ok=False)
            self.assertEqual(send.call_count, 4)
            send.reset_mock()
            for action in ("claim", "handle"):
                mid = "dot-re-" + action
                self.bridge_mail(mid)
                self.trigger_bridge(mid)
                before = read_deliveries(self.f.data, self.home)
                if action == "claim":
                    self.f.call("mail", "claim", "3002", self.home, mid)
                else:
                    notice = self.f.call("mail", "read", "3002", self.home, mid)[1]["notice"]
                    self.f.mark_done(notice["notice_id"])
                self.assertEqual(self.trigger_bridge(mid, ok=False)["error_code"], "wake_source_not_pending")
                self.assertEqual(read_deliveries(self.f.data, self.home), before)
            self.assertEqual(send.call_count, 2)

    def test_paused_recovery_keeps_refusal(self):
        self.bind()
        mid = "dot-order-1221"
        self.bridge_mail(mid)
        with patch("paos_cli_wake.native_inject", side_effect=InjectionError("busy", code="native_busy")) as send:
            self.trigger_bridge(mid)
            before = read_deliveries(self.f.data, self.home)
            pause = self.f.data / "mint-paused" / self.home
            pause.parent.mkdir(exist_ok=True)
            pause.touch()
            self.assertEqual(self.trigger_bridge(mid, ok=False)["error_code"], "wake_retry_paused")
            self.assertEqual(before, read_deliveries(self.f.data, self.home))
            send.assert_called_once()

    def test_generic_retry_submits_during_active_turn(self):
        self.bind()
        mid = "normal-notice"
        self.bridge_mail(mid, sender="3002-s001")
        with patch("paos_cli_wake.native_inject", side_effect=InjectionError("busy", code="native_busy")) as send:
            first = self.trigger_bridge(mid)
            self.assertEqual(first["state"], "not_submitted")
            report(self.f.data, self.home, self.session, self.session, "active")
            send.side_effect = None
            send.return_value = {"accepted": True}
            retry = self.trigger_bridge(mid)
            self.assertEqual(retry["state"], "submitted")
            self.assertTrue(retry["retry"])
            self.assertEqual(self.trigger_bridge(mid)["request_id"], retry["request_id"])
            self.assertEqual(send.call_count, 2)

    def test_bridge_changed_binding_stop_and_uncertain_do_not_retry(self):
        self.bind()
        self.bridge_mail("dot-re-lost")
        self.bridge_mail("dot-re-refused")
        with patch("paos_cli_wake.native_inject", side_effect=[InjectionUncertain("lost"),
                                                             InjectionError("busy", code="native_busy")]) as send:
            uncertain = self.trigger_bridge("dot-re-lost")
            self.assertEqual(self.trigger_bridge("dot-re-lost")["request_id"], uncertain["request_id"])
            first = self.trigger_bridge("dot-re-refused")
            before = read_deliveries(self.f.data, self.home)
            stop = self.f.root / "STOP"
            stop.touch()
            with patch("paos_cli_wake._native_target_for_home", return_value={**first["binding"], "stop_file": str(stop)}):
                self.assertEqual(self.trigger_bridge("dot-re-refused", ok=False)["error_code"], "native_stopped")
            self.bind("replacement")
            self.assertEqual(self.trigger_bridge("dot-re-refused")["state"], "binding_lost")
            self.assertEqual(read_deliveries(self.f.data, self.home), before)
            self.assertEqual(send.call_count, 2)

    def test_bridge_prior_mint_claim_keeps_original_refusal_and_request_id(self):
        self.bind()
        mid = "dot-re-history"
        self.bridge_mail(mid)
        with patch("paos_cli_wake.native_inject", side_effect=InjectionError("busy", code="native_busy")) as send:
            self.trigger_bridge(mid)
            before = read_deliveries(self.f.data, self.home)
            with changes_db(self.f.data) as db:
                db.execute("CREATE TABLE mint_runs(target_home TEXT, checkpoint_id TEXT, status TEXT)")
                db.execute("INSERT INTO mint_runs VALUES(?,?,?)", (self.home, "source:mail:" + mid, "submitted"))
            self.assertEqual(self.trigger_bridge(mid)["reason"], "historical_reminder")
            self.assertEqual(read_deliveries(self.f.data, self.home), before)
            send.assert_called_once()

    def test_bridge_busy_mint_bundle_does_not_authorize_a_separate_send(self):
        key = "mail:dot-re-bundled"
        target = {"runtime": "codex", "session_id": self.session}
        send = Mock(side_effect=InjectionError("busy", code="native_busy"))
        original = deliver(self.f.data, self.home, "batch", target, "batch", source_keys=[key], sender=send)
        replay = deliver(self.f.data, self.home, key, target, "single", retry_unsubmitted=True, sender=send)
        self.assertEqual(replay["reason"], "source_claimed_by_mint")
        self.assertEqual(read_deliveries(self.f.data, self.home), [original])
        send.assert_called_once()

    def test_bridge_retry_reserves_before_native_reentry(self):
        target = {"runtime": "codex", "session_id": self.session}

        def attempt(sender):
            return deliver(self.f.data, self.home, "mail:dot-re-race", target, "reply",
                           retry_unsubmitted=True, sender=sender)

        def reenter(**kwargs):
            row = attempt(self.fail)
            self.assertEqual((row["state"], row["request_id"]), ("uncertain", kwargs["request_id"]))
            return {"accepted": True}

        attempt(Mock(side_effect=InjectionError("busy", code="native_busy")))
        self.assertEqual(attempt(reenter)["state"], "submitted")

    def test_manual_input_reference_requires_an_existing_input_for_this_home(self):
        self.bind()
        saved_mid = "explicit-source"
        self.f.call("agent", "send", "3002", "--to", self.home, "--subject", "Original",
                    "--body", "Retained source", "--message-id", saved_mid, "--silent")
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}) as sender:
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
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}):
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

    def test_inbox_does_not_open_todo_even_during_a_save(self):
        """The original mail and its one reminder survive replacing a task note."""
        self.bind()
        from paos_mint import registered_homes
        from paos_wake_delivery import deferred_mail
        from paos_inbox_migrate import migrate
        seat = self.f.vault / "Workstations" / self.home
        migrate(seat, self.f.data / "seat.db", "apply")
        homes = registered_homes(self.f.install)
        todo = seat / "TODO.md"
        active = report(self.f.data, self.home, self.session, self.session, "active")
        todo.rename(seat / "previous.md")
        with old_queue():
            self.send("new-message")
            self.send("new-message")
            self.send("already-read")
            item = self.f.call("mail", "read", "3002", self.home, "already-read")[1]
            self.f.call("attention", "read", "3002", self.home, item["notice"]["notice_id"])
        todo.write_text("# Draft without task schema", encoding="utf-8")
        report(self.f.data, self.home, self.session, self.session,
               "sleeping", generation=active["generation"])
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as receiver:
            for _ in range(2):
                list(deferred_mail(self.f.data, self.f.install, homes, set()))
            receiver.assert_called_once()
            self.assertIn("new-message", receiver.call_args.kwargs["message"])
        self.assertIn("Original business input", self.f.call(
            "mail", "read", "3002", self.home, "new-message")[1]["markdown"])
        self.assertEqual(todo.read_text(encoding="utf-8"), "# Draft without task schema")

    def test_active_mail_submits_once_without_copying_body(self):
        self.bind()
        active = report(self.f.data, self.home, self.session, self.session, "active")
        with patch("paos_cli_wake.native_inject", return_value={"accepted": True}) as sender:
            self.send("active-note")
            self.send("active-note")
            sender.assert_called_once()
            msg = sender.call_args.kwargs["message"]
            self.assertIn("（原信：active-note）", msg.splitlines())
            self.assertNotIn("Original business input", msg)
        pending, = read_deliveries(self.f.data, self.home)
        self.assertEqual(pending["state"], "submitted")
        self.assertNotIn("Original business input", str(pending))
        with patch("paos_wake_delivery.inject") as wake:
            report(self.f.data, self.home, self.session, self.session, "sleeping", generation=active["generation"])
            MintRunner(self.f.install).step()
            wake.assert_not_called()

    def test_legacy_queue_drains_during_active_turn_once(self):
        self.bind()
        def edge(state, key):
            self.f.call("mint", "presence", self.home, "--runtime", "opencode",
                        "--session", self.session, "--state", state, "--turn-id", key)
        edge("active", "work")
        with old_queue():
            self.send("native-note")
        pending, = read_deliveries(self.f.data, self.home)
        self.assertEqual(pending["state"], "deferred")
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as sender:
            runner = MintRunner(self.f.install)
            runner.step()
            sender.assert_called_once()
            edge("sleeping", "work")
            runner.step()
            runner.step()
            self.assertEqual([c.kwargs["request_id"] for c in sender.call_args_list
                              if "native-note" in c.kwargs["message"]], [pending["request_id"]])

    def test_claimed_deferred_mail_is_not_replayed_on_sleep(self):
        self.bind()
        active = report(self.f.data, self.home, self.session, self.session, "active")
        with old_queue():
            self.send("already-read")
        self.f.call("mail", "claim", "3002", self.home, "already-read")
        report(self.f.data, self.home, self.session, self.session, "sleeping", generation=active["generation"])
        with patch("paos_wake_delivery.inject", return_value={"accepted":True}) as sender:
            MintRunner(self.f.install).step()
            self.assertFalse(any("（原信：already-read）" in c.kwargs["message"] for c in sender.call_args_list))
        entry = next(r for r in read_deliveries(self.f.data, self.home) if r["reminder_key"] == "mail:already-read")
        self.assertEqual(entry["reason"], "source_claimed")

    def test_deferred_mail_rechecks_binding_and_uncertainty(self):
        self.bind()
        for i,mid in enumerate(("deferred-unknown","deferred-retired")):
            active = report(self.f.data, self.home, self.session, self.session, "active")
            with old_queue():
                self.send(mid)
            if i:
                self.bind("different-session")
            report(self.f.data, self.home, self.session, self.session, "sleeping", generation=active["generation"])
            with patch("paos_wake_delivery.inject", return_value={}) as send:
                for _ in range(2):
                    MintRunner(self.f.install).step()
                calls = [c for c in send.call_args_list if mid in c.kwargs["message"]]
                self.assertEqual(len(calls), 0 if i else 1)
            row = next(r for r in read_deliveries(self.f.data, self.home) if r["reminder_key"]=="mail:"+mid)
            self.assertEqual(row["reason"], "binding_changed" if i else "missing_acceptance")

    def test_active_timer_submits_once_across_restart(self):
        self.bind()
        active = report(self.f.data, self.home, self.session, self.session, "active")
        path = self.f.vault / "Workstations" / self.home / "TODO.md"
        path.write_text(render_todo(home_kind="project_agent", home_id=self.home, project_id="3002",
                                    objective="Work", next_action="Read",
                                    tasks=[{"id": "ONE", "state": "doing", "title": "Original task"}]),
                        encoding="utf8")
        due = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.f.call("mint","arm",self.home,"--task","ONE","--id","point","--at",due.isoformat(),
                    "--source-ref","chapter.md")
        sender = Mock(return_value={"accepted":True})
        MintRunner(self.f.install,wake=sender).step(due)
        sender.assert_called_once()
        report(self.f.data, self.home, self.session, self.session, "sleeping", generation=active["generation"])
        MintRunner(self.f.install,wake=sender).step(due)
        MintRunner(self.f.install,wake=sender).step(due)
        self.assertEqual(sender.call_count, 2)
        self.assertIn("检查点 point。", sender.call_args_list[0].args[2])
        self.assertNotIn("检查点 point。", sender.call_args.args[2])
        self.assertIn("，休眠接续。", sender.call_args.args[2])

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
        with patch("paos_cli_wake.native_inject", side_effect=InjectionUncertain("reply lost")):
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
        with patch("paos_cli_wake.native_inject", side_effect=InjectionUncertain("reply lost")):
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

        with patch("paos_cli_wake.native_inject", side_effect=delayed_native) as native, \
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
