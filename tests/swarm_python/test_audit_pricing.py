import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "template" / "swarmforge" / "scripts"
ENTRYPOINT = SCRIPTS / "swarm_python" / "entrypoints" / "swarm_audit.py"
sys.path.insert(0, str(SCRIPTS))

from swarm_python.audit import pricing  # noqa: E402


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status

    def read(self):
        if isinstance(self.payload, bytes):
            return self.payload
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def usage(input=0, cache_read=0, cache_write=0, thinking=0, output=0):
    return {
        "input": input,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "thinking": thinking,
        "output": output,
    }


class PricingDefaultsTests(unittest.TestCase):
    def test_defaults_contain_the_expected_rates(self):
        data = json.loads(pricing.DEFAULTS_FILE.read_text(encoding="utf-8"))
        models = data["models"]
        expected = {
            "claude-opus-4-5-20251101": (5, 25, 0.5, 6.25),
            "claude-opus-4-5": (5, 25, 0.5, 6.25),
            "claude-opus-5": (5, 25, 0.5, 6.25),
            "claude-opus-4-8": (5, 25, 0.5, 6.25),
            "claude-opus-4-6": (5, 25, 0.5, 6.25),
            "claude-opus-5-5": (4, 20, 0.2, 5),
            "claude-opus-4-7": (5, 25, 0.5, 6.25),
            "claude-sonnet-5-5": (2, 10, 0.1, 2.5),
            "claude-sonnet-5": (2, 10, 0.2, 2.5),
            "claude-sonnet-4-6": (3, 15, 0.3, 3.75),
            "claude-haiku-4-5": (1, 5, 0.1, 1.25),
            "claude-haiku-4-5-20251001": (1, 5, 0.1, 1.25),
            "claude-haiku-5-5": (0.1, 0.5, 0.01, 0.125),
            "claude-fable-5": (10, 50, 1, 12.5),
            "claude-fable-5-1": (10, 50, 0.25, 12.5),
            "claude-fable-5-2": (8, 40, 0.2, 10),
        }
        self.assertEqual(set(models), set(expected))
        for model, (inp, out, cache_read, cache_write) in expected.items():
            self.assertEqual(models[model], {
                "input": inp, "output": out, "cache_read": cache_read, "cache_write": cache_write,
            }, model)


class CostTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / ".swarmforge"
        self.audit = self.state / "audit"

    def write_snapshot(self, models, fetched_at="2026-12-15T10:00:00.000Z"):
        self.audit.mkdir(parents=True, exist_ok=True)
        (self.audit / "pricing.json").write_text(json.dumps({
            "schema_version": 1,
            "source": "https://models.dev/api.json",
            "fetched_at": fetched_at,
            "models": models,
        }), encoding="utf-8")

    def write_override(self, models):
        self.audit.mkdir(parents=True, exist_ok=True)
        (self.audit / "pricing.override.json").write_text(
            json.dumps({"models": models}), encoding="utf-8")

    def test_uses_defaults_when_no_snapshot_or_override_exists(self):
        cost = pricing.estimate_cost(self.state, "claude-sonnet-5-5",
                                     usage(input=1_000_000, output=1_000_000))
        self.assertAlmostEqual(cost, 12.0)

    def test_snapshot_and_override_layer_field_by_field(self):
        self.write_snapshot({"claude-sonnet-5-5": {
            "input": 2, "output": 10, "cache_read": 0.1, "cache_write": 2.5,
        }})
        self.write_override({"claude-sonnet-5-5": {"output": 20}})
        cost = pricing.estimate_cost(
            self.state, "claude-sonnet-5-5",
            usage(input=1_000_000, output=1_000_000, cache_read=1_000_000, cache_write=1_000_000),
        )
        self.assertAlmostEqual(cost, 24.6)

    def test_snapshot_replaces_default_rates_for_that_model(self):
        self.write_snapshot({"claude-sonnet-5-5": {"input": 3, "output": 15}})
        cost = pricing.estimate_cost(self.state, "claude-sonnet-5-5",
                                     usage(input=1_000_000, output=1_000_000, cache_read=1_000_000))
        self.assertAlmostEqual(cost, 18.0)

    def test_thinking_is_billed_at_output_rate_and_missing_fields_count_zero(self):
        cost = pricing.estimate_cost(self.state, "claude-sonnet-5-5",
                                     usage(input=1, output=2, thinking=3))
        self.assertAlmostEqual(cost, (1 * 2 + (2 + 3) * 10) / 1_000_000)

    def test_unknown_model_and_absent_usage_have_no_cost(self):
        no_tokens = {field: None for field in ("input", "cache_read", "cache_write", "thinking", "output")}
        self.assertIsNone(pricing.estimate_cost(self.state, "unknown-model",
                                                usage(input=1_000_000, output=1_000_000)))
        self.assertIsNone(pricing.estimate_cost(self.state, "claude-sonnet-5-5", no_tokens))
        self.assertIsNone(pricing.estimate_cost(self.state, "claude-sonnet-5-5", None))
        self.assertEqual(pricing.resolve_cost(self.state, "unknown-model",
                                              usage(input=1), None), (None, "unknown"))
        self.assertAlmostEqual(pricing.estimate_cost(self.state, "claude-sonnet-5-5", usage()), 0.0)

    def test_model_lookup_is_exact_without_prefix_matching(self):
        self.write_snapshot({"custom-model": {"input": 2, "output": 10}})
        self.assertAlmostEqual(
            pricing.estimate_cost(self.state, "custom-model", usage(input=1_000_000, output=1_000_000)),
            12.0,
        )
        self.assertIsNone(pricing.estimate_cost(self.state, "custom",
                                                usage(input=1_000_000, output=1_000_000)))

    def test_model_needs_input_and_output_rates(self):
        self.assertIsNone(pricing.estimate_cost(self.state, "only-output", usage(input=1)))
        self.write_override({"only-output": {"output": 20}})
        self.assertIsNone(pricing.estimate_cost(self.state, "only-output",
                                                usage(input=1_000_000, output=1_000_000)))
        self.write_override({"only-input": {"input": 2}})
        self.assertIsNone(pricing.estimate_cost(self.state, "only-input",
                                                usage(input=1_000_000, output=1_000_000)))

    def test_reported_cost_wins_and_invalid_reported_falls_back(self):
        self.assertEqual(pricing.resolve_cost(self.state, "claude-sonnet-5-5", usage(), 1.25),
                         (1.25, "reported"))
        self.assertEqual(pricing.resolve_cost(self.state, "claude-sonnet-5-5", usage(), 0.0),
                         (0.0, "reported"))
        cost, source = pricing.resolve_cost(self.state, "claude-sonnet-5-5",
                                            usage(input=1_000_000, output=1_000_000), None)
        self.assertEqual(source, "estimated")
        self.assertAlmostEqual(cost, 12.0)

    def test_override_only_model_with_partial_rates_inherits_defaults(self):
        self.write_override({"claude-sonnet-5-5": {"output": 20}})
        cost = pricing.estimate_cost(self.state, "claude-sonnet-5-5",
                                     usage(input=1_000_000, output=1_000_000))
        self.assertAlmostEqual(cost, 22.0)

    def test_corrupt_snapshot_or_override_is_ignored(self):
        self.audit.mkdir(parents=True, exist_ok=True)
        (self.audit / "pricing.json").write_text("{bad", encoding="utf-8")
        (self.audit / "pricing.override.json").write_text(json.dumps({"models": []}), encoding="utf-8")
        cost = pricing.estimate_cost(self.state, "claude-sonnet-5-5",
                                     usage(input=1_000_000, output=1_000_000))
        self.assertAlmostEqual(cost, 12.0)


class RefreshPricingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / ".swarmforge"
        self.audit = self.state / "audit"

    def existing_snapshot(self):
        self.audit.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "source": "https://models.dev/api.json",
            "fetched_at": "2026-12-15T10:00:00.000Z",
            "models": {"claude-sonnet-5-5": {"input": 2, "output": 10}},
        }
        (self.audit / "pricing.json").write_text(json.dumps(payload), encoding="utf-8")
        return payload

    def models_dev_payload(self):
        return {
            "providers": {
                "anthropic": {
                    "models": {
                        "claude-sonnet-5-5": {
                            "cost": {"input": 3, "output": 15, "cache_read": 0.3, "cache_write": 3.75},
                        },
                        "claude-no-output": {"cost": {"input": 1}},
                        "claude-negative": {"cost": {"input": 1, "output": -1}},
                        "claude-string": {"cost": {"input": "1", "output": 2}},
                        "claude-zero": {"cost": {"input": 0, "output": 0}},
                    },
                },
                "openai": {"models": {"ignored": {"cost": {"input": 1, "output": 2}}}},
            },
        }

    def test_successful_refresh_writes_snapshot_atomically(self):
        with mock.patch("swarm_python.audit.pricing.urllib.request.urlopen",
                        return_value=FakeResponse(self.models_dev_payload())) as urlopen:
            ok = pricing.refresh_pricing(self.state, url="https://example.test/api.json", timeout=5)
        self.assertTrue(ok)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.test/api.json")
        self.assertEqual(request.get_header("User-agent"), pricing.USER_AGENT)
        self.assertNotIn("Python-urllib", request.get_header("User-agent"))
        self.assertEqual(urlopen.call_args.kwargs.get("timeout"), 5)
        snapshot = json.loads((self.audit / "pricing.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["source"], "https://models.dev/api.json")
        self.assertRegex(snapshot["fetched_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        self.assertEqual(snapshot["models"]["claude-sonnet-5-5"], {
            "input": 3, "output": 15, "cache_read": 0.3, "cache_write": 3.75,
        })
        self.assertEqual(snapshot["models"]["claude-zero"], {"input": 0, "output": 0})
        self.assertNotIn("claude-no-output", snapshot["models"])
        self.assertNotIn("claude-negative", snapshot["models"])
        self.assertNotIn("claude-string", snapshot["models"])
        self.assertNotIn("ignored", snapshot["models"])
        self.assertEqual(list(self.audit.glob("*.tmp")), [])

    def test_refresh_reads_providers_at_the_root_like_models_dev(self):
        payload = {
            "anthropic": {
                "models": {
                    "claude-sonnet-5-5": {
                        "cost": {"input": 3, "output": 15, "cache_read": 0.3, "cache_write": 3.75},
                    },
                },
            },
            "openai": {"models": {"ignored": {"cost": {"input": 1, "output": 2}}}},
        }
        with mock.patch("swarm_python.audit.pricing.urllib.request.urlopen",
                        return_value=FakeResponse(payload)):
            ok = pricing.refresh_pricing(self.state, url="https://example.test/api.json")
        self.assertTrue(ok)
        snapshot = json.loads((self.audit / "pricing.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["models"]["claude-sonnet-5-5"], {
            "input": 3, "output": 15, "cache_read": 0.3, "cache_write": 3.75,
        })
        self.assertNotIn("ignored", snapshot["models"])

    def test_refresh_uses_env_url_override_when_url_is_none(self):
        with mock.patch.dict(os.environ, {"SWARMFORGE_PRICING_URL": "https://env.test/api.json"}), \
                mock.patch("swarm_python.audit.pricing.urllib.request.urlopen",
                           return_value=FakeResponse(self.models_dev_payload())) as urlopen:
            ok = pricing.refresh_pricing(self.state)
        self.assertTrue(ok)
        self.assertEqual(urlopen.call_args.args[0].full_url, "https://env.test/api.json")

    def test_failed_refresh_keeps_previous_snapshot_and_logs(self):
        previous = self.existing_snapshot()
        errors = [
            OSError("network down"),
            ValueError("bad json"),
        ]
        for error in errors:
            with mock.patch("swarm_python.audit.pricing.urllib.request.urlopen", side_effect=error):
                ok = pricing.refresh_pricing(self.state, url="https://example.test/api.json")
            self.assertFalse(ok)
            snapshot = json.loads((self.audit / "pricing.json").read_text(encoding="utf-8"))
            self.assertEqual(snapshot, previous)

    def test_invalid_json_http_error_and_weird_schema_fail_and_preserve(self):
        previous = self.existing_snapshot()
        cases = [
            FakeResponse(b"not json"),
            FakeResponse({"providers": {}}),
            FakeResponse({"providers": {"anthropic": {"models": {}}}}),
            FakeResponse([]),
        ]
        from urllib.error import HTTPError, URLError
        for response in cases:
            with mock.patch("swarm_python.audit.pricing.urllib.request.urlopen", return_value=response):
                self.assertFalse(pricing.refresh_pricing(self.state, url="https://example.test/api.json"))
        for error in (HTTPError("https://x", 500, "boom", {}, None), URLError("no")):
            with mock.patch("swarm_python.audit.pricing.urllib.request.urlopen", side_effect=error):
                self.assertFalse(pricing.refresh_pricing(self.state, url="https://example.test/api.json"))
        snapshot = json.loads((self.audit / "pricing.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot, previous)
        log = (self.audit / "audit.log").read_text(encoding="utf-8")
        self.assertEqual(len(log.strip().splitlines()), 6)

    def test_background_refresh_runs_once_and_swallows_errors(self):
        called = threading.Event()
        calls = []

        def fake_refresh(state_dir, url=None, timeout=5):
            calls.append(state_dir)
            called.set()
            raise RuntimeError("boom")

        with mock.patch("swarm_python.audit.pricing.refresh_pricing", side_effect=fake_refresh):
            pricing.start_background_refresh(self.state)
            self.assertTrue(called.wait(2))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], self.state)


class CliPricingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / ".swarmforge"

    def run_cli(self, *args, env=None):
        import subprocess
        environment = dict(os.environ)
        environment.pop("SWARMFORGE_STATE_DIR", None)
        environment.pop("SWARMFORGE_PRICING_URL", None)
        if env:
            environment.update(env)
        return subprocess.run(
            [sys.executable, str(ENTRYPOINT), *args],
            capture_output=True, text=True, env=environment, timeout=20,
        )

    def test_refresh_writes_snapshot_and_exits_zero(self):
        source = Path(self._tmp.name) / "models.json"
        source.write_text(json.dumps({
            "providers": {"anthropic": {"models": {
                "claude-sonnet-5-5": {"cost": {"input": 3, "output": 15}},
            }}},
        }), encoding="utf-8")
        result = self.run_cli(
            "refresh-pricing",
            env={"SWARMFORGE_STATE_DIR": str(self.state), "SWARMFORGE_PRICING_URL": source.as_uri()},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshot = json.loads((self.state / "audit" / "pricing.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["models"]["claude-sonnet-5-5"]["input"], 3)
        self.assertEqual(snapshot["models"]["claude-sonnet-5-5"]["output"], 15)

    def test_refresh_failure_exits_one_and_keeps_snapshot(self):
        snapshot_path = self.state / "audit" / "pricing.json"
        snapshot_path.parent.mkdir(parents=True)
        previous = {
            "schema_version": 1,
            "source": "https://models.dev/api.json",
            "fetched_at": "2026-12-15T10:00:00.000Z",
            "models": {},
        }
        snapshot_path.write_text(json.dumps(previous), encoding="utf-8")
        missing = Path(self._tmp.name) / "missing.json"
        result = self.run_cli(
            "refresh-pricing",
            env={"SWARMFORGE_STATE_DIR": str(self.state), "SWARMFORGE_PRICING_URL": missing.as_uri()},
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(snapshot_path.read_text(encoding="utf-8")), previous)
        self.assertTrue((self.state / "audit" / "audit.log").read_text(encoding="utf-8").strip())
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
