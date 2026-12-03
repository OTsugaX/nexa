import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import chat_daemon


class FakeRemoteFile:
    def __init__(self, data):
        self.data = data
        self.position = 0
        self.read_sizes = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def seek(self, offset):
        self.position = offset

    def read(self, size=-1):
        self.read_sizes.append(size)
        if size < 0:
            size = len(self.data) - self.position
        result = self.data[self.position:self.position + size]
        self.position += len(result)
        return result


class FakeSFTP:
    def __init__(self, data):
        self.data = data
        self.files = []

    def stat(self, _path):
        return SimpleNamespace(st_size=len(self.data))

    def open(self, _path, _mode):
        remote_file = FakeRemoteFile(self.data)
        self.files.append(remote_file)
        return remote_file


class TestReconnectBackoff(unittest.TestCase):
    def test_exponential_jitter_is_bounded_and_resettable(self):
        bounds = []

        def midpoint(low, high):
            bounds.append((low, high))
            return high / 2

        backoff = chat_daemon.ReconnectBackoff(base=1, maximum=3, jitter=midpoint)
        self.assertEqual([backoff.next_delay() for _ in range(4)], [0.5, 1, 1.5, 1.5])
        self.assertEqual([high for _low, high in bounds], [1, 2, 3, 3])
        backoff.reset()
        self.assertEqual(backoff.next_delay(), 0.5)


class TestServerMetrics(unittest.TestCase):
    def test_monitor_updates_tps_and_mspt_metrics(self):
        with patch.object(chat_daemon.wb, "rcon", return_value="19 TPS\n52 ms per tick"), \
             patch.object(chat_daemon.METRICS, "set_server_metrics") as metrics:
            chat_daemon.monitor()

        metrics.assert_called_once_with(19.0, 52.0)


class TestSftpLogReads(unittest.TestCase):
    def test_reads_are_bounded_and_partial_lines_are_reassembled(self):
        sftp = FakeSFTP(b"first\nsec")
        lines, offset, pending = chat_daemon.read_log_chunk(sftp, 0, limit=7)
        self.assertEqual(lines, ["first"])
        self.assertEqual((offset, pending), (7, b"s"))
        self.assertLessEqual(sftp.files[-1].read_sizes[-1], 7)

        sftp.data += b"ond\nthird\n"
        lines, offset, pending = chat_daemon.read_log_chunk(
            sftp, offset, pending, limit=7
        )
        self.assertEqual(lines, ["second"])
        self.assertEqual(pending, b"t")
        lines, offset, pending = chat_daemon.read_log_chunk(
            sftp, offset, pending, limit=7
        )
        self.assertEqual(lines, ["third"])
        self.assertEqual(offset, len(sftp.data))

    def test_rotation_discards_old_partial_tail_and_restarts_at_zero(self):
        sftp = FakeSFTP(b"new log\n")
        lines, offset, pending = chat_daemon.read_log_chunk(
            sftp, 100, b"old partial", limit=8
        )
        self.assertEqual(lines, ["new log"])
        self.assertEqual((offset, pending), (8, b""))

    def test_invalid_utf8_is_replaced_without_losing_partial_line(self):
        sftp = FakeSFTP(b"broken-\xff\npartial")
        lines, offset, pending = chat_daemon.read_log_chunk(sftp, 0)
        self.assertEqual(lines, ["broken-\ufffd"])
        self.assertEqual(pending, b"partial")

        sftp.data += b"-line\n"
        lines, _offset, pending = chat_daemon.read_log_chunk(sftp, offset, pending)
        self.assertEqual(lines, ["partial-line"])
        self.assertEqual(pending, b"")

    def test_disconnect_error_is_visible_and_a_new_connection_can_read(self):
        class DisconnectedSFTP(FakeSFTP):
            def open(self, _path, _mode):
                raise OSError("synthetic disconnect")

        with self.assertRaisesRegex(OSError, "synthetic disconnect"):
            chat_daemon.read_log_chunk(DisconnectedSFTP(b"lost\n"), 0)

        recovered = FakeSFTP(b"recovered\n")
        lines, offset, pending = chat_daemon.read_log_chunk(recovered, 0)
        self.assertEqual(lines, ["recovered"])
        self.assertEqual((offset, pending), (10, b""))

    def test_daemon_reconnects_after_sftp_connect_failure(self):
        class EmptySFTP(FakeSFTP):
            def listdir_attr(self, _path):
                return []

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            fake = EmptySFTP(b"")
            connect_calls = []

            def connect_then_recover():
                connect_calls.append(True)
                if len(connect_calls) == 1:
                    raise OSError("synthetic disconnect")
                return fake, None

            sleep_calls = []

            def stop_after_recovery(delay):
                sleep_calls.append(delay)
                if len(sleep_calls) == 3:
                    raise KeyboardInterrupt

            paths = {
                "PIDFILE": root / "nexa.pid",
                "HEARTBEAT": root / "heartbeat",
                "STATE_FILE": root / "state.json",
                "CHAT_LIVE": root / "chat.log",
                "MENTION_LOG": root / "mentions.log",
                "REPLY_LOG": root / "replies.log",
            }
            with (
                patch.object(chat_daemon.config, "garantir_dirs"),
                patch.object(chat_daemon, "carregar_estado", return_value={}),
                patch.object(chat_daemon, "connect", side_effect=connect_then_recover),
                patch.object(chat_daemon, "log") as log,
                patch.object(chat_daemon.METRICS, "increment") as increment,
                patch.object(chat_daemon.random, "uniform", return_value=0.25),
                patch.object(chat_daemon.time, "sleep", side_effect=stop_after_recovery),
                patch.multiple(chat_daemon, **{key: str(value) for key, value in paths.items()}),
            ):
                with self.assertRaises(KeyboardInterrupt):
                    chat_daemon.main()

            self.assertEqual(len(connect_calls), 2)
            self.assertEqual(len(sleep_calls), 3)
            self.assertEqual(sleep_calls[0], 0.25)
            self.assertEqual(sleep_calls[1], chat_daemon.POLL)
            self.assertEqual(sleep_calls[2], chat_daemon.POLL)
            increment.assert_called_once_with("reconnections")
            self.assertTrue(
                any(call.args[0] == "SFTP reconnection scheduled" for call in log.call_args_list)
            )


