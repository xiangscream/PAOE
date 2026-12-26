"""命令的输入输出边界。正文与 TODO 对空白的要求不同，只有 CAT 使用 HTTP 客户端。"""
from __future__ import annotations

import json
import locale
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit



class CliError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        error_code: str = "",
        hint: str = "",
        details: dict[str, Any] | None = None,
        operation_id: str | None = None,
        revision: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.error_code = error_code
        self.hint = hint
        self.details = dict(details or {})
        self.operation_id = operation_id
        self.revision = revision

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": False,
            "error": str(self),
            "error_code": self.error_code or "cli_error",
            "hint": self.hint,
            "details": self.details,
        }
        if self.status is not None:
            result["status"] = self.status
        if self.operation_id:
            result["operation_id"] = self.operation_id
        if self.revision is not None:
            result["revision"] = self.revision
        return result


class RestClient:
    def __init__(self, base_url: str, timeout: float = 8.0, *, service: str = "PAOS") -> None:
        self.base_url = normalize_base_url(base_url, "base URL")
        self.timeout = timeout
        self.service = service

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from urllib.error import HTTPError, URLError
        from urllib.request import Request, urlopen

        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            body: dict[str, Any] = {}
            try:
                candidate = json.loads(raw)
                if isinstance(candidate, dict):
                    body = candidate
            except json.JSONDecodeError:
                pass
            error = body.get("error")
            message = str(error.get("message") if isinstance(error, dict) else error or raw or exc)
            details = body.get("details")
            if not isinstance(details, dict):
                details = {}
            raise CliError(
                message,
                status=exc.code,
                error_code=str(error.get("code") if isinstance(error, dict) else body.get("error_code") or "http_error"),
                hint=str(body.get("hint") or ""),
                details=details,
            ) from exc
        except URLError as exc:
            raise CliError(
                f"{self.service} unreachable: {exc.reason}",
                error_code="unreachable",
                hint=f"Check that {self.service} is running and that the configured base URL is reachable.",
            ) from exc
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CliError(
                f"{self.service} returned non-JSON response",
                error_code="invalid_response",
            ) from exc
        if not isinstance(body, dict):
            raise CliError(
                f"{self.service} returned a non-object JSON response",
                error_code="invalid_response",
            )
        return body


def normalize_base_url(value: str, label: str) -> str:
    text = str(value or "").strip().rstrip("/")
    parsed = urlsplit(text)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise CliError(
            f"{label} must be an http(s) origin such as http://127.0.0.1:8766",
            error_code="invalid_base_url",
        )
    return f"{parsed.scheme}://{parsed.netloc}"


def _decode_stdin_bytes(data: bytes, label: str) -> str:
    """Decode native CLI stdin without inheriting surrogateescape artifacts.

    UTF-8 is the PAOS interchange default. Common Windows native-pipe
    encodings are accepted only as strict fallbacks when the bytes are not
    valid UTF-8.
    """
    if not data:
        return ""

    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass

    candidates: list[str] = ["utf-8"]
    stream_encoding = str(getattr(sys.stdin, "encoding", "") or "").strip()
    if stream_encoding:
        candidates.append(stream_encoding)
    try:
        preferred = locale.getpreferredencoding(False)
    except locale.Error:
        preferred = ""
    if preferred:
        candidates.append(preferred)
    if os.name == "nt":
        candidates.append("mbcs")

    seen: set[str] = set()
    for encoding in candidates:
        key = encoding.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        try:
            return data.decode(encoding, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue

    raise CliError(
        f"Cannot decode {label} from stdin as UTF-8/native Windows text",
        error_code="text_input_encoding_error",
        hint="Pipe UTF-8 text or use @FILE with a UTF-8 file.",
    )


def _read_stdin_text(label: str) -> str:
    stream = sys.stdin
    binary = getattr(stream, "buffer", None)
    if binary is not None:
        try:
            data = binary.read()
        except OSError as exc:
            raise CliError(
                f"Cannot read {label} from stdin",
                error_code="text_input_error",
            ) from exc
        return _decode_stdin_bytes(data, label)

    # StringIO/test/custom streams have no binary buffer. If a text wrapper
    # already produced surrogateescape code points, recover the original
    # bytes and run them through the same strict decoder.
    text = stream.read()
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        encoding = str(getattr(stream, "encoding", "") or "utf-8")
        try:
            data = text.encode(encoding, errors="surrogateescape")
        except (LookupError, UnicodeEncodeError) as exc:
            raise CliError(
                f"Cannot recover {label} stdin bytes",
                error_code="text_input_encoding_error",
            ) from exc
        return _decode_stdin_bytes(data, label)
    return text

def _text(value: str | None, label: str, *, required: bool, preserve: bool) -> str:
    raw = "" if value is None else str(value)
    if raw == "-":
        text = _read_stdin_text(label)
    elif raw.startswith("@@"):
        text = raw[1:]
    elif raw.startswith("@"):
        path = Path(raw[1:]).expanduser()
        try:
            text = path.read_bytes().decode("utf-8") if preserve else path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError(f"Cannot read {label} from {path}", error_code="text_input_error") from exc
        except UnicodeError as exc:
            if not preserve:
                raise
            raise CliError(f"Cannot decode {label} from {path} as UTF-8",
                           error_code="text_input_encoding_error") from exc
    else:
        text = raw
    if required and not text.strip():
        raise CliError(f"{label} cannot be empty", error_code="text_input_error")
    return text if preserve else text.strip()


def text_arg(value: str | None, label: str, *, required: bool = False) -> str:
    """Resolve a literal, @file or stdin, stripping outer whitespace."""
    return _text(value, label, required=required, preserve=False)


def todo_text_arg(value: str | None, label: str, *, required: bool = False) -> str:
    """A full TODO edit must retain the author's whitespace and line endings."""
    return _text(value, label, required=required, preserve=True)
