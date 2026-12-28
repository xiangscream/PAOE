"""按登记的原会话请求提醒，保留投递与受理的区别。宿主协议由 runtime_injection 实现。"""
from __future__ import annotations

import argparse
import paos_inbox as inbox
import json
import sys
import re
from pathlib import Path
from typing import Any

from paos_attention_service import (
    AttentionServiceProblem,
    read_project_mail_input as attention_read_project_mail_input,
    read_source_status as attention_read_source_status,
    request_mail_activation as attention_request_mail_activation,
    resolve_home_by_registry,
)
from paos_cli_identity import _canonical_identity_and_aliases, _rooter_home_root, _session_detail
from paos_cli_io import CliError, text_arg
from paos_contact import load_native_targets, runtime_contact, save_native_targets
from paos_home import HomeProblem
from paos_installation import resolve_installation_path
from paos_mail import parse_mail_frontmatter
from paos_registry import ProjectRegistry
from paos_wake_delivery import (
    target_for_home as _native_target_for_home,
    deliver,
    delivery_data,
    read_reminder,
)
from paos_wakeup import WakeProblem, bind_wakeup
from paos_workstation import posix_windows_drive_locator
from runtime_injection import InjectionError, inject as native_inject


def _remind_via_native(
    *,
    root: Path,
    project: dict[str, Any],
    agent_id: str,
    message_id: str,
    sender_id: str,
    subject: str,
    installation_path: Path | None = None,
    immediate: bool = False,
) -> dict[str, Any]:
    """按本安装的 Home 登记和中央 Contact 向原会话显式提醒一次。"""
    installation_path = installation_path or resolve_installation_path(None)
    route = _rooter_home_root(installation_path)
    if route and agent_id == route[0]:
        # Rooter 身份来自本安装，运行入口走同一 Data Store。
        return _inject_from_contact_store(
            route[1],
            installation_path=installation_path,
            agent_id=agent_id,
            message_id=message_id,
            sender_id=sender_id,
            subject=subject, immediate=immediate,
        )
    if agent_id == "rooter-001":
        return {
            "agent_id": agent_id,
            "state": "manual_required",
            "reason": (
                "Rooter Home 未在本安装登记（installation descriptor 无 "
                "rooter_home）；不伪造 cross-Installation 目标。"
            ),
        }
    invoked_members = {
        str(s.get("id") or "")
        for s in (project.get("sessions") or [])
        if isinstance(s, dict)
    }
    is_cross_project = agent_id not in invoked_members
    contact_home_root = None
    if is_cross_project:
        # 先核对跨项目工位属于所选安装，再使用中央 Contact。
        # registry Home 提供真实 project_root（Windows C:/ 形态），按现有
        # posix_windows_drive_locator 转换为实际可读取的真实磁盘定位。
        try:
            home_ref = resolve_home_by_registry(agent_id, installation_file=str(installation_path))
            project_root_text = str(home_ref.get("project_root") or "").strip()
            contact_home_root = (
                Path(posix_windows_drive_locator(project_root_text))
                if project_root_text else None
            )
        except AttentionServiceProblem as problem:
            return {
                "agent_id": agent_id,
                "state": "manual_required",
                "reason": f"跨 Project Home 未能按 registry 解析：{problem}",
            }
        if contact_home_root is None or not contact_home_root.is_dir():
            return {
                "agent_id": agent_id,
                "state": "manual_required",
                "reason": "跨 Project Home 的 Contact 文件目录真实不存在。",
            }
    else:
        # 本 Project：execute_agent 已经拿到真实 root；无需读全局 registry。
        contact_home_root = Path(root)
    return _inject_from_contact_store(
        contact_home_root,
        installation_path=installation_path,
        agent_id=agent_id,
        message_id=message_id,
        sender_id=sender_id,
        subject=subject, immediate=immediate,
    )


def _inject_from_contact_store(
    contact_home_root: Path,
    *,
    agent_id: str,
    message_id: str,
    sender_id: str,
    subject: str,
    installation_path: Path | None = None,
    immediate: bool = False,
) -> dict[str, Any]:
    from paos_wake_delivery import remind_mail
    return remind_mail(contact_home_root, installation_path=installation_path, agent_id=agent_id,
                       message_id=message_id, sender_id=sender_id, subject=subject, immediate=immediate, sender=native_inject)


