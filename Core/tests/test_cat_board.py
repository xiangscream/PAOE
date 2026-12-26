"""CAT command contracts remain independent of the retired HTTP dashboard."""
import argparse
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
from paos_cat_cli import add_cat_parser, execute_cat


class CatCliTests(unittest.TestCase):
    def test_post_paths_keep_the_requested_reminder_scope(self):
        parser = argparse.ArgumentParser()
        add_cat_parser(parser.add_subparsers(required=True))
        for verb, flags, fields in (
            ("send", [], {"target_ids": [], "reply_to": None}),
            ("send", ["--notify"], {"target_ids": [], "notify": True, "reply_to": None}),
            ("send", ["--no-notify"], {"target_ids": [], "notify": False, "reply_to": None}),
            ("send", ["--mention", "S029", "--mention", "S040"],
             {"target_ids": ["S029", "S040"], "reply_to": None}),
            ("send", ["--mention", "S029", "--invite"],
             {"target_ids": ["S029"], "reply_to": None, "invite": True}),
            ("invite", ["--to", "S069"], {"target_ids": ["S069"], "invite": True}),
        ):
            with self.subTest(verb=verb, flags=flags):
                args = parser.parse_args([
                    "cat", verb, "room-one", "--from", "S010", "--body", "question",
                    "--message-id", "original", *flags,
                ])
                client = Mock()
                execute_cat(args, client, lambda value, *_, **__: value)
                client.request.assert_called_once_with("POST", "/api/rooms/room-one/messages", {
                    "message_id": "original", "sender_id": "S010", "body": "question", **fields,
                })

    def test_room_recovery_progress_preview_and_close_use_the_backend_contract(self):
        parser = argparse.ArgumentParser()
        add_cat_parser(parser.add_subparsers(required=True))
        cases = [
            (["list", "--home", "S040"], "GET", "/api/rooms?home_id=S040", None),
            (["preview", "room-one", "--from", "human", "--mention", "S029", "--mention", "S040"],
             "POST", "/api/rooms/room-one/message-preview",
             {"sender_id": "human", "target_ids": ["S029", "S040"], "invite": False}),
            (["preview", "room-one", "--from", "S010", "--notify"],
             "POST", "/api/rooms/room-one/message-preview",
             {"sender_id": "S010", "target_ids": [], "invite": False, "notify": True}),
            (["progress", "room-one", "--home", "S040", "--presence", "offline", "--read-to", "7"],
             "POST", "/api/rooms/room-one/members/S040/progress", {"presence": "offline", "last_read_seq": 7}),
            (["close", "room-one", "--from", "S040", "--action", "request"],
             "POST", "/api/rooms/room-one/close", {"actor_id": "S040", "action": "request"}),
            (["close", "room-one", "--from", "human", "--action", "confirm"],
             "POST", "/api/rooms/room-one/close", {"actor_id": "human", "action": "confirm"}),
            (["create", "--title", "真实任务", "--from", "S010", "--owner", "S040",
              "--close-policy", "human_confirm", "--project-id", "3002", "--index-path", "Works/task/INDEX.md"],
             "POST", "/api/rooms", {"title": "真实任务", "created_by": "S010", "owner_id": "S040",
              "close_policy": "human_confirm", "task_context": {"project_id": "3002", "index_path": "Works/task/INDEX.md"}}),
        ]
        for flags, method, path, payload in cases:
            with self.subTest(flags=flags):
                client = Mock()
                execute_cat(parser.parse_args(["cat", *flags]), client, lambda v, *_a, **_k: v)
                expected = (method, path) if payload is None else (method, path, payload)
                client.request.assert_called_once_with(*expected)

    def test_room_summary_keeps_the_index_without_dumping_message_history(self):
        parser = argparse.ArgumentParser()
        add_cat_parser(parser.add_subparsers(required=True))
        context = {"project_id": "3002", "index_path": "Works/task/INDEX.md"}
        client = Mock()
        client.request.return_value = {"ok": True, "room": {
            "id": "room-one", "task_context": context, "messages": [{"seq": 8, "body": "large history"}],
            "owner_id": "S040", "close_policy": "human_confirm"}}
        result = execute_cat(parser.parse_args(["cat", "show", "room-one"]), client, None)
        self.assertEqual(result["summary"]["task_context"], context)
        self.assertEqual(result["summary"]["counts"]["last_seq"], 8)
        self.assertNotIn("messages", result["summary"])
