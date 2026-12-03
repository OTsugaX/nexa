"""Safe, bounded local logs and metrics for the NEXA runtime."""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

import config

_SECRET_ASSIGNMENT = re.compile(
    r"""(?i)(\b[\w.-]*(?:password|passwd|passphrase|_pass|_key|token|secret|api[_-]?key|"""
    r"""authorization|cookie|credential|webhook(?:_url)?)[\w.-]*\s*[:=]\s*["']?)"""
    r"""([^\s"'`,;}]+)"""
)
_AUTH_HEADER = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_DISCORD_WEBHOOK = re.compile(
    r"(?i)https?://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/[^\s\"'<>]+"
)
_WEBHOOK_URL = re.compile(
    r"(?i)https?://[^\s\"'<>]*(?:/webhooks?/|/services/T[A-Z0-9]+/)[^\s\"'<>]*"
)
_PRIVATE_PATH = re.compile(
    r"(?<![\w:/])/(?!/)(?:[^/\s\"'<>;,)]*/)*[^/\s\"'<>;,)]*"
)
_WINDOWS_PATH = re.compile(
    r"(?i)\b[A-Z]:\\(?:Users|Documents and Settings|ProgramData|Windows)\\[^\s\"'<>;,)]*"
)
_SENSITIVE_PATH = re.compile(
    r"(?i)(?:~|[\w./-]+/)(?:config\.env|rcon\.env|sftp\.env|discord_webhook\.txt|"
    r"\.ssh(?:/[^/\s]*)?|devmode-backups(?:/[^/\s]*)?|data/cache(?:/[^/\s]*)?)"
)
_PROVIDER_NAMES = frozenset(
    {"modrinth", "searx", "brave", "wikipedia", "github", "ddg"}
)
_MAX_LOG_RECORD = 4096
_MAX_METRIC_FILE = 16_384
_LOG = logging.getLogger(__name__)


def redact_text(value: str) -> str:
    """Redact common credentials, webhook URLs, and sensitive local paths."""
    text = str(value)
    text = _DISCORD_WEBHOOK.sub("[REDACTED_WEBHOOK_URL]", text)
    text = _WEBHOOK_URL.sub("[REDACTED_WEBHOOK_URL]", text)
    text = _AUTH_HEADER.sub(lambda match: f"{match.group(1)} [REDACTED]", text)
    text = _SECRET_ASSIGNMENT.sub(r"\1[REDACTED]", text)
    text = _PRIVATE_PATH.sub("[REDACTED_PATH]", text)
    text = _WINDOWS_PATH.sub("[REDACTED_PATH]", text)
    return _SENSITIVE_PATH.sub("[REDACTED_PATH]", text)[:2000]


def redact(value):
    """Sanitize structured values before serialization or display."""
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            name = redact_text(str(key))
            if re.search(
                r"(?i)(password|passwd|passphrase|token|secret|api[_-]?key|"
                r"(?:^|_)(?:pass|key)(?:_|$)|authorization|cookie|credential|webhook)",
                name,
            ):
                cleaned[name] = "[REDACTED]"
            else:
                cleaned[name] = redact(item)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value[:100]]
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


class JsonLogger:
    """Append-only JSONL logger with one bounded rotated file."""

    def __init__(self, path, max_bytes=2_000_000):
        self.path = Path(path)
        self.max_bytes = max(1024, int(max_bytes))
        self._lock = threading.Lock()

    def _record_line(self, event, *, player=None, latency_ms=None, result="info", **details):
        record = redact(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "event": str(event)[:256],
                "player": player,
                "latency_ms": latency_ms,
                "result": result,
                "details": details,
            }
        )
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(line.encode("utf-8")) > _MAX_LOG_RECORD:
            record["details"] = {"truncated": True}
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(line.encode("utf-8")) > self.max_bytes:
            record["event"] = record["event"][:128]
            record["player"] = str(record["player"] or "")[:64] or None
            record["details"] = {"truncated": True}
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        return record, line

    def _migrate_legacy_unlocked(self):
        try:
            with self.path.open("rb") as source:
                first = source.read(1)
                if not first or first == b"{":
                    return
                size = self.path.stat().st_size
                source.seek(max(0, size - self.max_bytes))
                lines = source.read(self.max_bytes).decode("utf-8", "replace").splitlines()
        except FileNotFoundError:
            return

        encoded = []
        total = 0
        for event in lines[-1000:]:
            _record, line = self._record_line(
                event, result="legacy", legacy_redacted=True
            )
            item = line.encode("utf-8")
            encoded.append(item)
            total += len(item)
            while total > self.max_bytes and encoded:
                total -= len(encoded.pop(0))
        old_path = Path(str(self.path) + ".old")
        old_path.write_bytes(b"".join(encoded))
        self.path.unlink()

    def write(self, event, *, player=None, latency_ms=None, result="info", **details):
        record, line = self._record_line(
            event, player=player, latency_ms=latency_ms, result=result, **details
        )
        encoded = line.encode("utf-8")
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._migrate_legacy_unlocked()
            try:
                size = self.path.stat().st_size
            except FileNotFoundError:
                size = 0
            if size + len(encoded) > self.max_bytes:
                try:
                    old_path = Path(str(self.path) + ".old")
                    if size > self.max_bytes:
                        with self.path.open("rb") as source:
                            source.seek(size - self.max_bytes)
                            tail = source.read(self.max_bytes)
                        old_path.write_bytes(tail)
                        self.path.unlink()
                    else:
                        os.replace(self.path, old_path)
                except FileNotFoundError:
                    pass
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(line)
        return record