def _wake_registered(installation: Path, saved: dict[str, Any]) -> dict[str, Any]:
    """Older Exchange and explicit direct locators already have a durable Notice."""
    item = saved["notice"]
    if item["state"] != "pending" or item.get("read") or item.get("claimed"):
        return saved
    who = item["home_id"]
    key = item["source_kind"] + ":" + item["source_ref"]
    root = installation.parent
    target = _native_target_for_home(load_native_targets(root, installation_path=installation), who, installation)
    receipt = deliver(delivery_data(root, installation), who, key, target,
                      "请从本人工位读取原件：" + key, source_refs=(key,), sender=native_inject)
    return _with_reminders(saved, [receipt])


def _mail_receipt(send_result: dict[str, Any], root: Path, project: dict[str, Any],
                  installation_path: Path, send_remind: bool, immediate: bool = False) -> dict[str, Any]:
    """Both public send commands remind only newly delivered recipients."""
    mail = send_result["mail"]
    # Keep partial repairs local to the newly delivered copies.
    delivered = {entry["recipient_agent_id"] for entry in mail["deliveries"]
                 if (entry.get("state") or entry.get("delivery_state")) == "delivered"}
    delivered.update(route["recipient"] for route in send_result.get("notices", {}).get("external_routes", [])
                     if route["mail_state"] == "delivered")
    recipients = sorted(delivered)
    reminders = [
        _remind_via_native(root=root, project=project, agent_id=who,
                           message_id=mail["message_id"], sender_id=mail.get("sender_id") or "human",
                           subject=mail["subject"], immediate=immediate, installation_path=installation_path)
        for who in recipients if send_remind
    ]
    return _with_reminders({**send_result, "home_deliveries": recipients}, reminders)


def _with_reminders(result: dict[str, Any], reminders: list[dict[str, Any]]) -> dict[str, Any]:
    """Only a fresh acceptance counts. A lost reply stays unknown."""
    new_reminders = [r for r in reminders if not r.get("replayed")]
    confirmed_wake = any(r.get("accepted") is True for r in new_reminders)
    unknown_wake = any(r.get("accepted") is None for r in new_reminders)
    return {
        **result,
        "reminders": reminders,
        "runtime_wake_performed": True if confirmed_wake else None if unknown_wake else False,
    }


def _notify_mail(*, root: Path, project: dict[str, Any], installation_path: Path, message_id: str,
                 agents: list[str], activation_request_id: str) -> dict[str, Any]:
    """Explicit reminder for existing mail. Do not recontact a reader or resend mail."""
    result = attention_request_mail_activation(root=root, project=project, installation_path=installation_path,
        message_id=message_id, agents=agents, activation_request_id=activation_request_id)
    reminders = []
    for row in result["results"]:
        if row["state"] != "activation_requested":
            continue
        who = row["home_id"]
        home = resolve_home_by_registry(who, installation_file=str(installation_path))
        fact = attention_read_source_status(home_ref=home, source_kind="mail", source_ref=message_id,
                                            installation_file=str(installation_path))
        notice = fact.get("notice") or {}
        if notice.get("state") == "pending" and not notice.get("read") and not notice.get("claimed"):
            reminders.append(_remind_via_native(root=root, project=project, installation_path=installation_path,
                agent_id=who, message_id=message_id, sender_id="PAOE", subject=notice["summary"]))
    return _with_reminders(result, reminders)


DEFAULT_WAKE_PROMPT = "检查 Workstation mailbox 或 CAT，并从当前工位继续。"


def load_driver_config(path: str | None) -> dict[str, Any]:
    """Load an optional UTF-8 JSON config file used as native target details."""
    p_path = str(path or "").strip()
    if not p_path:
        return {}
    # The plugin sends the same connection details without a temporary file.
    if p_path == "-":
        data = json.load(sys.stdin)
    else:
        with open(p_path, "r", encoding="utf-8-sig") as file_handle:
            data = json.load(file_handle)
    if not isinstance(data, dict):
        raise CliError("driver-config JSON 必须是 object。", error_code="wake_driver_config_invalid")
    return data


