"""What the node remembers, in a SQLite file in ComfyUI's user directory."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS endpoints (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    template_version TEXT NOT NULL,
    graph TEXT NOT NULL,
    mapping TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    endpoint_id TEXT NOT NULL,
    endpoint_name TEXT NOT NULL,
    status TEXT NOT NULL,
    parameters TEXT NOT NULL,
    output_nodes TEXT NOT NULL,
    outputs TEXT NOT NULL,
    texts TEXT NOT NULL,
    error TEXT NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT
);
"""
_JSON = ("graph", "mapping", "parameters", "output_nodes", "outputs", "texts", "error")


def now():
    """The current time, as it is stored."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class NameTaken(Exception):
    """An endpoint with this name already exists."""


class Store:
    def __init__(self, directory):
        self._path = Path(directory) / "workflow_endpoints.db"

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db:
            db.executescript(_SCHEMA)

    def add_endpoint(self, endpoint):
        try:
            self._insert("endpoints", endpoint)
        except sqlite3.IntegrityError as error:
            raise NameTaken(endpoint["name"]) from error

    def endpoints(self):
        return self._select("SELECT * FROM endpoints ORDER BY created_at, name")

    def endpoint(self, name):
        return next(iter(self._select("SELECT * FROM endpoints WHERE name = ?", name)), None)

    def add_job(self, job):
        self._insert("jobs", job)

    def job(self, job_id):
        return next(iter(self._select("SELECT * FROM jobs WHERE id = ?", job_id)), None)

    def update_job(self, job_id, statuses, **changes):
        """Change a job, if it still has one of these statuses."""
        self._update_jobs("id = :_id", statuses, changes, _id=job_id)

    def end_unfinished_jobs(self, statuses, **changes):
        """Change every job that has one of these statuses."""
        self._update_jobs("1", statuses, changes)

    def _update_jobs(self, condition, statuses, changes, **values):
        assignments = ", ".join(f"{column} = :{column}" for column in changes)
        allowed = ", ".join(f"'{status}'" for status in statuses)
        with closing(self._open()) as db, db:
            db.execute(
                f"UPDATE jobs SET {assignments} WHERE {condition} AND status IN ({allowed})",
                {**_to_columns(changes), **values},
            )

    def _insert(self, table, record):
        values = _to_columns(record)
        with closing(self._open()) as db, db:
            db.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES (:{', :'.join(values)})", values)

    def _select(self, query, *values):
        with closing(self._open()) as db:
            rows = db.execute(query, values).fetchall()
        return [{k: json.loads(row[k]) if k in _JSON else row[k] for k in row.keys()} for row in rows]

    def _open(self):
        db = sqlite3.connect(self._path)
        db.row_factory = sqlite3.Row
        return db


def _to_columns(record):
    return {key: json.dumps(value) if key in _JSON else value for key, value in record.items()}
