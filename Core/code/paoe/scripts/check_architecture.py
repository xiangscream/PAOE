#!/usr/bin/env python3
"""Check a few architectural invariants without starting a service.

These AST/text checks catch old HTTP Project paths or writes in the Registry
readers. They complement behavior tests; AST checks cannot prove all safety
properties, and a successful run is not a production integration test.
"""
from pathlib import Path
import ast

SCRIPTS = Path(__file__).resolve().parent

# 拆开命令声明与执行、身份与归档后，原有的离线约束仍需覆盖每一段。
LOCAL_ENTRY_POINTS = (
    "paos.py", "paos_cli_parser.py", "paos_attention_service.py",
    "paos_attention_home.py", "paos_input_history.py", "paos_mail_lookup.py",
    "paos_mail_claim.py", "paos_registry.py",
    "paos_roster_cli.py", "paos_library_cli.py", "paos_inbox_cli.py",
)
RETIRED_ENDPOINTS = ("/api/projects", "/api/agent/project-progress", "/api/health", "/api/library")


def problems():
    failures = []
    for name in LOCAL_ENTRY_POINTS:
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        if "attention-dashboard-v1-static" in text:
            failures.append(f"{name}: removed UI/server tree still on normal path")
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if any(endpoint in node.value for endpoint in RETIRED_ENDPOINTS):
                failures.append(f"{name}:{node.lineno}: retired Core HTTP dependency")

    tree = ast.parse((SCRIPTS / "paos_registry.py").read_text(encoding="utf-8"))
    # 查询项目只读登记。注册时可以建立目录，查询时不能偷偷补建。
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name not in {"read", "read_record", "_path", "_check"}:
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Call) or not isinstance(child.func, ast.Attribute):
                continue
            if child.func.attr in {"write_text", "write_bytes", "dump", "mkdir", "replace", "rename", "unlink", "link"}:
                failures.append(f"paos_registry.py:{child.lineno}: read/validate must not write")
    return failures


def main():
    errors = problems()
    for error in errors:
        print(error)
    print("Architecture: " + ("FAIL" if errors else "PASS"))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
