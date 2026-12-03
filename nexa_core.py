"""Small deterministic core primitives for intent, player context, and tools."""
from __future__ import annotations

from dataclasses import dataclass
import re
import time
import unicodedata
from typing import Callable


@dataclass(frozen=True)
class IntentDecision:
    name: str
    confidence: float


class IntentRouter:
    """Ordered keyword/regex routing; the first matching rule wins."""

    def __init__(self) -> None:
        self._rules = [
            ("identity", re.compile(
                r"seu nome|qual.*seu nome|como.*cham|quem e voce|sua versao|"
                r"versao da nexa", re.I
            ), 0.98),
            ("silence", re.compile(
                r"silencia|silencio|quiet[ao]|para de falar|cala a boca", re.I
            ), 0.98),
            ("activate", re.compile(
                r"volta a falar|pode falar|reativa|nexa volta|volta.*(dica|alerta)", re.I
            ), 0.98),
            ("position", re.compile(
                r"onde (eu )?(estou|to)|minha(s)? (coord|posic)|que coord|qual.*(coord|posic)",
                re.I
            ), 0.96),
            ("held_item", re.compile(
                r"minha mao|na mao|que item|qual item|o que tenho|meu inventario|meu item",
                re.I
            ), 0.96),
            ("online_players", re.compile(
                r"quem (ta|esta) online|quem ta on|quantos online|lista.*online|quem jogando",
                re.I
            ), 0.96),
            ("coolant", re.compile(
                r"coolant|colant|resfri|refriger|matter assembler|\bdma\b", re.I
            ), 0.95),
            ("status", re.compile(
                r"\bstatus\b|\btps\b|quanto.*(tick|tps)|como (ta|esta|vai) (o )?"
                r"(server|servidor)", re.I
            ), 0.94),
            ("diagnostic", re.compile(
                r"diagnostico|relatorio|analisa.*(server|lag)|como resolver.*lag", re.I
            ), 0.93),
            ("crash", re.compile(
                r"crash|caiu|derrub|watchdog|tick de 60|60s", re.I
            ), 0.92),
            ("furnace", re.compile(r"fornalha|furnace", re.I), 0.92),
            ("lag", re.compile(
                r"o que pesa|oq pesa|mais pesa|\blag\b|culpad|por ?que.*(lag|trav)|travando",
                re.I
            ), 0.91),
            ("schematic", re.compile(r"schematic|esquema|blueprint|helicarrier|nave", re.I), 0.9),
            ("time_wand", re.compile(r"time ?wand|varinha", re.I), 0.9),
            ("energy", re.compile(r"energia|cabo|cable|fio|wire|ender gate", re.I), 0.88),
            ("farm", re.compile(r"farm|fazenda|granja|plantac", re.I), 0.87),
            ("storage", re.compile(
                r"ae2|drawer|gaveta|storage|armazen|disco|\bhd\b|logistic", re.I
            ), 0.87),
            ("bees", re.compile(r"alvear|apiario|colmeia|abelha|bee", re.I), 0.86),
            ("web_search", re.compile(
                r"\b(pesquis\w*|busc\w*|procur\w*|web|internet|google)\b", re.I
            ), 0.9),
            ("greeting", re.compile(
                r"^\s*(salve+|oi+|eae|e a[ií]|opa+|fala|bom dia|boa tarde|boa noite)\b",
                re.I
            ), 0.9),
        ]

    def route(self, message: str, context: dict | None = None) -> IntentDecision:
        text = unicodedata.normalize("NFKD", (message or "").strip().lower())
        text = "".join(char for char in text if not unicodedata.combining(char))
        for name, pattern, confidence in self._rules:
            if pattern.search(text):
                return IntentDecision(name, confidence)

        if context and context.get("last_topic"):
            try:
                age = time.time() - float(context.get("last_ts", 0) or 0)
            except (TypeError, ValueError):
                age = float("inf")
            follow_up = re.match(
                r"^\s*(e\s|mas\s|ent[aã]o\s|por ?que|pq|como assim|e agora|"
                r"explica|detalha|continua|mais\b|serio|ai\?)",
                text,
                re.I,
            )
            if 0 <= age < 900 and (follow_up or len(text) <= 24):
                return IntentDecision("follow_up", 0.72)
        if re.search(r"[?]|\b(qual|onde|quanto|como|quando|pq)\b", text, re.I):
            return IntentDecision("question", 0.55)
        return IntentDecision("unknown", 0.0)


