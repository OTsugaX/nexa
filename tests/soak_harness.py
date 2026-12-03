#!/usr/bin/env python3
"""Offline synthetic traffic soak; defaults to a real 30-minute run."""
from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import chat_daemon
import web
from nexa_core import ToolBoundary, authorize_action
from observability import JsonLogger

SOAK_LIMIT_SECONDS = 30 * 60
SYNTHETIC_SECRET = "synthetic-soak-secret"


class _RemoteFile:
    def __init__(self, source):
        self.source = source
        self.position = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def seek(self, offset):
        self.position = offset

    def read(self, size=-1):
        end = len(self.source.data) if size < 0 else self.position + size
        result = self.source.data[self.position:end]
        self.position += len(result)
        return result


class _SyntheticSFTP:
    def __init__(self):
        self.data = b""
        self.connected = True

    def stat(self, _path):
        if not self.connected:
            raise OSError("synthetic SFTP disconnect")
        return type("Attributes", (), {"st_size": len(self.data)})()

    def open(self, _path, _mode):
        if not self.connected:
            raise OSError("synthetic SFTP disconnect")
        return _RemoteFile(self)


class _SyntheticWebMetrics:
    def __init__(self):
        self.calls = 0
        self.failures = 0

    def provider_call(self, _name, _latency_ms, *, failed=False):
        self.calls += 1
        self.failures += int(failed)


def _captcha_provider(_query, _limit):
    challenge = HTTPError(
        "https://synthetic.invalid/search",
        403,
        "synthetic captcha",
        {},
        io.BytesIO(b"synthetic challenge"),
    )
    challenge.close()
    raise challenge


