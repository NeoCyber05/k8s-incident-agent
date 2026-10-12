"""Durable SQLite ledger backing simulator session ownership.

One IoT lab run gets exclusive ownership of the simulator's fault-injection
state machine while a fault is active. The ledger below is the single source
of truth for that ownership: a singleton ``owner`` row, a per-run ``sessions``
history keyed by a monotonic fencing counter, and a ``boot`` row that lets the
store tell a stale pre-restart session from the current one.

Every mutating operation uses ``BEGIN IMMEDIATE`` so a crash between "intent"
(``mutation_attempted``) and "confirmation" (``mutation_confirmed``) is
observable rather than silently lost: the session row is committed with
``mutation_attempted=1`` *before* the simulator engine is touched, and only
flipped to ``mutation_confirmed=1`` in a second transaction after the engine
call actually succeeds.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiops_its.lab.domain import RuntimeReceipt

DEFAULT_DOCKER_PATH = "/data/simulator-control.sqlite3"
DEFAULT_HOST_PATH = "data/simulator-control.sqlite3"
ENV_VAR = "ITS_SIMULATOR_CONTROL_PATH"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS boot (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    generation INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS fencing (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    seq INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS owner (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    run_id TEXT,
    generation TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
    run_id TEXT PRIMARY KEY,
    generation TEXT NOT NULL,
    fencing_seq INTEGER NOT NULL,
    boot_generation INTEGER NOT NULL,
    scenario_name TEXT NOT NULL,
    target_id TEXT,
    phase TEXT NOT NULL,
    mutation_attempted INTEGER NOT NULL DEFAULT 0,
    mutation_confirmed INTEGER NOT NULL DEFAULT 0,
    recovery_confirmed INTEGER NOT NULL DEFAULT 0,
    fault_started_at TEXT,
    recovered_at TEXT,
    sim_seconds REAL,
    failure_code TEXT,
    ttl_seconds INTEGER,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def control_store_path_from_env(env: Any) -> str:
    getter = env.get if hasattr(env, "get") else None
    value = getter(ENV_VAR) if getter is not None else None
    if value:
        return str(value)
    return DEFAULT_HOST_PATH


class ControlStore:
    """SQLite-backed session ledger. One instance per simulator process."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self.boot_generation = self._bump_boot_generation()
        self._reconcile_stale_sessions()

    def close(self) -> None:
        self._conn.close()

    # -- boot / fencing -----------------------------------------------------

    def _bump_boot_generation(self) -> int:
        with self._lock, self._transaction():
            row = self._conn.execute("SELECT generation FROM boot WHERE id = 1").fetchone()
            generation = (row["generation"] if row else 0) + 1
            self._conn.execute(
                "INSERT INTO boot (id, generation) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET generation = excluded.generation",
                (generation,),
            )
            self._conn.execute(
                "INSERT INTO fencing (id, seq) VALUES (1, 0) ON CONFLICT(id) DO NOTHING"
            )
            return generation

    def _next_fencing_seq_locked(self) -> int:
        row = self._conn.execute("SELECT seq FROM fencing WHERE id = 1").fetchone()
        seq = (row["seq"] if row else 0) + 1
        self._conn.execute(
            "INSERT INTO fencing (id, seq) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET seq = excluded.seq",
            (seq,),
        )
        return seq

    def _reconcile_stale_sessions(self) -> None:
        """On boot, never replay faults: unclosed prior-generation sessions are marked restarted."""
        with self._lock, self._transaction():
            stale = self._conn.execute(
                "SELECT run_id FROM sessions WHERE phase IN ('starting', 'active', 'recovering') "
                "AND boot_generation != ?",
                (self.boot_generation,),
            ).fetchall()
            if stale:
                now = _now()
                self._conn.execute(
                    "UPDATE sessions SET phase = 'restarted', failure_code = 'SIMULATOR_RESTARTED', "
                    "recovery_confirmed = 0, updated_at = ? "
                    "WHERE phase IN ('starting', 'active', 'recovering') AND boot_generation != ?",
                    (now, self.boot_generation),
                )
            # A restarted process has a fresh, fault-free engine: nobody owns it any more.
            self._conn.execute("DELETE FROM owner WHERE id = 1")

    # -- transactions ---------------------------------------------------

    class _Txn:
        def __init__(self, conn: sqlite3.Connection) -> None:
            self._conn = conn

        def __enter__(self) -> sqlite3.Connection:
            self._conn.execute("BEGIN IMMEDIATE")
            return self._conn

        def __exit__(self, exc_type, exc, tb) -> None:
            if exc_type is None:
                self._conn.execute("COMMIT")
            else:
                self._conn.execute("ROLLBACK")

    def _transaction(self) -> "ControlStore._Txn":
        return ControlStore._Txn(self._conn)

    # -- owner ------------------------------------------------------------

    def get_owner(self) -> tuple[str | None, str | None]:
        with self._lock:
            row = self._conn.execute("SELECT run_id, generation FROM owner WHERE id = 1").fetchone()
            if row is None:
                return None, None
            return row["run_id"], row["generation"]

    def _set_owner_locked(self, run_id: str | None, generation: str | None) -> None:
        if run_id is None:
            self._conn.execute("DELETE FROM owner WHERE id = 1")
        else:
            self._conn.execute(
                "INSERT INTO owner (id, run_id, generation) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET run_id = excluded.run_id, generation = excluded.generation",
                (run_id, generation),
            )

    # -- sessions -----------------------------------------------------------

    def get_session(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row) if row is not None else None

    def begin_session(
        self,
        run_id: str,
        scenario_name: str,
        target_id: str | None,
        ttl_seconds: int,
        *,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        """Commit mutation *intent* (claims ownership) before the engine is touched."""
        with self._lock, self._transaction():
            seq = self._next_fencing_seq_locked()
            generation = f"{self.boot_generation}-{seq}"
            now = _now()
            self._conn.execute(
                "INSERT INTO sessions ("
                "  run_id, generation, fencing_seq, boot_generation, scenario_name, target_id, phase,"
                "  mutation_attempted, mutation_confirmed, recovery_confirmed, ttl_seconds, expires_at,"
                "  created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, 'starting', 1, 0, 0, ?, ?, ?, ?) "
                "ON CONFLICT(run_id) DO UPDATE SET "
                "  generation = excluded.generation, fencing_seq = excluded.fencing_seq, "
                "  boot_generation = excluded.boot_generation, scenario_name = excluded.scenario_name, "
                "  target_id = excluded.target_id, phase = 'starting', mutation_attempted = 1, "
                "  mutation_confirmed = 0, recovery_confirmed = 0, recovered_at = NULL, "
                "  failure_code = NULL, ttl_seconds = excluded.ttl_seconds, expires_at = excluded.expires_at, "
                "  updated_at = excluded.updated_at",
                (
                    run_id, generation, seq, self.boot_generation, scenario_name, target_id,
                    ttl_seconds, expires_at, now, now,
                ),
            )
            self._set_owner_locked(run_id, generation)
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row)

    def confirm_mutation(self, run_id: str, *, fault_started_at: str, sim_seconds: float) -> dict[str, Any]:
        with self._lock, self._transaction():
            self._conn.execute(
                "UPDATE sessions SET phase = 'active', mutation_confirmed = 1, "
                "fault_started_at = ?, sim_seconds = ?, updated_at = ? WHERE run_id = ?",
                (fault_started_at, sim_seconds, _now(), run_id),
            )
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row)

    def fail_session(self, run_id: str, failure_code: str) -> dict[str, Any]:
        with self._lock, self._transaction():
            self._conn.execute(
                "UPDATE sessions SET phase = 'failed', failure_code = ?, updated_at = ? WHERE run_id = ?",
                (failure_code, _now(), run_id),
            )
            self._set_owner_locked(None, None)
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row)

    def mark_recovered(self, run_id: str, *, sim_seconds: float, keep_owner: bool = True) -> dict[str, Any]:
        with self._lock, self._transaction():
            self._conn.execute(
                "UPDATE sessions SET phase = 'recovered', recovery_confirmed = 1, "
                "recovered_at = ?, sim_seconds = ?, updated_at = ? WHERE run_id = ?",
                (_now(), sim_seconds, _now(), run_id),
            )
            if not keep_owner:
                self._set_owner_locked(None, None)
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row)

    def mark_interrupted(self, run_id: str, failure_code: str) -> dict[str, Any]:
        with self._lock, self._transaction():
            self._conn.execute(
                "UPDATE sessions SET phase = 'interrupted', failure_code = ?, updated_at = ? WHERE run_id = ?",
                (failure_code, _now(), run_id),
            )
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row)

    def renew_session(self, run_id: str, ttl_seconds: int, *, expires_at: str | None = None) -> dict[str, Any]:
        with self._lock, self._transaction():
            self._conn.execute(
                "UPDATE sessions SET ttl_seconds = ?, expires_at = ?, updated_at = ? WHERE run_id = ?",
                (ttl_seconds, expires_at, _now(), run_id),
            )
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row)

    def release_session(self, run_id: str) -> dict[str, Any]:
        with self._lock, self._transaction():
            self._conn.execute(
                "UPDATE sessions SET phase = 'released', updated_at = ? WHERE run_id = ?",
                (_now(), run_id),
            )
            self._set_owner_locked(None, None)
            row = self._conn.execute("SELECT * FROM sessions WHERE run_id = ?", (run_id,)).fetchone()
            return dict(row)


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def row_to_receipt(row: dict[str, Any]) -> RuntimeReceipt:
    return RuntimeReceipt(
        run_id=row["run_id"],
        generation=row["generation"],
        phase=row["phase"],
        mutation_attempted=bool(row["mutation_attempted"]),
        mutation_confirmed=bool(row["mutation_confirmed"]),
        recovery_confirmed=bool(row["recovery_confirmed"]),
        fault_started_at=_parse_datetime(row["fault_started_at"]),
        recovered_at=_parse_datetime(row["recovered_at"]),
        sim_seconds=row["sim_seconds"],
        failure_code=row["failure_code"],
    )
