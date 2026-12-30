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
CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_defaults (
    task TEXT PRIMARY KEY,
    endpoint_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gpu_overrides (
    template TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS model_sizes (
    url TEXT PRIMARY KEY,
    bytes INTEGER NOT NULL
);
"""
STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
UNFINISHED = ("queued", "running")  # the statuses a job can still change from

_JSON = ("graph", "mapping", "parameters", "output_nodes", "outputs", "texts", "error", "value")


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
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version < 1:
                _upgrade_to_1(db)
            if version < 2:
                _upgrade_to_2(db)

    def add_endpoint(self, endpoint):
        try:
            self._insert("endpoints", endpoint)
        except sqlite3.IntegrityError as error:
            raise NameTaken(endpoint["name"]) from error

    def endpoints(self):
        return self._select("SELECT * FROM endpoints ORDER BY created_at, name")

    def endpoint(self, name):
        return next(iter(self._select("SELECT * FROM endpoints WHERE name = ?", name)), None)

    def update_endpoint(self, endpoint_id, **changes):
        """Change an endpoint. It stops being the default of a task it no longer has."""
        assignments = ", ".join(f"{column} = :{column}" for column in changes)
        with closing(self._open()) as db, db:
            db.execute(f"UPDATE endpoints SET {assignments} WHERE id = :_id", {**_to_columns(changes), "_id": endpoint_id})
            if "mapping" in changes:
                db.execute("DELETE FROM task_defaults WHERE endpoint_id = ? AND task != ?", (endpoint_id, changes["mapping"]["task"]))

    def remove_endpoint(self, endpoint_id):
        with closing(self._open()) as db, db:
            db.execute("DELETE FROM task_defaults WHERE endpoint_id = ?", (endpoint_id,))
            db.execute("DELETE FROM endpoints WHERE id = ?", (endpoint_id,))

    def task_defaults(self):
        """The ID of the default endpoint of each task that has one."""
        return {row["task"]: row["endpoint_id"] for row in self._select("SELECT * FROM task_defaults")}

    def set_task_default(self, task, endpoint_id):
        with closing(self._open()) as db, db:
            db.execute("DELETE FROM task_defaults WHERE task = ?", (task,))
            if endpoint_id:
                db.execute("INSERT INTO task_defaults VALUES (?, ?)", (task, endpoint_id))

    def overrides(self):
        """Templates the user allows even if they seem too large for the GPU."""
        return {row["template"] for row in self._select("SELECT * FROM gpu_overrides")}

    def set_override(self, template, allowed):
        with closing(self._open()) as db, db:
            db.execute("DELETE FROM gpu_overrides WHERE template = ?", (template,))
            if allowed:
                db.execute("INSERT INTO gpu_overrides VALUES (?)", (template,))

    def sizes(self):
        """Sizes in bytes that Hugging Face gave for models, by link."""
        return {row["url"]: row["bytes"] for row in self._select("SELECT * FROM model_sizes")}

    def save_sizes(self, sizes):
        with closing(self._open()) as db, db:
            db.executemany("INSERT OR REPLACE INTO model_sizes VALUES (?, ?)", sizes.items())

    def latest_runs(self):
        """The latest successful job of each endpoint name, as {template_version, run_seconds}."""
        query = (
            "SELECT endpoint_name, template_version, run_seconds, MAX(finished_at) FROM jobs"
            " WHERE status = 'succeeded' AND run_seconds IS NOT NULL GROUP BY endpoint_name"
        )
        return {row["endpoint_name"]: row for row in self._select(query)}

    def setting(self, name):
        return next((row["value"] for row in self._select("SELECT value FROM settings WHERE name = ?", name)), None)

    def save_setting(self, name, value):
        with closing(self._open()) as db, db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (name, json.dumps(value)))

    def add_job(self, job):
        self._insert("jobs", job)

    def job(self, job_id):
        return next(iter(self._select("SELECT * FROM jobs WHERE id = ?", job_id)), None)

    def update_job(self, job_id, **changes):
        """Change a job, unless it has ended."""
        self._update_unfinished("id = :_id", changes, _id=job_id)

    def update_unfinished_jobs(self, **changes):
        self._update_unfinished("1", changes)

    def _update_unfinished(self, condition, changes, **values):
        assignments = ", ".join(f"{column} = :{column}" for column in changes)
        allowed = ", ".join(f"'{status}'" for status in UNFINISHED)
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


def _upgrade_to_1(db):
    """Parameters got a kind, limits and a way to hide them, and jobs a run time."""
    with db:
        db.execute("BEGIN")  # otherwise the new column would stay after a failure
        db.execute("ALTER TABLE jobs ADD COLUMN run_seconds REAL")
        for endpoint_id, text in db.execute("SELECT id, mapping FROM endpoints").fetchall():
            mapping = json.loads(text)
            for parameter in mapping["parameters"]:
                parameter.setdefault("kind", parameter["name"])
                parameter.update(minimum=None, maximum=None, hidden=False)
            db.execute("UPDATE endpoints SET mapping = ? WHERE id = ?", (json.dumps(mapping), endpoint_id))
        db.execute("PRAGMA user_version = 1")


def _upgrade_to_2(db):
    """Jobs say which version of the template ran."""
    with db:
        db.execute("BEGIN")
        db.execute("ALTER TABLE jobs ADD COLUMN template_version TEXT")
        db.execute(
            "UPDATE jobs SET template_version = (SELECT template_version FROM endpoints WHERE endpoints.id = jobs.endpoint_id)"
        )
        db.execute("PRAGMA user_version = 2")


def _to_columns(record):
    return {key: json.dumps(value) if key in _JSON else value for key, value in record.items()}
