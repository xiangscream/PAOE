"""The menu and the on-demand CLI parser must offer the same public arguments."""
import contextlib
from io import StringIO
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code/paoe/scripts"))
from paos_cli_parser import build_parser, parse_command


class SelectedCommand(unittest.TestCase):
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
