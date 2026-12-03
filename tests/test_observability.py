import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import devmode
import chat_daemon
from observability import JsonLogger, LocalMetrics, read_snapshot


class TestSafeStructuredLogs(unittest.TestCase):
    def test_json_log_has_standard_fields_and_redacts_secrets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "chat_daemon.out"
            logger = JsonLogger(path)
            logger.write(
                "request NEXA_RCON_PASS=synthetic-rcon-secret",
                player="Alice",
                latency_ms=12.5,
                result="failure",
                config="NEXA_BRAVE_KEY=synthetic-event-brave-secret",
                NEXA_BRAVE_KEY="synthetic-detail-brave-secret",
                header="Authorization: Bearer synthetic-auth-secret",
                webhook="https://discord.com/api/webhooks/123/synthetic-webhook-secret",
                file="/home/synthetic-user/private/config.env",
            )

            serialized = path.read_text(encoding="utf-8")
            record = json.loads(serialized)
            self.assertTrue(record["timestamp"])
            self.assertEqual(record["event"], "request NEXA_RCON_PASS=[REDACTED]")
            self.assertEqual(record["player"], "Alice")
            self.assertEqual(record["latency_ms"], 12.5)
            self.assertEqual(record["result"], "failure")
            for secret in (
                "synthetic-rcon-secret",
                "synthetic-event-brave-secret",
                "synthetic-detail-brave-secret",
                "synthetic-auth-secret",
                "synthetic-webhook-secret",
                "synthetic-user",
                "config.env",
            ):
                self.assertNotIn(secret, serialized)

    def test_chat_log_redacts_credentials_and_sensitive_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "chat_live.log"
            with patch.object(chat_daemon, "CHAT_LIVE", str(path)):
                chat_daemon.append_live(
                    "Alice",
                    "NEXA_SFTP_PASS=synthetic-chat-secret "
                    "https://hooks.slack.com/services/T123/secret "
                    "at /tmp/synthetic-private/file",
                    "2026-12-03 12:00:00",
                )

            serialized = path.read_text(encoding="utf-8")
            for secret in (
                "synthetic-chat-secret",
                "T123/secret",
                "synthetic-private",
            ):
                self.assertNotIn(secret, serialized)

    def test_log_rotation_keeps_only_bounded_current_and_previous_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "chat_daemon.out"
            logger = JsonLogger(path, max_bytes=1024)
            for index in range(20):
                logger.write(f"event-{index}", details="x" * 100)

            self.assertLessEqual(path.stat().st_size, 1024)
            self.assertLessEqual(Path(str(path) + ".old").stat().st_size, 1024)

    def test_existing_text_log_is_safely_migrated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "chat_daemon.out"
            path.write_text(
                "[12:00:00] NEXA_RCON_PASS=synthetic-legacy-secret\n",
                encoding="utf-8",
            )

            JsonLogger(path).write("new event")

            current = path.read_text(encoding="utf-8").splitlines()
            previous = Path(str(path) + ".old").read_text(encoding="utf-8").splitlines()
            self.assertEqual(json.loads(current[0])["event"], "new event")
            self.assertTrue(json.loads(previous[0])["details"]["legacy_redacted"])
            self.assertNotIn("synthetic-legacy-secret", "".join(previous))


class TestLocalMetrics(unittest.TestCase):
    def test_provider_metrics_latency_and_memory_are_bounded(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "observability.json"
            metrics = LocalMetrics(path)
            metrics.set_server_metrics(19.5, 21.3)
            for index in range(150):
                metrics.provider_call(
                    "_modrinth", index + 1, failed=index % 2 == 0
                )

            snapshot = read_snapshot(path)
            self.assertEqual(snapshot["gauges"], {"tps": 19.5, "mspt": 21.3})
            self.assertEqual(snapshot["counters"]["provider_calls"]["modrinth"], 150)
            self.assertEqual(snapshot["counters"]["provider_failures"]["modrinth"], 75)
            self.assertEqual(snapshot["latency"]["count"], 120)
            self.assertLess(path.stat().st_size, 16_384)

    def test_status_redacts_config_credentials_and_filesystem_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            instance = devmode.DevMode(root=Path(temp_dir), service="nexa-chat.service")
            with patch.object(instance, "run", return_value="active"), \
                 patch.object(
                     devmode.config,
                     "resumo",
                     return_value=(
                         "NEXA_RCON_PASS=synthetic-status-secret "
                         "home=/home/synthetic-user/private"
                     ),
                 ), \
                 patch.object(
                     devmode.config,
                     "OBSERVABILITY_FILE",
                     str(Path(temp_dir) / "missing.json"),
                 ):
                serialized = json.dumps(instance.status())

            self.assertNotIn("synthetic-status-secret", serialized)
            self.assertNotIn("synthetic-user", serialized)
            self.assertNotIn(temp_dir, serialized)
            self.assertIn('"tps": null', serialized)


if __name__ == "__main__":
    unittest.main()
