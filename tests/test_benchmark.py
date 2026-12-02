import unittest

from tools.benchmark import EXECUTION_LIMITS_SECONDS, _threshold_failures


class BenchmarkThresholdTests(unittest.TestCase):
    def test_thresholds_cover_representative_execution_workloads(self):
        results = {
            "execution_seconds": {
                name: {"median": limit}
                for name, limit in EXECUTION_LIMITS_SECONDS.items()
            }
        }
        self.assertEqual(_threshold_failures(results), [])

    def test_threshold_failure_names_the_regressed_workload(self):
        results = {
            "execution_seconds": {
                name: {"median": limit}
                for name, limit in EXECUTION_LIMITS_SECONDS.items()
            }
        }
        results["execution_seconds"]["collections"]["median"] = 1.0
        failures = _threshold_failures(results)
        self.assertEqual(len(failures), 1)
        self.assertIn("collections", failures[0])


if __name__ == "__main__":
    unittest.main()
