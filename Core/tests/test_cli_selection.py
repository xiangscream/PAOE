"""The menu and the on-demand CLI parser must offer the same public arguments."""
import contextlib
from io import StringIO
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
from paos_cli_parser import build_parser, parse_command


class SelectedCommand(unittest.TestCase):
    def test_help_identifies_real_actions_and_distinguishes_literal_task_input(self):
        def help_text(*args):
            with contextlib.redirect_stdout(StringIO()) as stream, self.assertRaises(SystemExit) as exit:
                parse_command([*args, '-h'])
            self.assertEqual(exit.exception.code,0)
            return stream.getvalue()
        root = help_text()
        for action in ('task resume','task log','context memory','agent send','data prune-versions --keep-stages --dry-run'):
            self.assertIn(action,root)
        task = help_text('task')
        for action in ('link','unlink','accept'):
            self.assertRegex(task,r'(?m)^\s+'+action+r'\s+\S')
        log = help_text('task','log')
        self.assertIn('@文件',log)
        self.assertIn('标准输入',log)
        self.assertIn('条件',help_text('task','link'))
        self.assertNotIn('--assignment-mail', help_text('task','link'))
        self.assertIn('--assignment-mail', help_text('task','unlink'))
        self.assertIn('剩余',help_text('task','accept'))

    def test_command_inside_a_profile_path_is_not_a_command(self):
        argv = ["--installation-file", "agent", "--library-roots-config", "mint",
                "--json", "task", "log", "S012", "T1", "--body", "wake"]
        self.assertEqual(vars(build_parser().parse_args(argv)), vars(parse_command(argv)))

    def test_each_first_level_help_matches_the_full_menu(self):
        menu = build_parser()
        for verb in ("install", "task", "cat", "mint", "mail", "wake", "agent", "attention",
                     "status", "context", "content", "stage", "inbox", "project", "workstation",
                     "team", "peers", "search", "library", "team-plan", "data", "input-cleanup",
                     "health", "orient"):
            with self.subTest(command=verb):
                views = []
                for parse in (menu.parse_args, parse_command):
                    with contextlib.redirect_stdout(StringIO()) as stream, self.assertRaises(SystemExit) as exit:
                        parse([verb, "--help"])
                    self.assertEqual(exit.exception.code, 0)
                    views.append(stream.getvalue())
                self.assertEqual(*views)
