"""What the node remembers, in a SQLite file in ComfyUI's user directory."""

import json
import sqlite3
from contextlib import closing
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
)
"""
_JSON = ("graph", "mapping")


class NameTaken(Exception):
    """An endpoint with this name already exists."""


class Store:
    def __init__(self, directory):
        self._path = Path(directory) / "workflow_endpoints.db"

    def add_endpoint(self, endpoint):
        values = {k: json.dumps(v) if k in _JSON else v for k, v in endpoint.items()}
        columns = ", ".join(values)
        try:
            with closing(self._open()) as db, db:
                db.execute(f"INSERT INTO endpoints ({columns}) VALUES (:{', :'.join(values)})", values)
        except sqlite3.IntegrityError as error:
            raise NameTaken(endpoint["name"]) from error

    def endpoints(self):
        with closing(self._open()) as db:
            rows = db.execute("SELECT * FROM endpoints ORDER BY created_at, name").fetchall()
        return [{k: json.loads(row[k]) if k in _JSON else row[k] for k in row.keys()} for row in rows]

    def _open(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self._path)
        db.row_factory = sqlite3.Row
        db.execute(_SCHEMA)
        return db
