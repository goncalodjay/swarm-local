"""Tests for the unknown-command guard in swarm_cli.main()."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python.entrypoints import swarm_cli  # noqa: E402


def run_cli(*argv):
    err = io.StringIO()
    with mock.patch.object(sys, "argv", ["swarm", *argv]), \
            mock.patch.object(swarm_cli, "run_main") as run_main, \
            contextlib.redirect_stderr(err):
        try:
            swarm_cli.main()
            code = None
        except SystemExit as exc:
            code = exc.code
    return code, err.getvalue(), run_main


class UnknownCommandGuardTests(unittest.TestCase):
    def test_kura_subcommand_suggests_swarm_kura(self):
        for cmd in ("init", "change", "update", "doctor", "update-project"):
            code, err, run_main = run_cli(cmd)
            self.assertEqual(code, 2)
            self.assertIn(f"'swarm {cmd}' is not a swarm command. Did you mean: swarm-kura {cmd}?", err)
            run_main.assert_not_called()

    def test_unknown_word_is_rejected_with_usage(self):
        code, err, run_main = run_cli("nonsense-dir-xyz")
        self.assertEqual(code, 2)
        self.assertIn("unknown command or project directory: nonsense-dir-xyz", err)
        self.assertIn("swarm [project-dir] | tui | plan | stop | --no-tui", err)
        run_main.assert_not_called()

    def test_unknown_flag_is_rejected(self):
        code, err, run_main = run_cli("--bogus")
        self.assertEqual(code, 2)
        self.assertIn("unknown command or project directory: --bogus", err)
        run_main.assert_not_called()

    def test_existing_directory_still_dispatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _err, run_main = run_cli(tmp)
        self.assertIsNone(code)
        run_main.assert_called_once_with(tmp)


if __name__ == "__main__":
    unittest.main()
