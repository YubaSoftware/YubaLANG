import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from tools.benchmark import (
    EXECUTION_LIMITS_SECONDS,
    INFORMATIONAL_WORKLOADS,
    SCHEMA_VERSION,
    _build_workloads,
    _change_percent,
    _compare_results,
    _load_baseline,
    _threshold_failures,
)


def _results(medians: dict[str, float]) -> dict:
    return {
        "execution_seconds": {
            name: {"median": median} for name, median in medians.items()
        }
    }


class BenchmarkWorkloadTests(unittest.TestCase):
    def test_workloads_cover_core_project_and_optional_http_workloads(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            without_http = _build_workloads(
                folder, Namespace(iterations=10), None
            )
            self.assertIn("project", without_http)
            self.assertIn("module_loading", without_http)
            self.assertIn("parse_check", without_http)
            self.assertNotIn("http_request", without_http)
            self.assertEqual(without_http["project"].kind, "project")
            self.assertTrue(
                (folder / "project" / "yuba.json").is_file()
            )
            self.assertTrue(
                (folder / "project" / "main.yl").is_file()
            )

            with_http = _build_workloads(
                folder, Namespace(iterations=10), 1234
            )
            self.assertIn("http_request", with_http)


class BenchmarkThresholdTests(unittest.TestCase):
    def test_thresholds_cover_representative_execution_workloads(self):
        results = _results(
            {name: limit for name, limit in EXECUTION_LIMITS_SECONDS.items()}
        )
        self.assertEqual(_threshold_failures(results), [])

    def test_threshold_failure_names_the_regressed_workload(self):
        results = _results(
            {name: limit for name, limit in EXECUTION_LIMITS_SECONDS.items()}
        )
        results["execution_seconds"]["collection_construction"]["median"] = 1.0
        failures = _threshold_failures(results)
        self.assertEqual(len(failures), 1)
        self.assertIn("collection_construction", failures[0])

    def test_gated_and_informational_workloads_are_disjoint(self):
        self.assertFalse(
            set(EXECUTION_LIMITS_SECONDS) & set(INFORMATIONAL_WORKLOADS)
        )

    def test_informational_workloads_do_not_gate(self):
        results = _results({"http_request": 10.0, "startup": 10.0})
        self.assertEqual(_threshold_failures(results), [])

    def test_missing_workloads_do_not_gate(self):
        results = _results({})
        self.assertEqual(_threshold_failures(results), [])


class BenchmarkComparisonTests(unittest.TestCase):
    def test_change_percent_handles_missing_and_zero_baselines(self):
        self.assertEqual(_change_percent(2.0, 1.0), 100.0)
        self.assertIsNone(_change_percent(None, 1.0))
        self.assertIsNone(_change_percent(1.0, None))
        self.assertIsNone(_change_percent(1.0, 0.0))

    def test_compare_results_reports_timing_and_memory_deltas(self):
        current = {
            "schema_version": SCHEMA_VERSION,
            "seconds": {"function_calls": {"median": 0.8}},
            "execution_seconds": {"function_calls": {"median": 0.5}},
            "peak_traced_bytes": {"function_calls": 120},
            "retained_blocks": {"function_calls": 12},
        }
        baseline = {
            "schema_version": SCHEMA_VERSION,
            "seconds": {"function_calls": {"median": 1.0}},
            "execution_seconds": {"function_calls": {"median": 1.0}},
            "peak_traced_bytes": {"function_calls": 100},
            "retained_blocks": {"function_calls": 10},
        }
        comparison = _compare_results(current, baseline, Path("baseline.json"))
        self.assertEqual(comparison["baseline"], "baseline.json")
        self.assertEqual(comparison["missing_workloads"], [])
        self.assertEqual(comparison["extra_workloads"], [])
        values = comparison["workloads"]["function_calls"]
        self.assertAlmostEqual(values["execution_change_percent"], -50.0)
        self.assertAlmostEqual(values["process_change_percent"], -20.0)
        self.assertAlmostEqual(values["peak_traced_bytes_change_percent"], 20.0)
        self.assertAlmostEqual(values["retained_blocks_change_percent"], 20.0)

    def test_compare_results_lists_missing_and_extra_workloads(self):
        current = {
            "schema_version": SCHEMA_VERSION,
            "seconds": {"loops": {"median": 1.0}},
            "execution_seconds": {"loops": {"median": 1.0}},
            "peak_traced_bytes": {"loops": 1},
            "retained_blocks": {"loops": 1},
        }
        baseline = {
            "schema_version": SCHEMA_VERSION,
            "seconds": {"startup": {"median": 1.0}},
            "execution_seconds": {"startup": {"median": 1.0}},
            "peak_traced_bytes": {"startup": 1},
            "retained_blocks": {"startup": 1},
        }
        comparison = _compare_results(current, baseline, Path("baseline.json"))
        self.assertEqual(comparison["missing_workloads"], ["startup"])
        self.assertEqual(comparison["extra_workloads"], ["loops"])
        self.assertEqual(comparison["workloads"], {})

    def test_load_baseline_rejects_unknown_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "baseline.json"
            path.write_text(
                json.dumps({
                    "schema_version": SCHEMA_VERSION + 1,
                    "seconds": {},
                    "execution_seconds": {},
                }),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "does not match"):
                _load_baseline(path)


if __name__ == "__main__":
    unittest.main()