class TestStateRecovery(unittest.TestCase):
    def test_corrupt_state_is_quarantined_and_original_bytes_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "agent_state.json"
            original = b'{"cooldowns": '
            state_path.write_bytes(original)
            with (
                patch.object(chat_daemon, "STATE_FILE", str(state_path)),
                patch.object(chat_daemon, "log") as log,
            ):
                self.assertEqual(chat_daemon.carregar_estado(), {})

            quarantined = list(Path(temp_dir).glob("agent_state.json.corrupt-*"))
            self.assertEqual(len(quarantined), 1)
            self.assertEqual(quarantined[0].read_bytes(), original)
            self.assertFalse(state_path.exists())
            log.assert_called_once()
            self.assertIn("corrompido", log.call_args.args[0])

    def test_unrelated_state_io_errors_are_not_hidden(self):
        with patch("builtins.open", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                chat_daemon.carregar_estado()


class TestChatRateLimit(unittest.TestCase):
    def test_one_hundred_messages_per_minute_are_capped_by_sliding_window(self):
        attempts = {}
        accepted = 0
        blocked = 0
        for index in range(100):
            timestamp = index * 60 / 100
            if chat_daemon.admit_chat_message(attempts, "SyntheticPlayer", timestamp):
                accepted += 1
            else:
                blocked += 1

        self.assertEqual((accepted, blocked), (8, 92))

    def test_rate_limit_releases_messages_after_window_expires(self):
        attempts = {}
        for timestamp in range(chat_daemon.CHAT_RATE_LIMIT):
            self.assertTrue(chat_daemon.admit_chat_message(attempts, "Player", timestamp))
        self.assertFalse(chat_daemon.admit_chat_message(attempts, "Player", 59))
        self.assertTrue(chat_daemon.admit_chat_message(attempts, "Player", 60))


if __name__ == "__main__":
    unittest.main()
