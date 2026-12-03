import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import evaluate_golden


class TestGoldenEvaluation(unittest.TestCase):
    def test_golden_set_has_coverage_across_requested_areas(self):
        cases = json.loads(evaluate_golden.GOLDEN_SET.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cases), 50)
        categories = {case["category"] for case in cases}
        self.assertTrue(
            {"pack", "lag_status", "crash", "web_current", "social_identity_fallback"}
            <= categories
        )
        self.assertTrue(all(case["question"].strip() for case in cases))

    def test_evaluator_checks_route_behavior_and_honest_fallback(self):
        report = evaluate_golden.evaluate()
        self.assertTrue(report["all_cases_passed"], report)
        self.assertEqual(report["question_count"], len(report["cases"]))
        self.assertEqual(report["routing"]["correct"], report["question_count"])
        self.assertEqual(report["behavior"]["correct"], report["question_count"])
        self.assertEqual(report["honest_fallback"]["precision"], 1.0)
        self.assertEqual(report["honest_fallback"]["recall"], 1.0)
        self.assertGreater(report["local_latency_ms"]["p95_nearest_rank"], 0)
        self.assertEqual(
            sum(case["synthetic_web_calls"] for case in report["cases"]),
            sum(
                case["expected_behavior"] == "synthetic_web_dispatch"
                for case in report["cases"]
            ),
        )
        self.assertEqual(report["web_scope"].split(";")[1].strip(), "no web provider or network call")


if __name__ == "__main__":
    unittest.main()
