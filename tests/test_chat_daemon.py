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

    def test_monitor_marks_metrics_unavailable_for_empty_or_malformed_output(self):
        for output in (
            "",
            "server response unavailable",
            "19 TPS\nnot-a-number ms per tick",
            "19.2.3 TPS\n52 ms per tick",
        ):
            with self.subTest(output=output), \
                 patch.object(chat_daemon.wb, "rcon", return_value=output), \
                 patch.object(chat_daemon.METRICS, "set_server_metrics") as metrics:
                chat_daemon.monitor()

            metrics.assert_called_once_with(None, None)


class TestSftpLogReads(unittest.TestCase):
    def test_reads_are_bounded_and_partial_lines_are_reassembled(self):
        sftp = FakeSFTP(b"first\nsec")
        lines, offset, pending, discarding = chat_daemon.read_log_chunk(
            sftp, 0, limit=7
        )
        self.assertEqual(lines, ["first"])
        self.assertEqual((offset, pending, discarding), (7, b"s", False))
        self.assertLessEqual(sftp.files[-1].read_sizes[-1], 7)

        sftp.data += b"ond\nthird\n"
        lines, offset, pending, discarding = chat_daemon.read_log_chunk(
            sftp, offset, pending, limit=7
        )
        self.assertEqual(lines, ["second"])
        self.assertEqual(pending, b"t")
        self.assertFalse(discarding)
        lines, offset, pending, discarding = chat_daemon.read_log_chunk(
            sftp, offset, pending, limit=7
        )
        self.assertEqual(lines, ["third"])
        self.assertEqual(offset, len(sftp.data))
        self.assertFalse(discarding)

    def test_rotation_discards_old_partial_tail_and_restarts_at_zero(self):
        sftp = FakeSFTP(b"new log\n")
        lines, offset, pending, discarding = chat_daemon.read_log_chunk(
            sftp, 100, b"old partial", limit=8
        )
        self.assertEqual(lines, ["new log"])
        self.assertEqual((offset, pending, discarding), (8, b"", False))

    def test_oversized_unterminated_line_is_discarded_until_next_valid_line(self):
        sftp = FakeSFTP(b"x" * 50_000)
        with patch.object(chat_daemon, "LOG_LINE_LIMIT", 32):
            offset = 0
            pending = b""
            discarding = False
            while offset < len(sftp.data):
                lines, offset, pending, discarding = chat_daemon.read_log_chunk(
                    sftp, offset, pending, discarding, limit=13
                )
                self.assertEqual(lines, [])
                self.assertLessEqual(len(pending), 32)
            self.assertEqual(pending, b"")
            self.assertTrue(discarding)

            sftp.data += b"\nnormal line\n"
            lines, offset, pending, discarding = chat_daemon.read_log_chunk(
                sftp, offset, pending, discarding, limit=13
            )
            while offset < len(sftp.data):
                more, offset, pending, discarding = chat_daemon.read_log_chunk(
                    sftp, offset, pending, discarding, limit=13
                )
                lines.extend(more)

        self.assertEqual(lines, ["normal line"])
        self.assertEqual(pending, b"")
        self.assertFalse(discarding)
        self.assertEqual(offset, len(sftp.data))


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


if __name__ == "__main__":
    unittest.main()
