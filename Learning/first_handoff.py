"""Run one local handoff from a clean checkout with Python 3.10+.

两个临时工位共用一次安装登记。下面的 send、claim、result 是真实 CLI。
全程由这个脚本扮演双方，既不绑定会话，也不调用模型。
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

SOURCE = Path(__file__).resolve().parents[1] / "Core/code/personal-agent-os"
sys.path.insert(0, str(SOURCE / "scripts"))

from paos_installation import write_installation_descriptor
from paos_library import ensure_skill_library, ensure_workflow_library, register_library_roots


def prepare(root: Path) -> Path:
    """把方法库、工位名册和运行记录全部指向临时目录，返回专用安装描述。"""
    workflow, skill = root / "workflow", root / "skill"
    ensure_workflow_library(workflow)
    ensure_skill_library(skill)
    libraries = root / "libraries.json"
    register_library_roots(libraries, workflow_root=workflow, skill_root=skill)
    numbers = root / "numbers.json"
    numbers.write_text("{}", encoding="utf-8")
    installation = root / "installation.json"
    write_installation_descriptor(
        installation, source_root=str(SOURCE), data_root=str(root / "data"),
        library_roots_config=str(libraries), agent_numbers_config=str(numbers),
    )
    return installation


def handoff(root: Path) -> None:
    """按原消息号跟完一封校对意见。发件人只能看到已有回执，不能代收件人认领。"""
    installation = prepare(root)
    project = root / "draft"
    project.mkdir()

    def cli(*args: str) -> dict[str, Any]:
        """每次都传同一份安装描述，让发件与查件看到同一套记录。"""
        command = [sys.executable, "-B", "-X", "utf8", str(SOURCE / "scripts/paos.py"),
                   "--installation-file", str(installation), "--json", *args]
        data = subprocess.check_output(command, cwd=root, encoding="utf-8")
        return json.loads(data)

    def status() -> str:
        """从发件人一侧查看唯一收件人的处理状态。"""
        reply = cli("mail", "status", "1001", "proof-1")
        return reply["deliveries"][0]["handoff"]["state"]

    cli("project", "register", "1001", "--root", str(project),
        "--coordinator", "S001", "--home", "S002")
    for seat in ("S001", "S002"):
        cli("workstation", "init", "1001", seat)

    draft = project / "title.md"
    draft.write_text("# 第一次交街\n", encoding="utf-8")
    # 没有 --remind。先让信落地，观察送达与接手之间的差别。
    cli("agent", "send", "1001", "--to", "S002", "--sender-kind", "agent",
        "--sender-id", "S001", "--message-id", "proof-1",
        "--subject", "校对标题", "--body", "请把标题中的错字改正。")
    print("1. 发信后", status())

    source = ("1001", "S002", "proof-1")
    mail = cli("mail", "read", *source)
    print("2. 收件人读到", mail["markdown"].strip().splitlines()[-1])
    claim = cli("mail", "claim", *source)
    print("3. 认领后", status(), claim["task_id"])
    todo = project / "Workstations/S002/TODO.md"
    print(next(line for line in todo.read_text(encoding="utf-8-sig").splitlines()
               if claim["task_id"] in line))

    # 这封信单独创建了任务。若改为关联已有的改稿任务，办完一封信仍可接着改稿。
    corrected = draft.read_text(encoding="utf-8").replace("交街", "交接")
    draft.write_text(corrected, encoding="utf-8")
    result = cli("mail", "result", *source, "--result", "已校对", "--close-task",
                 "--artifact-ref", "title.md")
    print("4. 交付后", status(), result["task_state"], draft.read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    with TemporaryDirectory(prefix="paoe-demo-") as folder:
        handoff(Path(folder).resolve())