class PlayerContextStore:
    """Bounded short-term context keyed by the exact player name."""

    def __init__(
        self,
        initial: dict | None = None,
        *,
        ttl: float = 1800,
        max_players: int = 256,
        max_messages: int = 6,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.ttl = ttl
        self.max_players = max_players
        self.max_messages = max_messages
        self._clock = clock
        self.contexts = {
            name: value for name, value in (initial or {}).items() if isinstance(value, dict)
        }
        self.prune()

    def _timestamp(self, context: dict) -> float:
        try:
            return float(context.get("last_ts", 0) or context.get("intent_ts", 0) or 0)
        except (TypeError, ValueError):
            return 0.0

    def prune(self, now: float | None = None) -> None:
        now = self._clock() if now is None else now
        retained = {
            name: ctx for name, ctx in self.contexts.items()
            if 0 <= now - self._timestamp(ctx) < self.ttl
        }
        if len(retained) > self.max_players:
            newest = sorted(
                retained.items(), key=lambda item: self._timestamp(item[1])
            )[-self.max_players:]
            retained = dict(newest)
        self.contexts.clear()
        self.contexts.update(retained)

    def get(self, player: str, *, create: bool = False, now: float | None = None) -> dict | None:
        self.prune(now)
        if player not in self.contexts and create:
            self.contexts[player] = {
                "last_topic": None,
                "last_ts": 0,
                "intent_ts": self._clock() if now is None else now,
                "asked": {},
                "last_msgs": [],
            }
        return self.contexts.get(player)

    def remember(
        self, player: str, message: str, topic: str | None, now: float | None = None
    ) -> dict:
        now = self._clock() if now is None else now
        context = self.get(player, create=True, now=now)
        context["last_msgs"] = (context.get("last_msgs", []) + [message])[-self.max_messages:]
        if topic:
            asked = context.setdefault("asked", {})
            asked[topic] = int(asked.get(topic, 0)) + 1
            context["last_topic"] = topic
            context["last_ts"] = now
        context["intent_ts"] = now
        self.prune(now)
        return context


@dataclass(frozen=True)
class ActionAuthorization:
    reason: str


def authorize_action(reason: str) -> ActionAuthorization:
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("A write/action requires a non-empty authorization reason")
    return ActionAuthorization(reason)


class CircuitOpenError(RuntimeError):
    pass


class ToolBoundary:
    """Timeout-aware adapter boundary with read-only retries and per-tool breakers.

    Operations receive the timeout they must enforce in their underlying I/O.
    """

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        reset_timeout: float = 30,
        attempts: int = 2,
        backoff: float = 0.1,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.attempts = attempts
        self.backoff = backoff
        self._clock = clock
        self._sleep = sleep
        self._states: dict[str, dict] = {}

    def run(
        self,
        name: str,
        operation: Callable[[float], object],
        *,
        risk: str = "read",
        authorization: ActionAuthorization | None = None,
        timeout: float = 10,
    ):
        if risk not in ("read", "action"):
            raise ValueError(f"Unknown tool risk level: {risk}")
        if risk == "action" and not (
            isinstance(authorization, ActionAuthorization) and authorization.reason
        ):
            raise PermissionError(f"Tool {name} requires action authorization")
        if timeout <= 0:
            raise ValueError("Tool timeout must be positive")

        now = self._clock()
        state = self._states.setdefault(name, {"failures": 0, "opened_at": None})
        opened_at = state["opened_at"]
        if opened_at is not None:
            if now - opened_at < self.reset_timeout:
                raise CircuitOpenError(f"Tool circuit is open: {name}")
            state["opened_at"] = None
            state["failures"] = 0

        max_attempts = self.attempts if risk == "read" else 1
        for attempt in range(max_attempts):
            try:
                result = operation(timeout)
            except Exception as error:
                retryable = isinstance(error, (OSError, TimeoutError, ConnectionError))
                if attempt + 1 < max_attempts and retryable:
                    self._sleep(self.backoff * (attempt + 1))
                    continue
                state["failures"] += 1
                if state["failures"] >= self.failure_threshold:
                    state["opened_at"] = self._clock()
                raise
            state["failures"] = 0
            state["opened_at"] = None
            return result
