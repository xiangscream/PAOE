"""Roundtable room storage.

One JSON document per room under the data root. Each room document is written
through a temporary file plus an atomic replace, so a crash mid-write leaves
the previous good document in place. This is the only write path; the service
never writes room files directly.

Layout::

    <data_root>/
        rooms/
            <room_id>.json
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from roundtable import model
from roundtable.errors import NotFoundError, ValidationError

SAFE_ROOM_FILE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class RoomStore:
    """Read and write room documents on disk."""

    def __init__(self, root: str | os.PathLike) -> None:
        self.root = Path(root)
        self.rooms_dir = self.root / "rooms"

    def ensure_root(self) -> None:
        self.rooms_dir.mkdir(parents=True, exist_ok=True)

    def room_path(self, room_id: str) -> Path:
        if not SAFE_ROOM_FILE.match(room_id):
            # A room id reaching the filesystem must never escape the root.
            raise ValidationError("room id must be 1-128 safe ASCII characters")
        return self.rooms_dir / f"{room_id}.json"

    def has_room(self, room_id: str) -> bool:
        return self.room_path(room_id).is_file()

    def read_room(self, room_id: str) -> dict:
        path = self.room_path(room_id)
        if not path.is_file():
            raise NotFoundError(f"room not found: {room_id}", code="room_not_found")
        with path.open("r", encoding="utf-8") as handle:
            try:
                return json.load(handle)
            except json.JSONDecodeError as error:
                raise ValidationError(
                    f"room document is not valid JSON: {room_id}",
                    code="room_document_invalid",
                ) from error

    def list_rooms(self) -> list[dict]:
        """Return every readable room, newest first.

        A room document that cannot be read is a real fault, not an absent
        room. It is reported so a caller learns the data root is damaged
        instead of silently losing a room.
        """
        if not self.rooms_dir.is_dir():
            return []
        rooms: list[dict] = []
        for path in sorted(self.rooms_dir.glob("*.json")):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    rooms.append(json.load(handle))
            except json.JSONDecodeError as error:
                raise ValidationError(
                    f"room document is not valid JSON: {path.stem}",
                    code="room_document_invalid",
                ) from error
            except OSError as error:
                raise ValidationError(
                    f"room document is unreadable: {path.stem}",
                    code="room_document_unreadable",
                ) from error
        rooms.sort(key=lambda room: room.get("created_at", ""), reverse=True)
        return rooms

    def write_room(self, room: dict) -> None:
        """Atomically replace a room document.

        A reader either sees the previous complete document or the new complete
        document, never a partial write.
        """
        self.ensure_root()
        path = self.room_path(room["id"])
        payload = json.dumps(room, ensure_ascii=False, indent=2, sort_keys=False)
        handle = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(self.rooms_dir),
            prefix=f".{room['id']}.",
            suffix=".tmp",
            delete=False,
            newline="\n",
        )
        tmp_path = Path(handle.name)
        try:
            with handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, path)
        except BaseException:
            # Never leave a temporary file behind on failure.
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise

    def new_room_document(self, room_id: str, title: str, *, created_by: str = "",
                          owner_id: str = "", close_policy: str = model.CLOSE_DEFAULT,
                          task_context: dict | None = None) -> dict:
        return {
            "id": room_id,
            "title": title,
            "status": model.ROOM_STATUS_OPEN,
            "created_at": model.now_iso(),
            "closed_at": "",
            "created_by": created_by,
            "owner_id": owner_id,
            "close_policy": model.validate_close_policy(close_policy),
            "task_context": dict(task_context or {}),
            "members": [],
            "messages": [],
            "next_seq": 1,
        }