def _verify_wake_source(registry: ProjectRegistry, installation: Path, home_id: str, kind: str,
                        source_ref: str, *, retry_project: str | None = None) -> None:
    """A typed manual reminder can only point to an existing input for this Home."""
    if not source_ref:
        raise CliError("唤醒来源必须包含原件定位。", error_code="wake_source_missing")
    try:
        home = resolve_home_by_registry(home_id, installation_file=str(installation))
        original = attention_read_source_status(home_ref=home, source_kind=kind, source_ref=source_ref,
                                                installation_file=str(installation))
        notice = original.get("notice", {})
        if not notice or notice.get("archived") or notice.get("state") == "handled":
            raise CliError("原输入已退出待处理范围。", error_code="wake_source_not_pending")
        if retry_project is not None:
            if retry_project != (home["project_id"] or "rooter"):
                raise CliError("请在原收件工位恢复原提醒。", error_code="wake_retry_mismatch")
            if notice.get("claimed") or notice.get("read") or notice.get("state") != "pending":
                raise CliError("原工位已读或接手。", error_code="wake_source_not_pending")
        if kind == "mail" and home["home_kind"] == "project_agent":
            _, aliases = _canonical_identity_and_aliases(home_id, installation)
            attention_read_project_mail_input(root=Path(home["project_root"]), project=registry.read(home["project_id"]),
                                              agent_id=home_id, message_id=source_ref, recipient_aliases=aliases)
        if kind == "mail" and home["home_kind"] == "rooter":
            path = Path(home["home_path"]) / "mailbox" / (source_ref + ".md")
            if not re.fullmatch(r"[A-Za-z0-9._-]+", source_ref) or not inbox.exists(path):
                raise CliError("Rooter 工位的原信不可读。", error_code="wake_source_missing")
            meta = parse_mail_frontmatter(inbox.text(path))
            _, aliases = _canonical_identity_and_aliases(home_id, installation)
            if meta.get("message_id") != source_ref or meta.get("recipient_agent_id") not in aliases:
                raise CliError("原信与收件工位不符。", error_code="wake_source_missing")
    except (AttentionServiceProblem, HomeProblem) as error:
        raise CliError(str(error), error_code=error.code, details=error.details) from error


def _stop(root: Path, installation_path: Path, agent_id: str) -> dict[str, Any]:
    """Block future injections for this target; do not imply cancellation."""
    targets = load_native_targets(root, installation_path=installation_path) or {}
    target = _native_target_for_home(targets, agent_id)
    result = {"ok": True, "schema": "paos-wake-action/v1", "action": "stop", "agent_id": agent_id}
    if not target:
        return {**result, "state": "not_configured"}
    stop_file = str(target.get("stop_file") or "").strip()
    if stop_file:
        marker = Path(stop_file)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("PAOS explicit stop marker\n", encoding="utf-8")
        result.update(state="stopped", stop_file=stop_file)
    else:
        result["state"] = "no_stop_file"
    if target.get("runtime") == "dsh":
        result.update(
            native_cancel_supported=False,
            stop_effect="blocks_future_injections_only",
            note="DSH STOP 只阻止后续注入；接收器不支持取消已运行回合。",
        )
    return result


def _trigger(args: argparse.Namespace, registry: ProjectRegistry, root: Path,
             installation_path: Path) -> dict[str, Any]:
    """Use the original durable source when present; a retry must be explicitly requested."""
    message = text_arg(args.prompt, "wake prompt") or DEFAULT_WAKE_PROMPT
    native_model = None
    if getattr(args, "model", None):
        raw_model = str(args.model).strip()
        try:
            parsed = json.loads(raw_model)
        except ValueError:
            parsed = raw_model
        native_model = parsed  # opencode expects dict(providerID/modelID); others expect str
    target = _native_target_for_home(
        load_native_targets(root, installation_path=installation_path) or {}, args.agent_id,
        str(installation_path))
    from uuid import uuid4

    source = str(getattr(args, "source_id", "") or "")
    kind = getattr(args, "source_kind", "manual")
    data = delivery_data(root, installation_path)
    source_kind, _, source_ref = source.partition(":")
    durable = source_kind in {"mail", "cat"} and source.startswith(source_kind + ":")
    key = source if durable else f"{kind}:{source or uuid4().hex}"
    retry = getattr(args, "retry_unsubmitted", False)
    if retry and (kind != "system" or not durable or not source_ref or args.root or args.model):
        raise CliError("恢复提醒须使用原工位、原模型及原持久输入。", error_code="wake_retry_mismatch")
    prior = read_reminder(data, args.agent_id, key) if durable and not retry else None
    if prior is not None:
        receipt = {**prior, "replayed": True}
    else:
        if durable:
            _verify_wake_source(registry, installation_path, args.agent_id, source_kind, source_ref,
                                retry_project=args.project_id if retry else None)
        # Keep the previous refusal on STOP. The driver also checks at submission.
        stop = (target or {}).get("stop_file")
        if retry and stop and Path(posix_windows_drive_locator(stop)).exists():
            raise CliError("原工位已设置 STOP。", error_code="native_stopped")
        if retry and (data / "mint-paused" / args.agent_id).is_file():
            raise CliError("该工位已暂停自动恢复。", error_code="wake_retry_paused")
        receipt = deliver(data, args.agent_id, key, target, message, model=native_model,
                          source_refs=(source,) if source else (), sender=native_inject,
                          retry_unsubmitted=retry)
    return {"ok": True, "schema": "paos-wake-action/v1", "action": "trigger", **receipt}


