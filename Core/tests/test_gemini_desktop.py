"""Disposable Homes and simulated desktop effect, no desktop or account access."""

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
import paos_inbox as inbox
import test_history_archive
from paos_mint import MintRunner
from paos_wake_delivery import read_reminder
from runtime_injection import inject
from runtime_transports import gemini_desktop as driver

# Two isolated suites on Windows must not contend for the same native target.
URL = f"https://gemini.google.com/app/abc001-{os.getpid()}?pli=1"


class DesktopTests(unittest.TestCase):
    def setUp(self):
        f = self.f = test_history_archive.HistoryArchiveTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        (f.root / "numbers.json").write_text("{}")
        self.who = "3002-s002"
        self.path = f.vault / "Workstations" / self.who
        self.store = f.data / "contact" / "native-targets.json"
        self.calls = []
        self.real_call = driver._call
        transport = patch.object(driver, "_call", side_effect=self.accept)
        self.effect = transport.start()
        self.addCleanup(transport.stop)
        self.target = self.bind()["target"]

    def bind(self, url=URL, owner=None, *opts, ok=True):
        return self.f.call(
            "wake",
            "bind",
            "3002",
            owner or self.who,
            "--driver",
            "gemini-desktop",
            "--native-session-id",
            url,
            *opts,
            ok=ok,
        )[1]

    def accept(self, target, action, prompt=""):
        self.assertEqual(target["session_id"], URL)
        if action == "probe":
            return "ready"
        self.calls.append(prompt)
        return "observed:" + prompt.split()[0].removeprefix("PAOE-")

    def trigger(self, source="example"):
        return self.f.call(
            "wake",
            "trigger",
            "3002",
            self.who,
            "--source-kind",
            "system",
            "--source-id",
            source,
            "--prompt",
            "follow the original",
        )[1]

    def send(self, mode="--remind", *, body="only the assigned text 中文"):
        return self.f.call(
            "agent",
            "send",
            "3002",
            "--sender-kind",
            "agent",
            "--sender-id",
            "3002-s001",
            "--to",
            self.who,
            "--subject",
            "note",
            "--body",
            body,
            "--message-id",
            "t6-test-letter",
            mode,
        )[1]

    def test_status_read_only_and_stopped(self):
        raw = self.store.read_bytes()
        check = lambda: self.f.call("wake", "status", "3002", self.who)[1]["receiver"]
        self.assertTrue(check()["prepared"])
        flag = Path(self.target["stop_file"])
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.touch()
        self.assertEqual(check()["state"], "stopped")
        self.assertEqual(self.trigger()["reason"], "stopped")
        self.assertEqual(self.calls, [])
        self.assertEqual(raw, self.store.read_bytes())

    def test_no_other_driver_config_or_other_owner(self):
        raw = self.store.read_bytes()
        for url in (
            "https://gemini.google.com/app",
            "https://gemini.google.com/share/abc",
            URL + "&prompt=unsafe",
            "https://example.org/app/a",
            "session-only",
        ):
            self.assertFalse(self.bind(url, ok=False)["ok"])
        self.assertFalse(self.bind(URL, "3002-s001", ok=False)["ok"])
        self.assertFalse(self.bind(URL.split("?")[0], "3002-s001", ok=False)["ok"])
        self.assertFalse(self.bind(URL.replace("abc", "def"), ok=False)["ok"])
        config = self.f.root / "bad.json"
        config.write_text('{"token":"not-allowed"}')
        self.assertFalse(self.bind(URL, None, "--driver-config", str(config), ok=False)["ok"])
        self.assertEqual(self.store.read_bytes(), raw)

    def test_sqlite_mail_not_marked_read_or_copied_to_receipt(self):
        db = self.f.data / "letters.sqlite3"
        with closing(sqlite3.connect(db)) as cx, cx:
            cx.executescript(inbox.TABLES)
            cx.execute("INSERT INTO owner VALUES (?,?)", (str(self.path.resolve()), inbox.SCHEMA))
        (self.path / inbox.MARKER).write_text(json.dumps({"schema": inbox.SCHEMA, "database": str(db)}))
        (r,) = self.send()["reminders"]
        self.assertEqual(r["state"], "submitted")
        self.assertFalse(list((self.path / "mailbox").glob("*.md")))
        self.assertIn("only the assigned text 中文", self.calls[0])
        self.assertIn(r["request_id"], self.calls[0])
        self.assertNotIn(
            "only the assigned text", str(read_reminder(self.f.data, self.who, "mail:t6-test-letter"))
        )
        self.send()
        self.assertEqual(len(self.calls), 1)
        info = self.f.call("wake", "status", "3002", self.who, "--request-id", r["request_id"])[1]
        self.assertEqual(info["recent_deliveries"][0]["acknowledgements"][0]["state"], "unread")

    def test_existing_mail_notify_and_pointer(self):
        self.send("--silent")
        self.assertEqual(self.calls, [])
        self.f.call("agent", "notify", "3002", "--mail", "t6-test-letter", "--agent", self.who)
        self.assertIn("only the assigned text", self.calls[0])
        source = self.f.vault / "Works" / "draft.md"
        source.parent.mkdir(exist_ok=True)
        source.write_text("body stays local")
        for _ in range(2):
            r = self.f.call(
                "agent",
                "pointer",
                "--to",
                self.who,
                "--source-id",
                "draft",
                "--location",
                str(source) + "#^draft",
            )[1]
            self.assertEqual(r["state"], "submitted")
        self.assertEqual(len(self.calls), 2)
        self.assertIn(str(source), self.calls[1])
        self.assertNotIn("body stays local", self.calls[1])

    def test_explicit_rejection_and_same_id(self):
        for why in ("busy", "not_open", "draft", "folder", "ambiguous", "not_ready", "unavailable"):
            with self.subTest(why=why):
                self.effect.side_effect = None
                self.effect.return_value = why
                a, b = self.trigger(why), self.trigger(why)
                self.assertEqual(a["state"], "not_submitted")
                self.assertEqual(a["request_id"], b["request_id"])
                self.assertTrue(b["replayed"])
        self.assertEqual(self.effect.call_count, 7)

    def test_draft_preserves_letter_for_explicit_retry_after_composer_clears(self):
        """An occupied composer may become free. Only the sender requests another attempt."""
        self.effect.side_effect = None
        self.effect.return_value = "draft"
        first, = self.send()["reminders"]
        self.assertEqual(first["state"], "not_submitted")
        self.assertIn("草稿", first["error"])
        self.effect.side_effect = self.accept
        self.send()
        self.assertEqual(self.calls, [])

        def retry():
            return self.f.call(
                "wake", "trigger", "3002", self.who, "--source-kind", "system",
                "--source-id", "mail:t6-test-letter", "--retry-unsubmitted",
            )[1]

        resent = retry()
        self.assertEqual(resent["state"], "submitted")
        self.assertIn("only the assigned text 中文", self.calls[0])
        self.assertEqual(retry()["request_id"], resent["request_id"])
        self.assertEqual(len(self.calls), 1)

    def test_post_send_unknown_never_replayed(self):
        for value in ("unknown", "observed:" + "b" * 32, "", "clicked"):
            self.effect.side_effect = None
            self.effect.return_value = value
            a = self.trigger("id-" + value)
            self.assertEqual(a["state"], "uncertain")
            self.assertIsNone(a["accepted"])
            self.assertTrue(self.trigger("id-" + value)["replayed"])
        self.assertEqual(self.effect.call_count, 4)

    def test_model_and_empty_or_oversize(self):
        self.assertRaises(ValueError, inject, self.target, "hello", model="other")
        self.assertRaises(ValueError, inject, self.target, "")
        self.assertRaises(ValueError, inject, self.target, "x" * 32769)
        self.effect.assert_not_called()

    def test_no_discovery_when_helper_absent(self):
        with patch.object(driver, "plugin_path", return_value=self.f.root / "missing.exe"):
            self.effect.side_effect = self.real_call
            self.assertFalse(self.f.call("wake", "status", "3002", self.who)[1]["receiver"]["prepared"])
            self.assertEqual(self.trigger()["state"], "not_submitted")

    def route(self, expected="submitted", *, body="only the assigned text 中文"):
        records = json.loads(self.store.read_text(encoding="utf-8"))
        records["3002-s001"] = {
            "runtime": "codex",
            "session_id": "original",
            "stop_file": str(self.f.root / "STOP"),
        }
        self.store.write_text(json.dumps(records), encoding="utf-8")
        self.runner = MintRunner(self.f.install)
        self.runner.step()
        (r,) = self.send(body=body)["reminders"]
        self.assertEqual(r["state"], expected, r)
        self.assertFalse(self.calls[0].endswith("\n"))
        self.assertIn("^gd-" + r["request_id"], self.calls[0])
        self.todo = self.path / "TODO.md"
        self.before = self.todo.read_text(encoding="utf-8")
        self.marker = "gd-" + r["request_id"]
        self.block = "PAOE 回交 文件已保存。\n^" + self.marker
        return records

    def edit(self, body):
        self.todo.write_text(self.before.replace("# Current", body + "\n\n# Current"), encoding="utf-8")
        self.runner.changed(self.todo)
        return self.runner.step()

    def test_work_and_return_have_distinct_destinations(self):
        task = "请修改获准的 Works/稿件.md，保留其他文件。"
        self.route(body=task)
        prompt, = self.calls
        self.assertIn(task, prompt)
        self.assertIn("修改指定作品", prompt)
        self.assertIn(self.todo.as_posix(), prompt)
        self.assertIn("# Pinned", prompt)
        self.assertNotIn("只编辑自己工位", prompt)
        self.assertNotIn("只读指定原件", prompt)

    def early_reply(self, receipt, *, concurrent_lookup=False):
        """Emit the file change while send still owns the initial reservation."""
        def before_send_returns(target, action, prompt=""):
            if action == "probe":
                return "ready"
            if action == "confirm":
                return "observed:" + prompt
            self.assertEqual(action, "send")
            self.calls.append(prompt)
            rid = prompt.split()[0].removeprefix("PAOE-")
            row = read_reminder(self.f.data, self.who, "mail:t6-test-letter")
            self.assertEqual(row["reason"], "reserved_before_submit")
            self.assertNotIn("reply_route", row)
            self.todo = self.path / "TODO.md"
            self.before = self.todo.read_text(encoding="utf-8")
            with patch("paos_wake_delivery.inject") as outgoing:
                self.edit("PAOE 回交 已完成\n^gd-" + rid)
                outgoing.assert_not_called()
                if concurrent_lookup:
                    self.f.call("wake", "status", "3002", self.who, "--request-id", rid)
                    self.runner.step()
                    outgoing.assert_not_called()
            return "observed:" + rid if receipt == "submitted" else "unknown"

        self.effect.side_effect = before_send_returns
        self.route("submitted" if concurrent_lookup else receipt)
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as outgoing:
            if receipt == "uncertain" and not concurrent_lookup:
                self.runner.step()
                outgoing.assert_not_called()
                self.effect.side_effect = lambda target, action, prompt="": (
                    "ready" if action == "probe" else "observed:" + prompt
                )
                self.f.call("wake", "status", "3002", self.who, "--request-id", self.marker[3:])
            record = read_reminder(self.f.data, self.who, "mail:t6-test-letter")
            self.assertTrue(record["accepted"])
            for field in ("error_code", "next_action", "repair_owner"):
                self.assertNotIn(field, record)
            if receipt == "uncertain" and not concurrent_lookup:
                self.assertEqual(record["prior_diagnostic"]["error_code"], "delivery_not_confirmed")
            self.runner.step()  # No second file change.
            outgoing.assert_called_once()
            self.runner.step()
            MintRunner(self.f.install).step()
            outgoing.assert_called_once()
            self.assertEqual(outgoing.call_args.kwargs["target"]["session_id"], "original")
            self.assertTrue(outgoing.call_args.kwargs["message"].endswith("#^" + self.marker))

    def test_early_reply_before_send_returns(self):
        self.early_reply("submitted")

    def test_early_reply_before_timeout_then_confirmation(self):
        self.early_reply("uncertain")

    def test_early_status_lookup_does_not_hide_the_senders_return_route(self):
        self.early_reply("submitted", concurrent_lookup=True)

    def test_confirmed_lookup_cannot_be_revoked_by_late_timeout(self):
        self.early_reply("uncertain", concurrent_lookup=True)

    def test_lookup_crossing_a_timeout_preserves_the_latest_route(self):
        """The status reader sees a reservation, the sender commits, then the reader finishes."""
        from paos_wake_delivery import status_view

        checking, committed = Event(), Event()

        def transport(target, action, prompt=""):
            if action == "confirm":
                checking.set()
                self.assertTrue(committed.wait(10))
                return "observed:" + prompt
            self.assertEqual(action, "send")
            self.calls.append(prompt)
            self.lookup = pool.submit(
                status_view, self.f.vault, self.f.install, self.who, self.target,
                request_id=prompt[5:37],
            )
            self.assertTrue(checking.wait(10))
            return "unknown"

        self.effect.side_effect = transport
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                self.route("uncertain")
            finally:
                committed.set()
            final = self.lookup.result(timeout=10)["recent_deliveries"][0]
        self.assertEqual(final["state"], "submitted")
        self.assertEqual(final["reply_route"]["session"], "original")
        self.assertEqual(final["prior_diagnostic"]["error_code"], "delivery_not_confirmed")
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as outgoing:
            self.edit("PAOE 已接单\n^gd-start-" + self.marker[3:])
            self.assertTrue(read_reminder(self.f.data, self.who, "mail:t6-test-letter")["assignment_ack_at"])
            outgoing.assert_not_called()
            self.edit(self.block)
            MintRunner(self.f.install).step()
            outgoing.assert_called_once()

    def test_return_to_original_sender_once(self):
        self.route()
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as effect:
            self.edit(self.block.split("\n")[1])
            self.edit("PAOE 回交 文字\n^gd-" + "0" * 32)
            effect.assert_not_called()
            rows = self.edit(self.block)
            self.assertEqual(len(rows), 1, rows)
            self.assertEqual(rows[0]["state"], "submitted")
            self.edit(self.block)
            MintRunner(self.f.install).step()
            effect.assert_called_once()
            self.assertEqual(effect.call_args.kwargs["target"]["session_id"], "original")
            self.assertEqual(
                effect.call_args.kwargs["message"],
                "请读取原件并接续：" + str(self.todo) + "#^" + self.marker,
            )

    def test_both_stops_pause_and_rebinding(self):
        records = self.route()
        with patch("paos_wake_delivery.inject") as effect:
            for flag in [self.f.root / "STOP", Path(self.target["stop_file"])]:
                flag.parent.mkdir(parents=True, exist_ok=True)
                flag.touch()
                self.edit(self.block)
                flag.unlink()
            for owner in records:
                self.runner.paused = {owner}
                self.edit(self.block)
                self.runner.paused.clear()
                changed = {**records, owner: {**records[owner], "session_id": "new"}}
                self.store.write_text(json.dumps(changed), encoding="utf-8")
                self.edit(self.block)
                self.store.write_text(json.dumps(records), encoding="utf-8")
            effect.assert_not_called()

    def test_return_timeout_no_replay(self):
        from runtime_transports.base import InjectionUncertain

        self.route()
        with patch("paos_wake_delivery.inject", side_effect=InjectionUncertain("timeout")) as effect:
            self.assertEqual(self.edit(self.block)[0]["state"], "uncertain")
            self.edit(self.block)
            effect.assert_called_once()

    def test_return_excludes_human_and_self(self):
        self.route()
        for kind, sender in [("human", "3002-s001"), ("agent", self.who)]:
            self.f.call(
                "agent",
                "send",
                "3002",
                "--sender-kind",
                kind,
                "--sender-id",
                sender,
                "--to",
                self.who,
                "--subject",
                "note",
                "--body",
                "body",
                "--message-id",
                "other-" + kind,
                "--remind",
            )
            self.assertNotIn("^gd-", self.calls[-1])
        self.assertEqual(len(self.calls), 3)

    def test_sender_endpoint_changed_and_mail_removed(self):
        records = self.route()
        with patch("paos_wake_delivery.inject") as effect:
            original = self.store.read_bytes()
            records["3002-s001"]["base_url"] = "http://127.0.0.1:8888"
            self.store.write_text(json.dumps(records), encoding="utf-8")
            self.edit(self.block)
            self.store.write_bytes(original)
            next((self.path / "mailbox").glob("*t6-test-letter*.md")).unlink()
            self.edit(self.block)
            effect.assert_not_called()

    def test_marker_only_in_pinned_and_observer_only(self):
        self.route()
        with patch("paos_wake_delivery.inject") as effect:
            self.todo.write_text(self.before + "\n" + self.block + "\n", encoding="utf-8")
            self.runner.changed(self.todo)
            self.runner.step()
            self.todo.write_text(
                self.before.replace("# Current", self.block + "\n\n# Current"), encoding="utf-8"
            )
            self.runner.changed(self.todo)
            self.runner.step(timers_only=True)
            self.runner.step(only_home=self.who)
            effect.assert_not_called()
            self.runner.step()
            effect.assert_called_once()

    def test_helper_timeout_and_problem_response_are_unknown(self):
        with patch.object(driver, "plugin_path", return_value=Path(__file__)), patch.object(driver, "os") as mocked:
            mocked.name = "nt"
            with (
                patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True),
                patch.object(subprocess, "run") as run,
            ):
                run.side_effect = subprocess.TimeoutExpired("helper", 12)
                self.assertEqual(self.real_call(self.target, "send", "message"), "unknown")
                self.assertEqual(run.call_count, 1)
                run.side_effect = None
                run.return_value = subprocess.CompletedProcess([], 1, stdout=b"ready")
                self.assertEqual(self.real_call(self.target, "send", "message"), "unknown")

    def test_missing_receipt_requires_matching_native_bubble(self):
        def lost(target, action, prompt=""):
            self.calls.append(prompt)
            return "unknown"

        self.effect.side_effect = lost
        self.route("uncertain")
        with patch("paos_wake_delivery.inject", return_value={"accepted": True}) as effect:
            self.edit(self.block)
            effect.assert_not_called()
            # A TODO change must not start the Windows helper in the observer.
            self.assertEqual([c.args[1] for c in self.effect.call_args_list], ["send"])
            rid = self.marker[3:]
            lookup = ("wake", "status", "3002", self.who, "--request-id", rid)
            self.f.call(*lookup)  # The native user turn is still absent.
            self.runner.step()
            effect.assert_not_called()

            from paos_content import observer_seq
            before = observer_seq(self.f.data)
            self.effect.side_effect = lambda target, action, prompt="": (
                "ready" if action == "probe" else "observed:" + rid
            )
            self.f.call(*lookup)
            self.assertGreater(observer_seq(self.f.data), before)
            effect.assert_not_called()
            self.effect.reset_mock()
            self.runner.step()  # Only the receipt changed. No second edit.
            self.runner.step()
            self.effect.assert_not_called()
            effect.assert_called_once()
            settled = read_reminder(self.f.data, self.who, "mail:t6-test-letter")
            self.assertEqual(settled["state"], "submitted")
            self.assertEqual(settled["reason"], "confirmed_by_request_lookup")
