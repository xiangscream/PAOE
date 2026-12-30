"""Roundtable HTTP sidecar.

A small stdlib HTTP server that exposes the roundtable JSON contract on loopback.
"""
from __future__ import annotations

import ipaddress
import json
from itertools import chain
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from roundtable.errors import NotFoundError, RoundtableError, ValidationError
from roundtable.model import validate_home_id, validate_message_id, validate_room_id
from roundtable.service import RoundtableService

MAX_BODY_BYTES = 1_000_000

# A peer that closed the connection while we were writing. Not a local fault:
# the request may have completed its work, and there is no one left to answer.
TransportError = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def is_loopback_host(host: str) -> bool:
    """Return True only for a loopback bind address.

    The sidecar is a local tool. It refuses a wildcard or routable address at
    bind time, rather than only claiming loopback in documentation.
    """
    candidate = (host or "").strip()
    if candidate == "localhost":
        return True
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


class RoundtableHandler(BaseHTTPRequestHandler):
    server_version = "Roundtable/0.1"
    protocol_version = "HTTP/1.1"

    @property
    def service(self) -> RoundtableService:
        return self.server.service  # type: ignore[attr-defined]

    # -- helpers -------------------------------------------------------------

    def send_json(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def ok(self, payload: dict | None = None, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = {"ok": True}
        if payload:
            body.update(payload)
        self.send_json(status, body)

    def fail(self, error: RoundtableError) -> None:
        self.send_json(HTTPStatus(error.status), error.as_payload())

    def read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            raise ValidationError("Content-Length must be an integer")
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValidationError("request body is too large")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValidationError("request body must be valid JSON")
        if payload is None:
            return {}
        if not isinstance(payload, dict):
            raise ValidationError("request body must be a JSON object")
        return payload

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass

    # -- routing -------------------------------------------------------------

    def do_GET(self):  # noqa: N802 - stdlib signature
        parsed = urlsplit(self.path)
        path = parsed.path
        try:
            if path == "/health":
                self.ok({"service": "roundtable"})
                return
            parts = [segment for segment in path.strip("/").split("/") if segment]
            if parts[:1] == ["api"]:
                self._route_api_get(parts, parse_qs(parsed.query))
                return
            raise NotFoundError("no such endpoint", code="not_found")
        except RoundtableError as error:
            self.fail(error)
        except TransportError:
            # The caller is gone. There is no one to answer, and this is not a
            # storage failure.
            self._caller_gone()
        except OSError as error:
            # A real filesystem failure, reported with its cause instead of a
            # generic message. Not swallowed into "internal error".
            self.fail(RoundtableError(f"storage unavailable: {error}", code="storage_unavailable", status=500))
        except (UnicodeDecodeError, ValueError) as error:
            self.fail(RoundtableError(f"malformed request: {error}", code="malformed_request"))

    def _route_api_get(self, parts: list[str], query: dict) -> None:
        if parts == ["api", "rooms"]:
            home_id = (query.get("home_id") or [None])[0]
            self.ok({"rooms": self.service.list_rooms(home_id=home_id)})
            return
        if len(parts) >= 3 and parts[1] == "rooms":
            room_id = validate_room_id(parts[2])
            if parts[3:] == ["team"]:
                self.ok({"team": self.service.teams.read(room_id)})
                return
            if len(parts) == 3:
                self.ok({"room": self.service.get_room(room_id)})
                return
            if len(parts) == 4 and parts[3] == "members":
                self.ok({"members": self.service.list_members(room_id)})
                return
            if len(parts) == 4 and parts[3] == "events":
                after = self.headers.get("Last-Event-ID") or (query.get("after") or [None])[0]
                events = self.service.room_events(room_id, after)
                first = next(events)  # Validate the room/cursor before sending headers.
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    for event in chain([first], events):
                        if event is None:
                            data = b": heartbeat\n\n"
                        else:
                            payload = json.dumps(event, ensure_ascii=False)
                            data = f"id: {event['cursor']}\nevent: room\ndata: {payload}\n\n".encode("utf-8")
                        self.wfile.write(data)
                        self.wfile.flush()
                finally:
                    events.close()
                return
            if len(parts) == 4 and parts[3] == "messages":
                after = (query.get("after") or [None])[0]
                self.ok({"messages": self.service.list_messages(room_id, after=after)})
                return
            if len(parts) == 5 and parts[3] == "messages":
                message_id = validate_message_id(parts[4])
                self.ok({"message": self.service.get_message(room_id, message_id)})
                return
        raise NotFoundError("no such endpoint", code="not_found")

    def do_POST(self):  # noqa: N802 - stdlib signature
        parsed = urlsplit(self.path)
        parts = [segment for segment in parsed.path.strip("/").split("/") if segment]
        try:
            if parts[:1] != ["api"]:
                raise NotFoundError("no such endpoint", code="not_found")
            payload = self.read_json()
            self._route_api_post(parts, payload)
        except RoundtableError as error:
            self.fail(error)
        except TransportError:
            # A caller that disconnected mid-response is not a storage problem
            # and gets no second reply: its socket is already gone.
            self._caller_gone()
        except OSError as error:
            self.fail(RoundtableError(f"storage unavailable: {error}", code="storage_unavailable", status=500))
        except (UnicodeDecodeError, ValueError) as error:
            self.fail(RoundtableError(f"malformed request: {error}", code="malformed_request"))

    def _caller_gone(self) -> None:
        """Stop this request quietly.

        The peer closed the connection before or during our write. Writing
        again would only raise the same error, so the request ends here. No
        response is fabricated and no storage error is recorded.
        """
        self.close_connection = True

    def _route_api_post(self, parts: list[str], payload: dict) -> None:
        if parts == ["api", "team", "open"]:
            self.ok(self.service.teams.open(payload.get("receipt_id")))
            return
        if parts == ["api", "rooms"]:
            room = self.service.create_room(payload)
            self.ok({"room": room}, status=HTTPStatus.CREATED)
            return
        if len(parts) >= 3 and parts[1] == "rooms":
            room_id = validate_room_id(parts[2])
            if len(parts) == 6 and parts[3:5] == ["team", "roles"]:
                self.ok({"role":self.service.teams.propose(room_id, parts[5], payload)})
                return
            if len(parts) == 5 and parts[3] == "team":
                if parts[4] == "accept":
                    self.ok(self.service.teams.accept_owner(room_id,payload))
                else:
                    self.ok(self.service.teams.apply_human(room_id, parts[4], payload.get("receipt_id")))
                return
            if len(parts) == 4 and parts[3] == "members":
                member = self.service.add_member(room_id, payload)
                self.ok({"member": member}, status=HTTPStatus.CREATED)
                return
            if len(parts) == 6 and parts[3] == "members" and parts[5] == "state":
                home_id = validate_home_id(parts[4])
                member = self.service.set_member_state(room_id, home_id, payload.get("state"))
                self.ok({"member": member})
                return
            if len(parts) == 6 and parts[3] == "members" and parts[5] == "progress":
                home_id = validate_home_id(parts[4])
                member = self.service.set_member_progress(
                    room_id, home_id, presence=payload.get("presence"),
                    last_read_seq=payload.get("last_read_seq"))
                self.ok({"member": member})
                return
            if len(parts) == 4 and parts[3] == "message-preview":
                self.ok(self.service.preview_message(room_id, payload))
                return
            if len(parts) == 4 and parts[3] == "context":
                room = self.service.update_context(room_id, payload)
                self.ok({"room": room})
                return
            if len(parts) == 4 and parts[3] == "messages":
                result = self.service.post_message(room_id, payload)
                self.ok(result, status=HTTPStatus.CREATED)
                return
            if len(parts) == 4 and parts[3] == "close":
                room = self.service.close_room(
                    room_id, actor_id=payload.get("actor_id"),
                    action=payload.get("action"), receipt_id=payload.get("receipt_id"))
                self.ok({"room": room})
                return
        raise NotFoundError("no such endpoint", code="not_found")


class LocalRoomServer(ThreadingHTTPServer):
    """Windows SO_REUSEADDR would allow a second service to occupy a live room port."""
    import os
    allow_reuse_address = os.name != "nt"


def build_server(
    host: str = "127.0.0.1",
    port: int = 8870,
    service: RoundtableService | None = None,
) -> ThreadingHTTPServer:
    if not is_loopback_host(host):
        raise ValueError(f"roundtable binds loopback only; refused host: {host!r}")
    if service is None:
        from roundtable.store import RoomStore

        service = RoundtableService(RoomStore(_default_data_root()))
    server = LocalRoomServer((host, port), RoundtableHandler)
    server.daemon_threads = True
    server.service = service  # type: ignore[attr-defined]
    return server


def _default_data_root() -> Path:
    return Path.home() / ".paos" / "cat" / "data"


def serve_forever(server: ThreadingHTTPServer) -> None:
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
