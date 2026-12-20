"""Store — the app's memory. JSON facts, agent-shaped.

apps(name, meta_json)              one row per app the expert taught
facts(app, category, data_json)    free-form knowledge — the intake
                                   agent chooses categories; the
                                   answer agent reads them back.
Code only stores and retrieves — it never interprets.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS apps(
                name        TEXT PRIMARY KEY,
                meta_json   TEXT NOT NULL DEFAULT '{}',
                created_at  TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS facts(
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                app         TEXT NOT NULL,
                category    TEXT NOT NULL,
                data_json   TEXT NOT NULL,
                source      TEXT NOT NULL,
                created_at  TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_facts_app
                ON facts(app, category);
        """)

    # ---- apps ----
    def add_app(self, name: str, meta: dict | None = None) -> None:
        if not name:
            return
        self.db.execute(
            "INSERT OR IGNORE INTO apps(name, meta_json, created_at)"
            " VALUES(?,?,?)",
            (name, json.dumps(meta or {}), _now()))
        self.db.commit()

    def apps(self) -> list[str]:
        rows = self.db.execute(
            "SELECT name FROM apps ORDER BY name").fetchall()
        return [r["name"] for r in rows]

    def app_meta(self, name: str) -> dict | None:
        r = self.db.execute(
            "SELECT meta_json FROM apps WHERE name=?", (name,)).fetchone()
        return json.loads(r["meta_json"]) if r else None

    # ---- facts ----
    def save_fact(self, app: str, category: str,
                  data: dict, source: str) -> int:
        self.add_app(app)
        cur = self.db.execute(
            "INSERT INTO facts(app, category, data_json, source,"
            " created_at) VALUES(?,?,?,?,?)",
            (app, category, json.dumps(data), source, _now()))
        self.db.commit()
        return cur.lastrowid

    def facts(self, app: str,
              category: str | None = None) -> list[dict]:
        sql = ("SELECT id, app, category, data_json, source,"
               " created_at FROM facts WHERE app=?")
        args: list = [app]
        if category:
            sql += " AND category=?"
            args.append(category)
        sql += " ORDER BY id"
        return [self._row(r) for r in
                self.db.execute(sql, args).fetchall()]

    def categories(self, app: str) -> list[str]:
        rows = self.db.execute(
            "SELECT DISTINCT category FROM facts WHERE app=?"
            " ORDER BY category", (app,)).fetchall()
        return [r["category"] for r in rows]

    def search(self, app: str, query: str) -> list[dict]:
        """Naive substring search — the agent does the reasoning."""
        like = f"%{query.lower()}%"
        rows = self.db.execute(
            "SELECT id, app, category, data_json, source, created_at"
            " FROM facts WHERE app=? AND"
            " (lower(category) LIKE ? OR lower(data_json) LIKE ?)",
            (app, like, like)).fetchall()
        return [self._row(r) for r in rows]

    def links(self) -> dict[str, list[str]]:
        """Recorded relationships: app A's facts naming app B.
        A mention is the only honest edge we can draw — the expert
        said the name, we didn't infer it."""
        apps = self.apps()
        out = {a: [] for a in apps}
        for a in apps:
            blob = " ".join(
                r[0] for r in self.db.execute(
                    "SELECT data_json FROM facts WHERE app=?",
                    (a,)).fetchall()).lower()
            for b in apps:
                if b != a and re.search(
                        rf"(?<![a-z0-9]){re.escape(b)}"
                        rf"(?![a-z0-9])", blob):
                    out[a].append(b)
        return out

    def delete_fact(self, fact_id: int) -> bool:
        cur = self.db.execute("DELETE FROM facts WHERE id=?",
                              (fact_id,))
        self.db.commit()
        return cur.rowcount > 0

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        return {"id": r["id"], "app": r["app"],
                "category": r["category"],
                "data": json.loads(r["data_json"]),
                "source": r["source"],
                "created_at": r["created_at"]}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")