class LocalMetrics:
    """Whitelist-only counters and gauges persisted as a small local snapshot."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._counters = {
            "reconnections": 0,
            "blocks": 0,
            "provider_calls": {},
            "provider_failures": {},
        }
        self._gauges = {"tps": None, "mspt": None}
        self._latencies = deque(maxlen=120)
        self._persistence_error = None
        self._load()

    @staticmethod
    def _number(value):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return round(number, 2) if math.isfinite(number) and number >= 0 else None

    @staticmethod
    def _provider(name):
        normalized = str(name).strip().lower().lstrip("_")
        return normalized if normalized in _PROVIDER_NAMES else None

    def _load(self):
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        except OSError as error:
            self._persistence_error = type(error).__name__
            _LOG.warning("metrics snapshot unavailable (%s)", self._persistence_error)
            return
        try:
            if len(raw) > _MAX_METRIC_FILE:
                raise ValueError("snapshot too large")
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            self._persistence_error = type(error).__name__
            _LOG.warning("metrics snapshot unavailable (%s)", self._persistence_error)
            return
        if not isinstance(data, dict):
            self._persistence_error = "invalid schema"
            _LOG.warning("metrics snapshot unavailable (%s)", self._persistence_error)
            return
        counters = data.get("counters", {})
        if not isinstance(counters, dict):
            return
        for key in ("reconnections", "blocks"):
            value = counters.get(key)
            if isinstance(value, int) and value >= 0:
                self._counters[key] = value
        for key in ("provider_calls", "provider_failures"):
            values = counters.get(key, {})
            if isinstance(values, dict):
                self._counters[key] = {
                    provider: value
                    for name, value in list(values.items())[:len(_PROVIDER_NAMES)]
                    if (provider := self._provider(name)) and isinstance(value, int) and value >= 0
                }
        gauges = data.get("gauges", {})
        if isinstance(gauges, dict):
            for key in self._gauges:
                self._gauges[key] = self._number(gauges.get(key))
        samples = data.get("latency_samples_ms", [])
        if isinstance(samples, list):
            self._latencies.extend(
                value for item in samples[-120:] if (value := self._number(item)) is not None
            )

    def _snapshot_unlocked(self):
        samples = list(self._latencies)
        latency = {
            "count": len(samples),
            "avg_ms": round(sum(samples) / len(samples), 2) if samples else None,
            "max_ms": max(samples) if samples else None,
        }
        return {
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "counters": {
                key: (dict(value) if isinstance(value, dict) else value)
                for key, value in self._counters.items()
            },
            "gauges": dict(self._gauges),
            "latency": latency,
            "latency_samples_ms": samples,
            "persistence": {
                "available": self._persistence_error is None,
                "error": self._persistence_error,
            },
        }

    def snapshot(self):
        with self._lock:
            result = self._snapshot_unlocked()
            result.pop("latency_samples_ms", None)
            return result

    def _save_unlocked(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(self.path.name + ".tmp")
            data = json.dumps(self._snapshot_unlocked(), separators=(",", ":"))
            with temp.open("w", encoding="utf-8") as stream:
                stream.write(data)
            os.replace(temp, self.path)
            self._persistence_error = None
        except OSError as error:
            self._persistence_error = type(error).__name__
            _LOG.warning("metrics persistence failed (%s)", self._persistence_error)

    def increment(self, counter):
        if counter not in {"reconnections", "blocks"}:
            raise ValueError("Unknown observability counter")
        with self._lock:
            self._counters[counter] += 1
            self._save_unlocked()

    def provider_call(self, name, latency_ms, failed=False):
        provider = self._provider(name)
        latency = self._number(latency_ms)
        if not provider or latency is None:
            return
        with self._lock:
            calls = self._counters["provider_calls"]
            failures = self._counters["provider_failures"]
            calls[provider] = calls.get(provider, 0) + 1
            if failed:
                failures[provider] = failures.get(provider, 0) + 1
            self._latencies.append(latency)
            self._save_unlocked()

    def provider_failure(self, name):
        provider = self._provider(name)
        if not provider:
            return
        with self._lock:
            failures = self._counters["provider_failures"]
            failures[provider] = failures.get(provider, 0) + 1
            self._save_unlocked()

    def observe_latency(self, latency_ms):
        latency = self._number(latency_ms)
        if latency is None:
            return
        with self._lock:
            self._latencies.append(latency)
            self._save_unlocked()

    def set_server_metrics(self, tps, mspt):
        with self._lock:
            self._gauges["tps"] = self._number(tps)
            self._gauges["mspt"] = self._number(mspt)
            self._save_unlocked()


def read_snapshot(path):
    """Read only the bounded, schema-checked local metrics file."""
    metrics = LocalMetrics(path)
    return metrics.snapshot()


METRICS = LocalMetrics(config.OBSERVABILITY_FILE)