def run_soak(
    duration_seconds: int = SOAK_LIMIT_SECONDS,
    *,
    wait: bool = True,
    sleep=time.sleep,
    clock=time.monotonic,
) -> dict:
    """Run bounded, deterministic synthetic traffic without opening network clients."""
    if not 1 <= int(duration_seconds) <= SOAK_LIMIT_SECONDS:
        raise ValueError(f"duration_seconds must be between 1 and {SOAK_LIMIT_SECONDS}")
    duration_seconds = int(duration_seconds)
    started = clock()
    metrics = {
        "attempted_messages": 0,
        "admitted_messages": 0,
        "rate_limited_messages": 0,
        "sftp_disconnects": 0,
        "sftp_reconnects": 0,
        "sftp_lines_read": 0,
        "web_captcha_failures": 0,
        "web_provider_calls": 0,
        "rcon_action_timeouts": 0,
        "rcon_action_attempts": 0,
        "log_records_written": 0,
        "log_rotation_observed": False,
    }
    limiter_state = {}
    source = _SyntheticSFTP()
    offset = 0
    pending = b""
    backoff = chat_daemon.ReconnectBackoff(
        base=1, maximum=8, jitter=lambda _low, high: high
    )
    web_metrics = _SyntheticWebMetrics()
    action_boundary = ToolBoundary(
        failure_threshold=duration_seconds + 1,
        attempts=4,
        backoff=0,
        sleep=lambda _delay: None,
    )
    next_message = 0
    message_count = duration_seconds * 100 // 60

    with tempfile.TemporaryDirectory(prefix="nexa-soak-") as temp_dir:
        log_path = Path(temp_dir) / "synthetic.jsonl"
        logger = JsonLogger(log_path, max_bytes=1024)
        with (
            patch.object(web, "METRICS", web_metrics),
            patch.object(web, "_CACHE", None),
            patch.object(web, "_cache_ler", return_value={}),
            patch.object(web, "_cache_gravar"),
            patch.object(web.config, "WEB_MAX_PROVIDERS", 1),
            patch.object(web, "_modrinth", side_effect=_captcha_provider),
            patch.object(web, "_abrir_validado", side_effect=AssertionError("network disabled")),
        ):
            for tick in range(duration_seconds):
                if tick and tick % 120 == 0:
                    source.connected = False
                    metrics["sftp_disconnects"] += 1
                    backoff.next_delay()
                    try:
                        chat_daemon.read_log_chunk(source, offset, pending)
                    except OSError:
                        pass
                else:
                    if not source.connected:
                        source.connected = True
                        backoff.reset()
                        metrics["sftp_reconnects"] += 1

                    source.data += b"synthetic line\n"
                    lines, offset, pending = chat_daemon.read_log_chunk(
                        source, offset, pending
                    )
                    metrics["sftp_lines_read"] += len(lines)

                while (
                    next_message < message_count
                    and next_message * 60 / 100 < tick + 1
                ):
                    timestamp = next_message * 60 / 100
                    metrics["attempted_messages"] += 1
                    admitted = chat_daemon.admit_chat_message(
                        limiter_state, "SyntheticPlayer", timestamp
                    )
                    if admitted:
                        metrics["admitted_messages"] += 1
                    else:
                        metrics["rate_limited_messages"] += 1
                    marker = (
                        f"NEXA_RCON_PASS={SYNTHETIC_SECRET}"
                        if next_message == 0
                        else "synthetic chat"
                    )
                    logger.write(
                        "synthetic traffic",
                        player="SyntheticPlayer",
                        message=marker,
                        sequence=next_message,
                    )
                    metrics["log_records_written"] += 1
                    next_message += 1

                if tick % 60 == 0:
                    calls_before = web_metrics.calls
                    failures_before = web_metrics.failures
                    try:
                        web.pesquisar("mod synthetic", usar_cache=False)
                    except Exception as error:
                        raise RuntimeError("offline web failure escaped its provider boundary") from error
                    metrics["web_provider_calls"] += web_metrics.calls - calls_before
                    metrics["web_captcha_failures"] += web_metrics.failures - failures_before

                    action_calls = [0]

                    def synthetic_rcon_action(_timeout):
                        action_calls[0] += 1
                        raise TimeoutError("synthetic RCON timeout")

                    try:
                        action_boundary.run(
                            "rcon",
                            synthetic_rcon_action,
                            risk="action",
                            authorization=authorize_action("synthetic soak only"),
                            timeout=1,
                        )
                    except TimeoutError:
                        metrics["rcon_action_timeouts"] += 1
                    metrics["rcon_action_attempts"] += action_calls[0]

                if wait:
                    sleep(1)

        log_files = (log_path, Path(str(log_path) + ".old"))
        serialized = "\n".join(
            path.read_text(encoding="utf-8")
            for path in log_files
            if path.exists()
        )
        metrics["log_rotation_observed"] = Path(str(log_path) + ".old").exists()
        metrics["secret_redaction_verified"] = SYNTHETIC_SECRET not in serialized
        metrics["retained_log_jsonl_valid"] = all(
            json.loads(line)["event"] == "synthetic traffic"
            for path in log_files
            if path.exists()
            for line in path.read_text(encoding="utf-8").splitlines()
        )

    metrics.update(
        {
            "mode": "offline-synthetic",
            "target_duration_seconds": duration_seconds,
            "virtual_duration_seconds": duration_seconds,
            "wall_duration_seconds": round(clock() - started, 3),
            "external_calls": 0,
            "expected_messages_at_100_per_minute": message_count,
            "rate_limit_per_player_per_minute": chat_daemon.CHAT_RATE_LIMIT,
        }
    )
    expected_failures = (duration_seconds - 1) // 60 + 1
    if (
        metrics["attempted_messages"] != message_count
        or metrics["admitted_messages"] + metrics["rate_limited_messages"] != message_count
        or metrics["sftp_disconnects"] != metrics["sftp_reconnects"]
        or metrics["web_captcha_failures"] != expected_failures
        or metrics["rcon_action_timeouts"] != expected_failures
        or metrics["rcon_action_attempts"] != metrics["rcon_action_timeouts"]
        or metrics["admitted_messages"] > expected_failures * chat_daemon.CHAT_RATE_LIMIT
        or (message_count > 8 and not metrics["log_rotation_observed"])
        or not metrics["secret_redaction_verified"]
        or not metrics["retained_log_jsonl_valid"]
    ):
        raise AssertionError(f"synthetic soak invariants failed: {metrics}")
    return metrics


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--duration-seconds",
        type=int,
        default=SOAK_LIMIT_SECONDS,
        help=f"real-time run duration, 1..{SOAK_LIMIT_SECONDS} seconds",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="advance the deterministic synthetic clock without real-time sleeps",
    )
    parser.add_argument("--report", type=Path, help="also write the JSON report to this path")
    args = parser.parse_args(argv)
    try:
        report = run_soak(args.duration_seconds, wait=not args.no_wait)
    except (AssertionError, ValueError, RuntimeError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, sort_keys=True))
        return 1
    report["status"] = "passed"
    serialized = json.dumps(report, indent=2, sort_keys=True)
    if args.report:
        args.report.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
