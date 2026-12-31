"""Every handoff between agents carries a summary for the human, and the
daemon keeps them all in .swarmforge/history/ for the TUI.

Run from the repo root:  python3 -m unittest discover -s tests/swarm_python
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "template" / "swarmforge" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from swarm_python import history  # noqa: E402

GOOD = """Re-read your role and constitution.

merge_and_process coder 7470b99bc3

## Cambios
- src/http/auth.ts: valida la API key antes de llamar al banco.

## Decisiones
- 401 con AUTH_INVALID.

## Pendientes
- Ninguno.
"""


class SummaryTests(unittest.TestCase):
    def test_a_changes_section_with_items_is_a_summary(self):
        self.assertEqual(history.summary_errors(GOOD), [])

    def test_english_and_defects_headings_are_accepted(self):
        self.assertEqual(history.summary_errors("## Changes\n- a.ts: x\n"), [])
        self.assertEqual(history.summary_errors("### Defectos:\n1. falta validar\n"), [])

    def test_free_text_or_an_empty_section_is_refused(self):
        for body in ("", "listo, revisalo", "## Cambios\n\n## Pendientes\n- nada\n"):
            errors = history.summary_errors(body)
            self.assertEqual(len(errors), 1, body)
            self.assertIn("## Cambios", errors[0])

    def test_the_wake_up_boilerplate_is_dropped(self):
        body = history.clean_body(GOOD)
        self.assertTrue(body.startswith("## Cambios"))
        self.assertNotIn("merge_and_process", body)


class RecordTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name)

    def test_each_delivery_is_appended_and_written_as_markdown(self):
        headers = {"type": "git_handoff", "task": "login", "commit": "7470b99bc3"}
        history.record(self.state, "coder", headers, ["reviewer"], GOOD, at="2026-12-03T10:00:00Z")
        history.record(self.state, "reviewer", {**headers, "verdict": "pass"}, ["architect"], GOOD)
        entries = history.read(self.state)
        self.assertEqual([e["from"] for e in entries], ["coder", "reviewer"])
        self.assertEqual(entries[1]["verdict"], "pass")
        self.assertTrue(entries[0]["body"].startswith("## Cambios"))
        files = sorted(p.name for p in (self.state / "history" / "login").iterdir())
        self.assertEqual(files, ["001-coder-to-reviewer.md", "002-reviewer-to-architect.md"])
        text = (self.state / "history" / "login" / files[0]).read_text()
        self.assertIn("# coder → reviewer: login", text)
        self.assertIn("valida la API key", text)

    def test_same_slice_slug_in_two_plans_has_separate_history(self):
        for plan_id in ("first", "second"):
            history.record(self.state, "coder-1", {
                "type": "git_handoff", "task": "login", "plan_id": plan_id,
            }, ["reviewer-1"], "## Changes\n- tests\n\n## Pending\n- follow up\n")
        self.assertEqual([entry["plan_id"] for entry in history.read(self.state)], ["first", "second"])
        for plan_id in ("first", "second"):
            path = self.state / "history" / "plans" / plan_id / "login" / "001-coder-1-to-reviewer-1.md"
            self.assertIn(f"- plan_id: {plan_id}", path.read_text())
        backlog = (self.state / history.BACKLOG_FILE).read_text()
        self.assertIn("## first/login\n- follow up", backlog)
        self.assertIn("## second/login\n- follow up", backlog)

    def test_valid_lane_ids_that_share_a_long_prefix_keep_distinct_history(self):
        prefix = "a" * 60
        for plan_id, task in ((prefix + "-one", prefix + "-first"),
                              (prefix + "-one", prefix + "-last"),
                              (prefix + "-two", prefix + "-first")):
            history.record(self.state, "coder-1", {"type": "git_handoff", "plan_id": plan_id, "task": task},
                           ["reviewer-1"], "## Changes\n- tests\n")
            path = self.state / "history" / "plans" / plan_id / task / "001-coder-1-to-reviewer-1.md"
            self.assertTrue(path.is_file(), path)

    def test_lane_note_is_visible_under_each_slice_it_addresses(self):
        history.record(self.state, "specifier", {
            "type": "note", "message": "Clarification", "plan_id": "checkout",
            "lane-1-task": "login", "lane-2-task": "search",
        }, ["coder-1", "reviewer-2"], "Clarification")
        entry, = history.read(self.state)
        self.assertEqual(entry["plan_id"], "checkout")
        self.assertEqual(entry["tasks"], ["login", "search"])
        base = self.state / "history" / "plans" / "checkout"
        for task in ("login", "search"):
            path, = (base / task).glob("*.md")
            self.assertIn("Clarification", path.read_text())
        self.assertFalse((base / "general").exists())

    def test_notes_go_to_a_general_folder(self):
        history.record(self.state, "architect", {"type": "note", "message": "plan listo"}, ["specifier"], "plan listo")
        self.assertTrue((self.state / "history" / "general" / "001-architect-to-specifier.md").exists())

    def test_a_corrupt_line_is_skipped(self):
        history.record(self.state, "coder", {"type": "note", "message": "x"}, ["reviewer"], "x")
        with (self.state / "history" / "history.jsonl").open("a") as f:
            f.write("{not json\n")
        self.assertEqual(len(history.read(self.state)), 1)
        json.loads((self.state / "history" / "history.jsonl").read_text().splitlines()[0])


if __name__ == "__main__":
    unittest.main()