def execute_wake(
    args: argparse.Namespace,
    registry: ProjectRegistry,
    installation_path: Path | None = None,
) -> dict[str, Any]:
    """Workless wake surface: native-target config + one-shot injection only.

    prepare-current prepares only the caller's registered Codex receiver.
    bind/unbind/status operate the Contact native-target store (no attempt
    machine); trigger writes to the shared delivery ledger. STOP blocks
    subsequent reminders using the existing Contact marker.

    Home-type routing: the installation-registered Rooter Home reads/writes
    only its own native-target store (no Project Session lookup or creation);
    Project Agents keep the existing path.
    """
    installation_path = installation_path or resolve_installation_path(
        getattr(args, "installation_file", None)
    )
    if getattr(args, "agent_id", None):
        args.agent_id = _canonical_identity_and_aliases(
            str(args.agent_id), installation_path)[0]
    if args.wake_command == "prepare-current":
        from codex_receiver_session_start import prepare_current
        from wakeup_native.codex_receiver import ReceiverError

        try:
            message = prepare_current(installation_path=installation_path)
        except (ReceiverError, InjectionError, KeyError) as problem:
            raise CliError(
                str(problem),
                error_code=getattr(problem, "code", "receiver_prepare_failed"),
            ) from None
        return {
            "ok": not message.startswith("receiver_prepare_skipped:"),
            "schema": "paos-wake-action/v1",
            "action": "prepare-current",
            "runtime": "codex",
            "systemMessage": message,
            "reminder_sent": False,
        }
    route = _rooter_home_root(installation_path)
    is_rooter_home = bool(route and args.agent_id == route[0])
    if is_rooter_home:
        root = route[1]
    else:
        project = registry.read(args.project_id)
        root_raw = str(getattr(args, "root", None) or project.get("root_path") or "").strip()
        if not root_raw:
            raise CliError(
                "未提供 --root，且 Project 没有 root_path；无法定位 Contact native-target。",
                error_code="wake_project_root_missing",
            )
        root = Path(posix_windows_drive_locator(root_raw)).expanduser()
    try:
        if args.wake_command == "bind":
            # Portable binding is explicit; never inherit a native session from
            # an old machine's Project JSON, even if historical fields remain.
            if not is_rooter_home:
                _session_detail(project, args.agent_id)
            native_session_id = str(args.native_session_id or "").strip()
            runtime_id = str(args.runtime_id or "").strip() or None
            if not native_session_id:
                raise CliError("bind 需要本机明确的 --native-session-id。",
                               error_code="wake_native_session_missing")
            driver_config = load_driver_config(args.driver_config)
            return {
                "ok": True,
                **bind_wakeup(installation_path=installation_path, root=root, project_id=None if is_rooter_home else args.project_id,
                              agent_id=args.agent_id, runtime_id=runtime_id,
                              native_session_id=native_session_id, driver_name=args.driver,
                              driver_config=driver_config),
            }
        if args.wake_command == "unbind":
            targets = load_native_targets(root, installation_path=installation_path) or {}
            if args.agent_id not in targets:
                return {
                    "ok": True,
                    "schema": "paos-wake-action/v1",
                    "action": "unbind",
                    "status": "not_configured",
                    "agent_id": args.agent_id,
                }
            targets.pop(args.agent_id, None)
            store_path = save_native_targets(root, targets, installation_path=installation_path)
            return {
                "ok": True,
                "schema": "paos-wake-action/v1",
                "action": "unbind",
                "status": "cleared",
                "agent_id": args.agent_id,
                "store": str(store_path),
            }
        if args.wake_command == "status":
            return {
                **runtime_contact(root, args.agent_id, installation_path=installation_path,
                                  request_id=getattr(args, "request_id", "") or ""),
                "ok": True,
                "schema": "paos-wake-status/v1",
                "agent_id": args.agent_id,
                "activation": None,
                "native_turn": {"state": "not_observed"},
            }
        if args.wake_command == "stop":
            return _stop(root, installation_path, args.agent_id)
        if args.wake_command == "trigger":
            return _trigger(args, registry, root, installation_path)
    except CliError:
        raise
    except (InjectionError, WakeProblem, ValueError, OSError) as problem:
        raise CliError(
            f"Wake 命令失败：{problem}",
            error_code=getattr(problem, "code", "wake_operation_failed"),
            details={"detail": str(problem)},
        ) from None

    raise CliError(
        f"Unsupported wake command: {args.wake_command}",
        error_code="unsupported_command",
    )
