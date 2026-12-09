"""The plan, not the architect, decides which features get the full audit.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_plan as base  # noqa: E402
from swarm_python import plan as planlib  # noqa: E402


@mock.patch("swarm_python.entrypoints.swarm_handoff.role_known", return_value=True)
@mock.patch("swarm_python.handoff.validate.role_known", return_value=True)
class SecurityAuditTests(base.PlanTestCase):
    send = base.LifecycleTests.send
    force = base.LifecycleTests.force
    outbox = base.LifecycleTests.outbox

    def setUp(self):
        super().setUp()
        self.root = Path(self._tmp.name) / "proj"
        self.head = base.init_repo(self.root)
        self.dir = self.root / ".swarmforge" / "plan"
        base.write_plan(self.dir, base.make_plan([
            base.feature("a"), base.feature("b", ["a"], security_audit="full")]))
        self.draft = self.root / "draft.txt"

    def delivered(self, task):
        self.force("review", task)
        code, _, err = self.send("reviewer", "architect", task=task, verdict="pass")
        self.assertEqual(code, 0, err)
        return self.outbox()[-1].read_text(encoding="utf-8")

    def test_a_feature_is_focused_unless_the_plan_says_full(self, *_):
        text = self.delivered("a")
        self.assertIn("SECURITY_AUDIT: focused", text)
        self.assertNotIn("Audit directory", text)

    def test_a_full_feature_tells_the_architect_where_to_write(self, *_):
        text = self.delivered("b")
        self.assertIn("SECURITY_AUDIT: full", text)
        self.assertIn(str(planlib.security_audit(self.dir, "b")[1]), text)

    def test_a_full_feature_cannot_complete_without_its_report(self, *_):
        self.force("arch", "b")
        code, _, err = self.send("architect", "specifier", task="b")
        self.assertEqual(code, 2)
        self.assertIn("requires the full security audit", err)

        audit_dir = planlib.security_audit(self.dir, "b")[1]
        audit_dir.mkdir(parents=True)
        for name in planlib.FULL_AUDIT_ARTIFACTS:
            (audit_dir / name).write_text("x", encoding="utf-8")
        code, _, err = self.send("architect", "specifier", task="b")
        self.assertEqual(code, 0, err)

    def test_a_focused_feature_completes_without_artifacts(self, *_):
        self.force("arch", "a")
        code, _, err = self.send("architect", "specifier", task="a")
        self.assertEqual(code, 0, err)

    def test_an_unknown_mode_is_rejected(self, *_):
        plan = planlib.load(self.dir)
        plan["features"][0]["security_audit"] = "deep"
        errors, _warnings = planlib.validate(plan, self.dir)
        self.assertTrue(any("security_audit" in e for e in errors), errors)

    def test_changing_the_mode_needs_a_new_approval(self, *_):
        before = planlib.content_hash(self.dir)
        self.force("pending", "a", security_audit="full")
        self.assertNotEqual(before, planlib.content_hash(self.dir))


if __name__ == "__main__":
    unittest.main()
