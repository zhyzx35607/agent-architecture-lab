"""Scoped, four-layer memory with a deterministic local retrieval policy."""
from collections import deque
from dataclasses import dataclass
import math
import re
import sqlite3
from threading import RLock
from types import MappingProxyType


def _label(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[\w .:-]{1,100}", value):
        raise ValueError(f"invalid {name}")
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise ValueError("invalid memory text")
    return value


def _time(value):
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("invalid timestamp")
    return value


@dataclass(frozen=True)
class Episode:
    identifier: int
    text: str
    timestamp: float
    score: float


@dataclass(frozen=True)
class Fact:
    value: str
    effective: float
    expires: float | None
    source: str


@dataclass(frozen=True)
class Skill:
    actions: tuple[str, ...]
    successes: int


class MemoryStore:
    """The application assigns scope handles after authorizing each caller."""

    def __init__(self, path=":memory:", *, window=4, summary_limit=160, actions=()):
        if window < 1 or summary_limit < 1:
            raise ValueError("working memory bounds must be positive")
        self._window = window
        self._summary_limit = summary_limit
        self._actions = frozenset(_label(action, "action") for action in actions)
        self._lock = RLock()
        self._scopes = {}
        self._db = sqlite3.connect(path, check_same_thread=False)
        try:
            with self._db:
                self._db.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS episodes USING fts5(
                        text, scope UNINDEXED, timestamp UNINDEXED
                    )
                """)
        except BaseException:
            self._db.close()
            raise

    def scope(self, name):
        _label(name, "scope")
        with self._lock:
            if name not in self._scopes:
                self._scopes[name] = ScopeMemory(self, name)
            return self._scopes[name]

    def close(self):
        with self._lock:
            self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        self.close()


class ScopeMemory:
    def __init__(self, store, scope):
        self._store = store
        self._scope = scope
        self._recent = deque()
        self._summary = ""
        self._facts = {}
        self._skills = {}

    def remember(self, text, *, timestamp):
        text = _text(text)
        timestamp = _time(timestamp)
        with self._store._lock:
            with self._store._db:
                cursor = self._store._db.execute(
                    "INSERT INTO episodes(text, scope, timestamp) VALUES (?, ?, ?)",
                    (text, self._scope, timestamp),
                )
            if len(self._recent) == self._store._window:
                compact = " ".join(self._recent.popleft().split()[:8])
                self._summary = (self._summary + " | " + compact).removeprefix(" | ")[
                    -self._store._summary_limit:
                ]
            self._recent.append(text)
            return cursor.lastrowid

    def working(self):
        with self._store._lock:
            return self._summary, tuple(self._recent)

    def recall(self, query, *, now, half_life=60, limit=5):
        query = _text(query)
        now = _time(now)
        if _time(half_life) <= 0 or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("invalid retrieval bounds")
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())))[:20]
        if not terms:
            return []
        match = " OR ".join(f'"{term}"' for term in terms)
        with self._store._lock:
            rows = self._store._db.execute(
                """SELECT rowid, text, timestamp FROM episodes
                   WHERE episodes MATCH ? AND scope = ? AND timestamp <= ?""",
                (match, self._scope, now),
            ).fetchall()
        ranked = []
        for identifier, text, timestamp in rows:
            words = set(re.findall(r"[^\W_]+", text.casefold()))
            relevance = len(words.intersection(terms)) / max(1, len(words))
            decay = 2 ** (-(now - timestamp) / half_life)
            ranked.append(Episode(identifier, text, timestamp, relevance * decay))
        return sorted(ranked, key=lambda row: (-row.score, -row.timestamp, -row.identifier))[:limit]

    def set_fact(self, subject, relation, value, *, effective, expires=None, source):
        key = (_label(subject, "subject"), _label(relation, "relation"))
        effective = _time(effective)
        if expires is not None and _time(expires) <= effective:
            raise ValueError("expiry must follow activation")
        fact = Fact(_text(value), effective, expires, _label(source, "source"))
        with self._store._lock:
            versions = self._facts.setdefault(key, {})
            versions[effective] = fact
        return fact

    def facts(self, subject, *, now):
        _label(subject, "subject")
        now = _time(now)
        result = {}
        with self._store._lock:
            for (owner, relation), versions in self._facts.items():
                if owner != subject:
                    continue
                active = max((stamp for stamp in versions if stamp <= now), default=None)
                if active is not None:
                    fact = versions[active]
                    if fact.expires is None or now < fact.expires:
                        result[relation] = fact
        return MappingProxyType(result)

    def record_outcome(self, task, actions, *, verified_success):
        _label(task, "task")
        if not isinstance(actions, (list, tuple)) or not 1 <= len(actions) <= 20:
            raise ValueError("invalid skill action sequence")
        sequence = tuple(_label(action, "action") for action in actions)
        if not all(action in self._store._actions for action in sequence):
            raise ValueError("unapproved skill action")
        if verified_success is not True:
            return None
        with self._store._lock:
            strategies = self._skills.setdefault(task, {})
            strategies[sequence] = strategies.get(sequence, 0) + 1
            return Skill(sequence, strategies[sequence])

    def skill(self, task):
        _label(task, "task")
        with self._store._lock:
            strategies = self._skills.get(task)
            if not strategies:
                return None
            actions, count = min(strategies.items(), key=lambda item: (-item[1], item[0]))
            return Skill(actions, count)
