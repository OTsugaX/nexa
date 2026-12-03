import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import watch_bot as wb
from nexa_core import (
    CircuitOpenError,
    IntentRouter,
    PlayerContextStore,
    ToolBoundary,
    authorize_action,
)


class TestIntentRouter(unittest.TestCase):
    def setUp(self):
        self.router = IntentRouter()

    def test_explicit_intents_are_deterministic_and_confident(self):
        first = self.router.route("NEXA, qual o status do servidor?")
        second = self.router.route("NEXA, qual o status do servidor?")
        self.assertEqual(first, second)
        self.assertEqual(first.name, "status")
        self.assertGreaterEqual(first.confidence, 0.9)

    def test_follow_up_needs_recent_player_context(self):
        self.assertEqual(self.router.route("e agora?").name, "question")
        context = {"last_topic": "lag", "last_ts": time.time()}
        decision = self.router.route("e agora?", context)
        self.assertEqual(decision.name, "follow_up")
        self.assertGreaterEqual(decision.confidence, 0.7)

    def test_unknown_intent_has_zero_confidence(self):
        self.assertEqual(self.router.route("blorp").name, "unknown")
        self.assertEqual(self.router.route("blorp").confidence, 0)


class TestPlayerContextStore(unittest.TestCase):
    def test_context_isolated_and_short_memory_bounded(self):
        now = [100.0]
        store = PlayerContextStore(
            ttl=30, max_players=2, max_messages=2, clock=lambda: now[0]
        )
        store.remember("Alice", "status", "status")
        store.remember("Alice", "lag", "lag")
        alice = store.get("Alice")
        self.assertEqual(alice["last_msgs"], ["status", "lag"])
        self.assertEqual(alice["last_topic"], "lag")
        self.assertIsNone(store.get("Bob"))

        store.remember("Bob", "oi", "saudacao")
        now[0] = 110
        store.remember("Cara", "oi", "saudacao")
        self.assertIsNone(store.get("Alice"))
        self.assertIsNotNone(store.get("Cara"))

    def test_expired_context_is_removed(self):
        now = [100.0]
        store = PlayerContextStore(ttl=10, clock=lambda: now[0])
        store.remember("Alice", "status", "status")
        now[0] = 111
        self.assertIsNone(store.get("Alice"))


class TestToolBoundary(unittest.TestCase):
    def test_read_retry_passes_timeout_and_recovers(self):
        calls = []

        def operation(timeout):
            calls.append(timeout)
            if len(calls) == 1:
                raise TimeoutError("temporary")
            return "ok"

        boundary = ToolBoundary(backoff=0, sleep=lambda _: None)
        self.assertEqual(boundary.run("rcon", operation, timeout=4), "ok")
        self.assertEqual(calls, [4, 4])

    def test_action_requires_authorization_and_is_not_retried(self):
        calls = []

        def operation(timeout):
            calls.append(timeout)
            raise TimeoutError("not retried")

        boundary = ToolBoundary(sleep=lambda _: None)
        with self.assertRaises(PermissionError):
            boundary.run("rcon", operation, risk="action")
        with self.assertRaises(TimeoutError):
            boundary.run(
                "rcon",
                operation,
                risk="action",
                authorization=authorize_action("requested reply"),
            )
        self.assertEqual(calls, [10])

    def test_circuit_opens_and_recovers_after_cooldown(self):
        now = [0.0]
        boundary = ToolBoundary(
            failure_threshold=3,
            reset_timeout=5,
            attempts=1,
            clock=lambda: now[0],
            sleep=lambda _: None,
        )
        for _ in range(3):
            with self.assertRaises(OSError):
                boundary.run("web", lambda _: (_ for _ in ()).throw(OSError("offline")))
        with self.assertRaises(CircuitOpenError):
            boundary.run("web", lambda _: "unreachable")
        now[0] = 6
        self.assertEqual(boundary.run("web", lambda _: "recovered"), "recovered")


class TestRconPolicy(unittest.TestCase):
    def test_blocked_rcon_command_updates_local_metrics(self):
        with patch.object(wb, "METRICS") as metrics:
            with self.assertRaises(PermissionError):
                wb.rcon("kill @e[type=minecraft:item]")

        metrics.increment.assert_called_once_with("blocks")
        metrics.observe_latency.assert_called_once()

    def test_read_is_allowed_and_unknown_command_is_denied(self):
        with patch.object(wb, "_rcon_raw", return_value="online") as raw:
            wb.rcon("list")
        raw.assert_called_once_with("list", 10)
        with self.assertRaises(PermissionError):
            wb.rcon("kill @e[type=minecraft:item]")

    def test_chat_action_requires_explicit_authorization(self):
        with patch.object(wb, "_rcon_raw", return_value="") as raw:
            with self.assertRaises(PermissionError):
                wb.rcon('tellraw @a ["hello"]')
            wb.rcon(
                'tellraw @a ["hello"]',
                authorization=authorize_action("approved bot response"),
            )
        raw.assert_called_once()

    def test_chat_action_is_not_replayed_after_dispatch_failure(self):
        command = 'tellraw @a ["hello"]'
        with patch.object(wb, "_rcon_raw", side_effect=TimeoutError("sent, no reply")) as raw:
            with self.assertRaises(TimeoutError):
                wb.rcon(
                    command,
                    authorization=authorize_action("approved bot response"),
                )
        raw.assert_called_once_with(command, 10)


if __name__ == "__main__":
    unittest.main()
