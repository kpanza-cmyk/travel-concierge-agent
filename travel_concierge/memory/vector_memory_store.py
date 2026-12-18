"""Persistent SQLite database and semantic vector store for family travel context.

Stores across turns and restarts:
- Family travel profiles & dietary/pacing constraints
- PII-redacted semantic long-term memories with cosine-similarity vector retrieval
- Synthetic flight/hotel/activity reservations
- Synthetic calendar events (used when CALENDAR_BACKEND=synthetic)
- Intent-vs-Outcome audit records
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from travel_concierge.config.settings import AppSettings, get_settings
from travel_concierge.observability.logging import get_logger
from travel_concierge.observability.pii_redaction import PiiRedactor, get_pii_redactor

logger = get_logger(__name__)

_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u00C0-\u024F]{2,}")
_VECTOR_DIM = 128


def _compute_embedding(text: str, dim: int = _VECTOR_DIM) -> list[float]:
    """Compute a deterministic normalized bag-of-tokens + bigram hash vector.

    Provides zero-dependency local semantic similarity for offline tests and local dev.
    In GCP production, pair with VertexAiMemoryBankService or Vertex AI Vector Search.
    """
    vec = [0.0] * dim
    tokens = [tok.lower() for tok in _TOKEN_RE.findall(text)]
    if not tokens:
        return vec

    features = list(tokens)
    for idx in range(len(tokens) - 1):
        features.append(f"{tokens[idx]}_{tokens[idx + 1]}")

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if len(vec_a) != len(vec_b):
        return 0.0
    return sum(a * b for a, b in zip(vec_a, vec_b))


@dataclass(frozen=True)
class MemoryRecord:
    """A persisted, PII-scrubbed long-term family memory entry."""

    memory_id: str
    user_id: str
    category: str
    fact_text: str
    score: float
    created_at: str
    updated_at: str


class PersistentFamilyStore:
    """Thread-safe SQLite store backing persistent state, vector memories, bookings, and calendar."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        redactor: PiiRedactor | None = None,
    ) -> None:
        settings = get_settings()
        self._db_path = Path(db_path) if db_path is not None else settings.vector_memory_db_path
        self._redactor = redactor or get_pii_redactor()
        self._lock = threading.RLock()
        if str(self._db_path) != ":memory:":
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode = WAL;
                PRAGMA foreign_keys = ON;

                CREATE TABLE IF NOT EXISTS family_profiles (
                    user_id TEXT PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS semantic_memories (
                    memory_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    fact_text TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_semantic_memories_user
                    ON semantic_memories (user_id, category);

                CREATE TABLE IF NOT EXISTS reservations (
                    reservation_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    reservation_type TEXT NOT NULL,
                    provider_name TEXT NOT NULL,
                    confirmation_code TEXT NOT NULL,
                    status TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    total_price_usd REAL NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_reservations_user
                    ON reservations (user_id, status);

                CREATE TABLE IF NOT EXISTS calendar_events (
                    event_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    calendar_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    start_iso TEXT NOT NULL,
                    end_iso TEXT NOT NULL,
                    location TEXT NOT NULL,
                    description TEXT NOT NULL,
                    attendees_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_calendar_events_user
                    ON calendar_events (user_id, start_iso, end_iso);

                CREATE TABLE IF NOT EXISTS audit_trail (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_id TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    trace_id TEXT NOT NULL,
                    span_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_trail (action_id);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Family Profile Operations
    # ------------------------------------------------------------------
    def upsert_family_profile(self, user_id: str, profile: dict[str, Any]) -> dict[str, Any]:
        """Persist PII-scrubbed family travel preferences across sessions."""
        scrubbed_profile = self._redactor.redact_payload(profile)
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            existing = self.get_family_profile(user_id) or {}
            merged = {**existing, **scrubbed_profile}
            self._conn.execute(
                """
                INSERT INTO family_profiles (user_id, profile_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    profile_json = excluded.profile_json,
                    updated_at = excluded.updated_at
                """,
                (user_id, json.dumps(merged, ensure_ascii=False), now),
            )
            self._conn.commit()
        return merged

    def get_family_profile(self, user_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT profile_json FROM family_profiles WHERE user_id = ?", (user_id,)
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["profile_json"])

    # ------------------------------------------------------------------
    # Semantic Vector Memory Operations (PII-scrubbed before persistence)
    # ------------------------------------------------------------------
    def upsert_semantic_memory(
        self,
        *,
        user_id: str,
        category: str,
        fact_text: str,
        memory_id: str | None = None,
    ) -> MemoryRecord:
        """Store a PII-redacted long-term memory with vector embedding for retrieval."""
        scrubbed_fact = self._redactor.redact_text(fact_text).strip()
        computed_id = (
            memory_id
            or hashlib.sha256(f"{user_id}:{category}:{scrubbed_fact.lower()}".encode()).hexdigest()[:16]
        )
        embedding = _compute_embedding(f"{category} {scrubbed_fact}")
        now = datetime.now(timezone.utc).isoformat()

        with self._lock:
            self._conn.execute(
                """
                INSERT INTO semantic_memories
                    (memory_id, user_id, category, fact_text, embedding_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    fact_text = excluded.fact_text,
                    embedding_json = excluded.embedding_json,
                    updated_at = excluded.updated_at
                """,
                (
                    computed_id,
                    user_id,
                    category,
                    scrubbed_fact,
                    json.dumps(embedding),
                    now,
                    now,
                ),
            )
            self._conn.commit()

        return MemoryRecord(
            memory_id=computed_id,
            user_id=user_id,
            category=category,
            fact_text=scrubbed_fact,
            score=1.0,
            created_at=now,
            updated_at=now,
        )

    def search_semantic_memories(
        self,
        *,
        user_id: str,
        query: str,
        top_k: int = 5,
        min_score: float = 0.05,
    ) -> list[MemoryRecord]:
        """Retrieve the most relevant persistent memories using cosine similarity."""
        query_vec = _compute_embedding(self._redactor.redact_text(query))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT memory_id, user_id, category, fact_text, embedding_json, created_at, updated_at
                FROM semantic_memories
                WHERE user_id = ?
                """,
                (user_id,),
            ).fetchall()

        scored: list[MemoryRecord] = []
        for row in rows:
            stored_vec = json.loads(row["embedding_json"])
            similarity = _cosine_similarity(query_vec, stored_vec)
            if similarity >= min_score or not query.strip():
                scored.append(
                    MemoryRecord(
                        memory_id=row["memory_id"],
                        user_id=row["user_id"],
                        category=row["category"],
                        fact_text=row["fact_text"],
                        score=round(similarity, 4),
                        created_at=row["created_at"],
                        updated_at=row["updated_at"],
                    )
                )

        scored.sort(key=lambda rec: (rec.score, rec.updated_at), reverse=True)
        return scored[:top_k]

    def list_semantic_memories(self, user_id: str) -> list[MemoryRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT memory_id, user_id, category, fact_text, created_at, updated_at
                FROM semantic_memories
                WHERE user_id = ?
                ORDER BY updated_at DESC
                """,
                (user_id,),
            ).fetchall()
        return [
            MemoryRecord(
                memory_id=row["memory_id"],
                user_id=row["user_id"],
                category=row["category"],
                fact_text=row["fact_text"],
                score=1.0,
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Persistent Reservation Operations
    # ------------------------------------------------------------------
    def save_reservation(
        self,
        *,
        reservation_id: str,
        user_id: str,
        reservation_type: str,
        provider_name: str,
        confirmation_code: str,
        status: str,
        start_date: str,
        end_date: str,
        total_price_usd: float,
        details: dict[str, Any],
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        scrubbed_details = self._redactor.redact_payload(details)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO reservations (
                    reservation_id, user_id, reservation_type, provider_name,
                    confirmation_code, status, start_date, end_date,
                    total_price_usd, details_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(reservation_id) DO UPDATE SET
                    status = excluded.status,
                    details_json = excluded.details_json,
                    updated_at = excluded.updated_at
                """,
                (
                    reservation_id,
                    user_id,
                    reservation_type,
                    provider_name,
                    confirmation_code,
                    status,
                    start_date,
                    end_date,
                    total_price_usd,
                    json.dumps(scrubbed_details, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_reservation(reservation_id) or {}

    def get_reservation(self, reservation_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM reservations WHERE reservation_id = ?", (reservation_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "reservation_id": row["reservation_id"],
            "user_id": row["user_id"],
            "reservation_type": row["reservation_type"],
            "provider_name": row["provider_name"],
            "confirmation_code": row["confirmation_code"],
            "status": row["status"],
            "start_date": row["start_date"],
            "end_date": row["end_date"],
            "total_price_usd": row["total_price_usd"],
            "details": json.loads(row["details_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_reservations(
        self, user_id: str, *, include_cancelled: bool = False
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM reservations WHERE user_id = ?"
        params: list[Any] = [user_id]
        if not include_cancelled:
            query += " AND status != 'cancelled'"
        query += " ORDER BY start_date ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            {
                "reservation_id": row["reservation_id"],
                "user_id": row["user_id"],
                "reservation_type": row["reservation_type"],
                "provider_name": row["provider_name"],
                "confirmation_code": row["confirmation_code"],
                "status": row["status"],
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                "total_price_usd": row["total_price_usd"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def update_reservation_status(self, reservation_id: str, status: str) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE reservations SET status = ?, updated_at = ? WHERE reservation_id = ?",
                (status, now, reservation_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
        return self.get_reservation(reservation_id)

    # ------------------------------------------------------------------
    # Persistent Synthetic Calendar Operations
    # ------------------------------------------------------------------
    def save_calendar_event(
        self,
        *,
        event_id: str,
        user_id: str,
        calendar_id: str,
        title: str,
        start_iso: str,
        end_iso: str,
        location: str,
        description: str,
        attendees: list[str],
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        scrubbed_desc = self._redactor.redact_text(description)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO calendar_events (
                    event_id, user_id, calendar_id, title, start_iso, end_iso,
                    location, description, attendees_json, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    title = excluded.title,
                    start_iso = excluded.start_iso,
                    end_iso = excluded.end_iso,
                    location = excluded.location,
                    description = excluded.description,
                    attendees_json = excluded.attendees_json,
                    status = 'confirmed'
                """,
                (
                    event_id,
                    user_id,
                    calendar_id,
                    title,
                    start_iso,
                    end_iso,
                    location,
                    scrubbed_desc,
                    json.dumps(attendees),
                    now,
                ),
            )
            self._conn.commit()
        return {
            "event_id": event_id,
            "user_id": user_id,
            "calendar_id": calendar_id,
            "title": title,
            "start_iso": start_iso,
            "end_iso": end_iso,
            "location": location,
            "description": scrubbed_desc,
            "attendees": attendees,
            "status": "confirmed",
        }

    def list_calendar_events(
        self,
        user_id: str,
        *,
        start_iso: str | None = None,
        end_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM calendar_events WHERE user_id = ? AND status = 'confirmed'"
        params: list[Any] = [user_id]
        if start_iso:
            query += " AND end_iso > ?"
            params.append(start_iso)
        if end_iso:
            query += " AND start_iso < ?"
            params.append(end_iso)
        query += " ORDER BY start_iso ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            {
                "event_id": row["event_id"],
                "user_id": row["user_id"],
                "calendar_id": row["calendar_id"],
                "title": row["title"],
                "start_iso": row["start_iso"],
                "end_iso": row["end_iso"],
                "location": row["location"],
                "description": row["description"],
                "attendees": json.loads(row["attendees_json"]),
                "status": row["status"],
            }
            for row in rows
        ]

    def delete_calendar_event(self, user_id: str, event_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE calendar_events SET status = 'cancelled' WHERE user_id = ? AND event_id = ? AND status = 'confirmed'",
                (user_id, event_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Persistent Intent-vs-Outcome Audit Trail
    # ------------------------------------------------------------------
    def record_audit_event(
        self,
        *,
        action_id: str,
        phase: str,
        agent_name: str,
        tool_name: str,
        status: str,
        trace_id: str,
        span_id: str,
        payload: dict[str, Any],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        scrubbed_payload = self._redactor.redact_payload(payload)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_trail (
                    action_id, phase, agent_name, tool_name, status,
                    trace_id, span_id, payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action_id,
                    phase,
                    agent_name,
                    tool_name,
                    status,
                    trace_id,
                    span_id,
                    json.dumps(scrubbed_payload, ensure_ascii=False, default=str),
                    now,
                ),
            )
            self._conn.commit()

    def list_audit_events(self, action_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM audit_trail"
        params: list[Any] = []
        if action_id is not None:
            query += " WHERE action_id = ?"
            params.append(action_id)
        query += " ORDER BY id ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            {
                "action_id": row["action_id"],
                "phase": row["phase"],
                "agent_name": row["agent_name"],
                "tool_name": row["tool_name"],
                "status": row["status"],
                "trace_id": row["trace_id"],
                "span_id": row["span_id"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]


_DEFAULT_STORE: PersistentFamilyStore | None = None
_STORE_LOCK = threading.Lock()


def get_family_store(settings: AppSettings | None = None) -> PersistentFamilyStore:
    """Return the process-wide persistent SQLite store (overridable in tests)."""
    global _DEFAULT_STORE
    with _STORE_LOCK:
        if _DEFAULT_STORE is None:
            active_settings = settings or get_settings()
            _DEFAULT_STORE = PersistentFamilyStore(active_settings.vector_memory_db_path)
            logger.info(
                "persistent_family_store_initialized",
                db_path=str(active_settings.vector_memory_db_path),
            )
        return _DEFAULT_STORE


def set_family_store_for_testing(store: PersistentFamilyStore | None) -> None:
    """Override the singleton family store during isolated automated tests."""
    global _DEFAULT_STORE
    with _STORE_LOCK:
        _DEFAULT_STORE = store
