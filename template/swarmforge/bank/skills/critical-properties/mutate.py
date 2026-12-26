#!/usr/bin/env python3
"""Run mutmut on some files or functions in a temporary copy of the project.

    python mutate.py src/bank.py::transfer src/codec.py --tests tests/test_bank.py

Run it with the project's Python (the one with mutmut and pytest). It exits 0
when nothing survived, 1 when mutants survived or were left unchecked and 2
when mutation could not run.
"""
import argparse
import configparser
import fnmatch
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

SKIPPED = (".git", ".venv", "venv", "node_modules", "mutants", "__pycache__", ".pytest_cache",
           ".worktrees", ".swarmforge", "swarmforge", "tmp")
# Only these prove the tests noticed the change.
KILLED = ("killed", "timeout", "segfault", "caught by type check")


def mutant_patterns(path: str, function: str) -> list:
    module = path[:-len(".py")].replace("/", ".")
    module = module[len("src."):] if module.startswith("src.") else module
    module = module[:-len(".__init__")] if module.endswith(".__init__") else module
    if not function:
        return [f"{module}.x_*", f"{module}.xǁ*"]
    if "." in function:
        cls, name = function.split(".", 1)
        return [f"{module}.xǁ{cls}ǁ{name}__mutmut_*"]
    return [f"{module}.x_{function}__mutmut_*"]


def configure(copy: Path, files: list, tests: list) -> None:
    pyproject = copy / "pyproject.toml"
    if pyproject.is_file():
        # It would win over the setup.cfg written below.
        kept, skipping = [], False
        for line in pyproject.read_text(encoding="utf-8").splitlines(keepends=True):
            if line.lstrip().startswith("["):
                skipping = line.lstrip().startswith(("[tool.mutmut]", "[tool.mutmut."))
            if not skipping:
                kept.append(line)
        pyproject.write_text("".join(kept), encoding="utf-8")
    sources = sorted({name.split("/")[0] for name in files})
    config = configparser.ConfigParser(interpolation=None)
    config.read(copy / "setup.cfg", encoding="utf-8")
    config["mutmut"] = {
        "source_paths": "\n".join(sources),
        "only_mutate": "\n".join(str(Path(name)) for name in files),
        "also_copy": "\n".join(sorted(p.name for p in copy.iterdir()
                                      if p.name not in sources and p.name != "setup.cfg")),
    }
    if tests:
        config["mutmut"]["pytest_add_cli_args_test_selection"] = "\n".join(tests)
    with open(copy / "setup.cfg", "w", encoding="utf-8") as handle:
        config.write(handle)


def mutmut(copy: Path, arguments: list, timeout=None):
    """(exit code or None on timeout, output) of one mutmut command."""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    log = copy.parent / "mutmut.log"
    with open(log, "w", encoding="utf-8") as handle:
        process = subprocess.Popen([sys.executable, "-m", "mutmut", *arguments], cwd=copy, env=env,
                                   stdout=handle, stderr=subprocess.STDOUT,
                                   start_new_session=os.name != "nt")
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
    return code, log.read_text(encoding="utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser(description="Targeted mutation with mutmut, on a temporary copy.")
    parser.add_argument("targets", nargs="+", metavar="file.py[::function|::Class.method]")
    parser.add_argument("--tests", action="append", default=[], help="test file or folder (repeatable)")
    parser.add_argument("--timeout", type=int, default=600, help="seconds for the whole run")
    parser.add_argument("--project", default=".", help="project root")
    args = parser.parse_args()
    # A killed run must still stop mutmut and remove the copy.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda number, frame: sys.exit(128 + number))
    project = Path(args.project).resolve()

    files, patterns = [], []
    for target in args.targets:
        name, _, function = target.partition("::")
        name = name.replace("\\", "/")
        name = name[2:] if name.startswith("./") else name
        if Path(name).is_absolute() or ".." in name.split("/") or not (project / name).is_file() \
                or not name.endswith(".py"):
            parser.error(f"not a Python file of the project: {name}")
        files.append(name)
        patterns += mutant_patterns(name, function)

    with tempfile.TemporaryDirectory(prefix="mutate-") as tmp:
        copy = Path(tmp) / "project"
        shutil.copytree(project, copy, ignore=shutil.ignore_patterns(*SKIPPED),
                        ignore_dangling_symlinks=True)
        configure(copy, sorted(set(files)), args.tests)
        code, log = mutmut(copy, ["run", *patterns], args.timeout)
        _, listing = mutmut(copy, ["results", "--all", "true"], 120)

    results = []
    for line in listing.splitlines():
        match = re.match(r"\s+(\S+__mutmut_\d+): (.+)$", line)
        if match and _matches(match.group(1), patterns):
            results.append(match.groups())
    checked = [status for _, status in results if status != "not checked"]
    if not checked or (code not in (0, None)):
        print("\n".join(log.splitlines()[-30:]), file=sys.stderr)
        print("mutation did not run: no mutant of the targets was checked"
              + (f" within the {args.timeout}s time limit" if code is None else ""), file=sys.stderr)
        return 2

    killed = sum(status in KILLED for status in checked)
    alive = [(name, status) for name, status in results if status not in KILLED]
    survived = sum(status == "survived" for status in checked)
    print(f"killed: {killed}  survived: {survived}  other: {len(alive) - survived}  total: {len(results)}")
    for name, status in alive:
        print(f"  {status}: {name}")
    if code is None:
        print(f"time limit of {args.timeout}s reached: the mutants 'not checked' prove nothing")
    return 1 if alive else 0


def _matches(name: str, patterns: list) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in patterns)


if __name__ == "__main__":
    sys.exit(main())
