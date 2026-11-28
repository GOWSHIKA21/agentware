"""
SQLite Database Storage for PaperPilot.
Enforces parameterized queries, ACID transactions, version handling, and idempotency.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple, Dict, Any

from paperpilot.models import CandidatePaper, ResearchNote, RunState

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    status TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT,
    discovered_count INTEGER DEFAULT 0,
    newly_saved_count INTEGER DEFAULT 0,
    duplicate_count INTEGER DEFAULT 0,
    rejected_count INTEGER DEFAULT 0,
    failure_count INTEGER DEFAULT 0,
    tool_calls_count INTEGER DEFAULT 0,
    error_summary TEXT
);

CREATE TABLE IF NOT EXISTS papers (
    paper_id TEXT PRIMARY KEY,       -- Canonical base arXiv ID (e.g. 2301.12345)
    version INTEGER NOT NULL,        -- Version number (e.g. 1, 2)
    raw_id TEXT NOT NULL,            -- Exact raw id, e.g. 2301.12345v2
    title TEXT NOT NULL,
    authors TEXT NOT NULL,           -- JSON array or comma-separated
    published TEXT NOT NULL,
    updated TEXT,
    summary TEXT NOT NULL,
    url TEXT NOT NULL,
    pdf_url TEXT,
    first_seen_run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(first_seen_run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS research_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    paper_id TEXT NOT NULL,
    paper_title TEXT NOT NULL,
    source_url TEXT NOT NULL,
    relevance_reason TEXT NOT NULL,
    key_contribution TEXT NOT NULL,
    limitations TEXT NOT NULL,
    note_label TEXT NOT NULL DEFAULT 'Abstract-based summary',
    content_markdown TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES runs(run_id),
    FOREIGN KEY(paper_id) REFERENCES papers(paper_id)
);

CREATE TABLE IF NOT EXISTS run_locks (
    lock_name TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    acquired_at TEXT NOT NULL
);
"""

class Database:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        if self.db_path.parent:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def get_connection(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.get_connection() as conn:
            conn.executescript(SCHEMA_SQL)

    def acquire_lock(self, run_id: str, lock_name: str = "paperpilot_active_run") -> bool:
        """
        Prevents overlapping scheduled runs. Returns True if acquired, False otherwise.
        """
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self.get_connection() as conn:
                conn.execute(
                    "INSERT INTO run_locks (lock_name, run_id, acquired_at) VALUES (?, ?, ?);",
                    (lock_name, run_id, now)
                )
            return True
        except sqlite3.IntegrityError:
            # Lock already held
            return False

    def release_lock(self, run_id: str, lock_name: str = "paperpilot_active_run") -> None:
        with self.get_connection() as conn:
            conn.execute(
                "DELETE FROM run_locks WHERE lock_name = ? AND run_id = ?;",
                (lock_name, run_id)
            )

    def recover_stale_runs(self) -> List[str]:
        """
        Marks any previously RUNNING runs as PARTIAL/FAILED upon startup.
        Cleans up abandoned run locks.
        """
        recovered = []
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT run_id FROM runs WHERE status = 'RUNNING';")
            rows = cur.fetchall()
            for row in rows:
                r_id = row["run_id"]
                recovered.append(r_id)
                cur.execute(
                    "UPDATE runs SET status = ?, error_summary = ? WHERE run_id = ?;",
                    (RunState.PARTIAL.value, "Recovered from abrupt termination / crash", r_id)
                )
            cur.execute("DELETE FROM run_locks;")
        return recovered

    def create_run(self, run_id: str, topic: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO runs (run_id, topic, status, start_time)
                VALUES (?, ?, ?, ?);
                """,
                (run_id, topic, RunState.RUNNING.value, now)
            )

    def update_run_status(
        self,
        run_id: str,
        status: RunState,
        discovered_count: int = 0,
        newly_saved_count: int = 0,
        duplicate_count: int = 0,
        rejected_count: int = 0,
        failure_count: int = 0,
        tool_calls_count: int = 0,
        error_summary: Optional[str] = None
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.get_connection() as conn:
            conn.execute(
                """
                UPDATE runs
                SET status = ?, end_time = ?, discovered_count = ?, newly_saved_count = ?,
                    duplicate_count = ?, rejected_count = ?, failure_count = ?,
                    tool_calls_count = ?, error_summary = ?
                WHERE run_id = ?;
                """,
                (
                    status.value, now, discovered_count, newly_saved_count,
                    duplicate_count, rejected_count, failure_count,
                    tool_calls_count, error_summary, run_id
                )
            )

    def is_paper_present(self, base_paper_id: str) -> Tuple[bool, int]:
        """
        Checks if paper is already in database. Returns (exists, current_version).
        """
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT version FROM papers WHERE paper_id = ?;", (base_paper_id,))
            row = cur.fetchone()
            if row:
                return True, int(row["version"])
            return False, 0

    def save_paper_and_note(self, run_id: str, paper: CandidatePaper, note: ResearchNote) -> bool:
        """
        Atomic save of paper and note in a single transaction.
        Handles version updates (if higher version) or inserts new paper.
        Returns True if newly inserted, False if updated.
        """
        now = datetime.now(timezone.utc).isoformat()
        authors_str = ", ".join(paper.authors)
        base_id, version = CandidatePaper.canonicalize_id(paper.paper_id)

        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT version FROM papers WHERE paper_id = ?;", (base_id,))
            existing = cur.fetchone()
            is_new = existing is None

            if is_new:
                cur.execute(
                    """
                    INSERT INTO papers (
                        paper_id, version, raw_id, title, authors, published, updated,
                        summary, url, pdf_url, first_seen_run_id, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        base_id, version, paper.raw_id, paper.title, authors_str,
                        paper.published, paper.updated, paper.summary, paper.url,
                        paper.pdf_url, run_id, now, now
                    )
                )
            else:
                existing_ver = int(existing["version"])
                if version > existing_ver:
                    # Update with newer version
                    cur.execute(
                        """
                        UPDATE papers
                        SET version = ?, raw_id = ?, title = ?, authors = ?, updated = ?,
                            summary = ?, url = ?, pdf_url = ?, updated_at = ?
                        WHERE paper_id = ?;
                        """,
                        (
                            version, paper.raw_id, paper.title, authors_str, paper.updated,
                            paper.summary, paper.url, paper.pdf_url, now, base_id
                        )
                    )

            # Insert Research Note
            cur.execute(
                """
                INSERT INTO research_notes (
                    run_id, paper_id, paper_title, source_url, relevance_reason,
                    key_contribution, limitations, note_label, content_markdown, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    run_id, base_id, note.paper_title, note.source_url, note.relevance_reason,
                    note.key_contribution, note.limitations, note.note_label,
                    note.content_markdown, now
                )
            )
            return is_new

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM runs WHERE run_id = ?;", (run_id,))
            row = cur.fetchone()
            if row:
                return dict(row)
            return None

    def get_all_runs(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM runs ORDER BY start_time DESC;")
            return [dict(r) for r in cur.fetchall()]

    def get_papers(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM papers ORDER BY updated_at DESC LIMIT ?;", (limit,))
            return [dict(r) for r in cur.fetchall()]

    def get_notes_for_run(self, run_id: str) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM research_notes WHERE run_id = ?;", (run_id,))
            return [dict(r) for r in cur.fetchall()]
