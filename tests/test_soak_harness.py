import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import soak_harness


class TestSyntheticSoak(unittest.TestCase):
    def test_bounded_smoke_exercises_faults_limits_rotation_and_redaction(self):
        report = soak_harness.run_soak(180, wait=False)

        self.assertEqual(report["mode"], "offline-synthetic")
        self.assertEqual(report["attempted_messages"], 300)
        self.assertEqual(report["admitted_messages"], 24)
        self.assertEqual(report["rate_limited_messages"], 276)
        self.assertEqual(report["sftp_disconnects"], 1)
        self.assertEqual(report["sftp_reconnects"], 1)
        self.assertEqual(report["web_captcha_failures"], 3)
        self.assertEqual(report["rcon_action_timeouts"], 3)
        self.assertEqual(report["rcon_action_attempts"], 3)
        self.assertTrue(report["log_rotation_observed"])
        self.assertTrue(report["secret_redaction_verified"])
        self.assertEqual(report["external_calls"], 0)

    def test_duration_is_bounded_to_thirty_minutes(self):
        with self.assertRaisesRegex(ValueError, "between 1 and 1800"):
            soak_harness.run_soak(1801, wait=False)


if __name__ == "__main__":
    unittest.main()
