"""Run the public quick start exactly as a reader would, without a live Home."""
from pathlib import Path
import subprocess
import sys
import unittest


class FirstHandoffTests(unittest.TestCase):
    def test_quickstart_records_a_task_before_returning_the_result(self) -> None:
        """核对收件、本人 TODO 与交付顺序。任务号由程序生成，不固化算法。"""
        output = subprocess.check_output(
            [sys.executable, "-B", "-X", "utf8", "Learning/first_handoff.py"],
            cwd=Path(__file__).resolve().parents[1], encoding="utf-8", timeout=90,
        )
        sent, body, claim, task, result = output.splitlines()
        self.assertIn("awaiting_claim", sent)
        self.assertIn("校对", task)
        self.assertIn("错字", body)
        self.assertIn(" claimed ", claim)
        self.assertIn(claim.split()[-1], task)
        self.assertIn("resolved done", result)
        self.assertIn("第一次交接", result)
