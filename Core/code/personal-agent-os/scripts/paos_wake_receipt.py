"""把宿主的一次发送结果解释成 PAOE 回执。这里只读输入，不写账、不决定重试。

runtime_injection 负责核对各宿主协议，保留原始错误码和诊断。投递账记录是否
提交，Mint 记录业务检查点是否触发。宿主受理只证明提醒已提交，读信另有依据。
"""

from runtime_injection import InjectionError, InjectionUncertain


# 只按明确的错误码认定离线。比如 DSH 的服务未就绪和 Codex 的预检失败
# 也会带 native_unavailable 状态，扩大 offline 范围会让云桥误获重试资格。
_REJECTIONS = {
    "native_busy": ("not_submitted", "busy"),
    "native_stopped": ("not_submitted", "stopped"),
    "native_unreachable": ("not_submitted", "offline"),
    "native_unavailable": ("not_submitted", "offline"),
    "receiver_connection_refused": ("not_submitted", "offline"),
    "dsh_session_not_found": ("binding_lost", "session_not_found"),
    "opencode_session_not_found": ("binding_lost", "session_not_found"),
    "native_session_not_found": ("binding_lost", "session_not_found"),
}


def failure_receipt(error: InjectionError):
    """保留宿主诊断，另给出投递状态。发送后失去回音时，受理与否仍未知。"""
    # InjectionUncertain 继承 InjectionError，必须先区分，否则超时会变成明确拒绝。
    if isinstance(error, InjectionUncertain):
        return {**error.details(), "state": "uncertain", "reason": str(error), "accepted": None}
    state, reason = _REJECTIONS.get(error.code, ("not_submitted", "rejected"))
    return {**error.details(), "state": state, "reason": reason, "accepted": False, "error": str(error)}


def rejection_kind(receipt):
    """只解释已确认拒绝的记录。旧 Mint 可能仅存宿主状态或错误码，新账只留摘要。"""
    if receipt.get("state") == "binding_lost":
        return "binding_lost"
    # 失绑须有状态为证。旧版的忙碌码则可能在 state 或 error_code 中单独出现。
    if receipt.get("reason") == "busy" or "native_busy" in (receipt.get("state"), receipt.get("error_code")):
        return "busy"
    return "other"


def legacy_wake_receipt(receipt):
    """旧入口未配置或要求人工处理时没有提交。其他缺失的受理字段仍保留未知。"""
    if receipt.get("state") in {"not_configured", "manual_required"}:
        return {**receipt, "accepted": False}
    return receipt
