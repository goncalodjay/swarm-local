"""Moving the swarm to a Linux machine: the installer's packages, binaries
built for another OS, and projects copied from another path.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python import deps  # noqa: E402
from swarm_python.entrypoints import swarm_cli  # noqa: E402
from swarm_python.git_ops import prepare_worktrees  # noqa: E402

ELF = b"\x7fELF\x02\x01\x01" + b"\0" * 9
MACH_O = b"\xcf\xfa\xed\xfe" + b"\0" * 12
PE = b"MZ\x90\0" + b"\0" * 12


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def shell_function(script, name):
    """The text of one bash function of a script, to run it on its own."""
    lines = Path(script).read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(f"{name}()"))
    end = next(i for i in range(start, len(lines)) if lines[i] == "}" or lines[i].endswith("; }"))
    return "\n".join(lines[start:end + 1])


class Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def binary(self, name, head):
        path = self.tmp / name
        path.write_bytes(head)
        return path


class BinaryOsTests(Tmp):
    def test_each_format_is_recognised(self):
        self.assertEqual(deps.binary_os(self.binary("elf", ELF)), "linux")
        self.assertEqual(deps.binary_os(self.binary("macho", MACH_O)), "darwin")
        self.assertEqual(deps.binary_os(self.binary("pe", PE)), "windows")
        self.assertEqual(deps.binary_os(self.binary("text", b"#!/bin/sh\n")), "")
        self.assertEqual(deps.binary_os(self.tmp / "missing"), "")

    def test_the_shipped_toolchains_match_their_folder(self):
        for triple in ("linux-x64", "linux-arm64", "darwin-arm64", "darwin-x64"):
            tool = REPO / "template" / "toolchain" / triple / "bin" / "gherkin-parser"
            self.assertEqual(deps.binary_os(tool), triple.split("-")[0], triple)

    @unittest.skipIf(shutil.which("bash") is None or os.name == "nt", "needs a POSIX bash")
    def test_doctor_reads_the_same_formats(self):
        fn = shell_function(REPO / "bin" / "swarm-kura", "binary_os")
        for name, head, expected in (("elf", ELF, "linux"), ("macho", MACH_O, "darwin"), ("pe", PE, "windows")):
            out = subprocess.run(["bash", "-c", f'{fn}\nbinary_os "$1"', "_", str(self.binary(name, head))],
                                 capture_output=True, text=True).stdout.strip()
            self.assertEqual(out, expected, name)


class ForeignTuiTests(Tmp):
    def test_a_tui_from_another_os_is_refused_with_the_fix(self):
        tui = self.tmp / ".swarmforge" / "tui"
        tui.mkdir(parents=True)
        (tui / "swarm-tui").write_bytes(MACH_O)
        with mock.patch.object(swarm_cli, "host_platform", return_value=("linux", "x86_64")), \
                mock.patch.object(swarm_cli.os, "execv") as execv, \
                mock.patch.object(swarm_cli, "fail", side_effect=SystemExit) as fail:
            with self.assertRaises(SystemExit):
                swarm_cli.run_tui(str(self.tmp))
        execv.assert_not_called()
        self.assertIn("swarm-kura update --force", fail.call_args[0][0])


class MovedProjectTests(Tmp):
    def test_worktrees_of_a_project_copied_to_another_path_are_repaired(self):
        old = self.tmp / "Users" / "me" / "proj"
        old.mkdir(parents=True)
        git(old, "init", "-q", "-b", "main")
        git(old, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
        git(old, "worktree", "add", "-q", "-b", "swarmforge-coder", str(old / ".worktrees" / "coder"))
        git(old / ".worktrees" / "coder", "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-q", "--allow-empty", "-m", "coder work")
        work = git(old / ".worktrees" / "coder", "rev-parse", "HEAD")

        new = self.tmp / "home" / "me" / "proj"
        new.parent.mkdir(parents=True)
        shutil.move(str(old), str(new))
        coder = new / ".worktrees" / "coder"
        role = SimpleNamespace(role="coder", worktree_name="coder", worktree_path=coder)

        prepare_worktrees(new, [role])

        self.assertEqual(git(coder, "rev-parse", "HEAD"), work)
        self.assertEqual(git(coder, "rev-parse", "--abbrev-ref", "HEAD"), "swarmforge-coder")
        self.assertIn(str(coder.resolve()), git(new, "worktree", "list"))


    def test_a_copy_beside_the_original_does_not_take_its_worktrees(self):
        original = self.tmp / "proj"
        original.mkdir()
        git(original, "init", "-q", "-b", "main")
        git(original, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
        git(original, "worktree", "add", "-q", "-b", "swarmforge-coder", str(original / ".worktrees" / "coder"))
        original_link = (original / ".worktrees" / "coder" / ".git").read_text()

        copy = self.tmp / "proj-copy"
        shutil.copytree(original, copy, symlinks=True)
        coder = copy / ".worktrees" / "coder"
        prepare_worktrees(copy, [SimpleNamespace(role="coder", worktree_name="coder", worktree_path=coder)])

        self.assertEqual((original / ".worktrees" / "coder" / ".git").read_text(), original_link)
        self.assertIn(str((original / ".worktrees" / "coder").resolve()), git(original, "worktree", "list"))
        self.assertEqual(git(original / ".worktrees" / "coder", "rev-parse", "--abbrev-ref", "HEAD"),
                         "swarmforge-coder")
        self.assertIn(str(coder.resolve()), git(copy, "worktree", "list"))
        self.assertEqual(git(coder, "rev-parse", "--abbrev-ref", "HEAD"), "swarmforge-coder")


@unittest.skipIf(shutil.which("bash") is None or os.name == "nt", "needs a POSIX bash")
class InstallerPackageTests(unittest.TestCase):
    def python_package(self, pm):
        fn = shell_function(REPO / "install.sh", "linux_python_pkg")
        return subprocess.run(["bash", "-c", f'LINUX_PM={pm}\n{fn}\nlinux_python_pkg'],
                              capture_output=True, text=True).stdout.strip()

    def test_json_fields_are_read_on_one_line_and_on_many(self):
        fn = shell_function(REPO / "install.sh", "json_field")
        for body in ('{"url":"x","tag_name":"v3.7.2","name":"n"}',
                     '{\n  "url": "x",\n  "tag_name": "v3.7.2",\n  "name": "n"\n}\n'):
            out = subprocess.run(["bash", "-c", f"{fn}\njson_field tag_name"], input=body,
                                 capture_output=True, text=True).stdout.strip()
            self.assertEqual(out, "v3.7.2", body)

    def test_arch_calls_python_python(self):
        self.assertEqual(self.python_package("pacman"), "python")
        for pm in ("apt-get", "dnf", "zypper", "apk"):
            self.assertEqual(self.python_package(pm), "python3", pm)


if __name__ == "__main__":
    unittest.main()
