"""mutate.py cleans up after itself; a fake mutmut stands in for the real one.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "bank" / "skills"
          / "critical-properties" / "mutate.py")
FAKE_MUTMUT = """import os, sys, time
with open(os.environ["FAKE_PID"], "w") as handle:
    handle.write(str(os.getpid()))
time.sleep(60)
"""


def wait_for(condition):
    deadline = time.monotonic() + 20
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.05)
    return condition()


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@unittest.skipIf(os.name == "nt", "POSIX signals")
class MutateTests(unittest.TestCase):
    def test_a_terminated_run_leaves_no_process_and_no_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("project", "fake/mutmut", "temp"):
                (root / name).mkdir(parents=True)
            (root / "project" / "a.py").write_text("x = 1\n", encoding="utf-8")
            (root / "fake" / "mutmut" / "__main__.py").write_text(FAKE_MUTMUT, encoding="utf-8")
            pid_file = root / "pid"
            env = {**os.environ, "PYTHONPATH": str(root / "fake"), "TMPDIR": str(root / "temp"),
                   "FAKE_PID": str(pid_file)}
            run = subprocess.Popen([sys.executable, str(SCRIPT), "a.py"], cwd=root / "project", env=env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.assertTrue(wait_for(lambda: pid_file.is_file() and pid_file.read_text()))
            child = int(pid_file.read_text())
            self.addCleanup(lambda: alive(child) and os.kill(child, signal.SIGKILL))
            run.send_signal(signal.SIGTERM)
            run.wait(timeout=20)
            self.assertTrue(wait_for(lambda: not alive(child)))
            self.assertEqual(list((root / "temp").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
